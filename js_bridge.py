"""
Python-обёртка над Node.js bot_server.js.
Фильтрует шум в stderr.
"""
import asyncio
import json
import re
import shutil
from pathlib import Path
from typing import Optional


_NOISE_RE = re.compile(
    r"(DeprecationWarning|ExperimentalWarning|node --trace|"
    r"^\s*at\s|^\s*\(node:|^\s*\^|^\s*$)",
    re.IGNORECASE,
)


class JSBridge:
    def __init__(self, script_path: Path, node_bin: str = "node"):
        self._script = Path(script_path)
        self._node_bin = node_bin
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._reader_task: Optional[asyncio.Task] = None
        self._stderr_task: Optional[asyncio.Task] = None
        self._next_id = 1
        self._pending: dict[int, asyncio.Future] = {}
        self._event_handlers: dict[str, list] = {}
        self._lock = asyncio.Lock()
        self._closed = False
        self._stderr_noise_count = 0
        # Сильные ссылки на задачи корутин-обработчиков: event loop держит
        # только слабые, поэтому без этого задача может быть собрана GC.
        self._bg_tasks: set[asyncio.Task] = set()

    async def start(self):
        if self._proc is not None:
            return
        if not self._script.exists():
            raise RuntimeError(f"скрипт не найден: {self._script}")
        node = shutil.which(self._node_bin)
        if not node:
            raise RuntimeError("Node.js не найден в PATH. Установите Node 22+.")
        self._closed = False
        self._stderr_noise_count = 0
        self._proc = await asyncio.create_subprocess_exec(
            node, str(self._script),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=str(self._script.parent),
            # Node может вернуть большой JSON (entities/status). 64 KiB
            # обрывали read-loop; 256 KiB мало для сервера с сотнями
            # сущностей, поэтому берём запас 4 MiB.
            limit=4 * 1024 * 1024,
        )
        self._reader_task = asyncio.create_task(self._read_loop())
        self._stderr_task = asyncio.create_task(self._stderr_loop())

    async def stop(self):
        # Очистку выполняем даже если Node уже завершился сам (_closed=True):
        # иначе процесс не «прибирается», а задачи чтения остаются висеть
        # до закрытия event loop. Метод идемпотентен.
        self._closed = True
        if self._proc and self._proc.returncode is None:
            try: self._proc.terminate()
            except Exception: pass
        tasks = [self._reader_task, self._stderr_task]
        self._reader_task = None
        self._stderr_task = None
        try:
            current_loop = asyncio.get_running_loop()
        except RuntimeError:
            current_loop = None
        for t in tasks:
            if not t or t.done():
                continue
            same_loop = current_loop is not None and t.get_loop() is current_loop
            if not same_loop:
                # Задача из другой/закрытой петли — ждать её здесь нельзя.
                try: t.cancel()
                except Exception: pass
                continue
            t.cancel()
            try:
                await t
            except (asyncio.CancelledError, Exception):
                pass
        bg = [t for t in self._bg_tasks if not t.done()]
        for t in bg:
            try: t.cancel()
            except Exception: pass
        same_loop_bg = [
            t for t in bg
            if current_loop is not None and t.get_loop() is current_loop
        ]
        if same_loop_bg:
            try:
                await asyncio.gather(*same_loop_bg, return_exceptions=True)
            except Exception:
                pass
        self._bg_tasks.clear()
        if self._proc:
            try:
                await asyncio.wait_for(self._proc.wait(), 3.0)
            except (asyncio.TimeoutError, Exception):
                try: self._proc.kill()
                except Exception: pass
        self._proc = None
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(RuntimeError("bridge closed"))
        self._pending.clear()

    async def send(self, cmd: str, _wait: float = 30.0, **params) -> dict:
        if self._closed:
            raise RuntimeError("bridge closed")
        if self._proc is None or self._proc.returncode is not None:
            raise RuntimeError("node process not running")

        async with self._lock:
            req_id = self._next_id
            self._next_id += 1
            fut = asyncio.get_running_loop().create_future()
            self._pending[req_id] = fut

        msg = {"id": req_id, "cmd": cmd, "params": params}
        try:
            self._proc.stdin.write(
                (json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8")
            )
            await self._proc.stdin.drain()
        except Exception as e:
            self._pending.pop(req_id, None)
            raise RuntimeError(f"write error: {e}")

        try:
            return await asyncio.wait_for(fut, _wait)
        except asyncio.TimeoutError:
            self._pending.pop(req_id, None)
            raise RuntimeError(f"timeout {_wait} сек ({cmd})")
        except asyncio.CancelledError:
            # Отменили вызывающую задачу (stop/внешний таймаут): не оставляем
            # future в _pending, иначе он «протечёт» до ответа Node.
            self._pending.pop(req_id, None)
            raise

    def on(self, event: str, callback):
        self._event_handlers.setdefault(event, []).append(callback)

    def remove_listeners(self):
        self._event_handlers.clear()

    def _emit_event(self, event: str, data: dict):
        for cb in list(self._event_handlers.get(event, [])):
            try:
                res = cb(data)
                if asyncio.iscoroutine(res):
                    try:
                        loop = asyncio.get_running_loop()
                    except RuntimeError:
                        # Петля уже закрыта — корутину надо закрыть, иначе
                        # Python ругается «never awaited».
                        try:
                            res.close()
                        except Exception:
                            pass
                        continue
                    task = loop.create_task(res)
                    self._bg_tasks.add(task)
                    task.add_done_callback(self._bg_tasks.discard)
            except Exception as e:
                print(f"[js_bridge] handler error ({event}): {e}")

    async def _read_loop(self):
        try:
            while True:
                line = await self._proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line.decode("utf-8"))
                except json.JSONDecodeError:
                    print(f"[js_bridge] bad json: {line[:120]}")
                    continue
                if "response" in msg:
                    req_id = msg["response"]
                    fut = self._pending.pop(req_id, None)
                    if fut and not fut.done():
                        if msg.get("error"):
                            fut.set_exception(RuntimeError(msg["error"]))
                        else:
                            fut.set_result(msg.get("result"))
                    continue
                event = msg.get("event")
                data = msg.get("data") or {}
                if event:
                    self._emit_event(event, data)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            print(f"[js_bridge] read loop: {e}")
        finally:
            # Node завершился (EOF в stdout / падение процесса) либо мост
            # остановлен намеренно. В первом случае помечаем мост мёртвым,
            # будим ожидающие запросы и сообщаем наверх, иначе bridge_dead
            # ложно показывает «жив», а is_connected остаётся True.
            was_closed = self._closed
            self._closed = True
            for fut in self._pending.values():
                if not fut.done():
                    fut.set_exception(RuntimeError("node process ended"))
            self._pending.clear()
            if not was_closed:
                reason = "node process ended"
                rc = self._proc.returncode if self._proc is not None else None
                if rc is not None:
                    reason = f"node process exited (code {rc})"
                self._emit_event("bridge_closed", {"reason": reason})

    async def _stderr_loop(self):
        try:
            while True:
                line = await self._proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip()
                if not text:
                    continue
                if _NOISE_RE.search(text):
                    self._stderr_noise_count += 1
                    continue
                print(f"[node-err] {text}")
        except asyncio.CancelledError:
            raise
        except Exception:
            pass