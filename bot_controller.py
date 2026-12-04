import asyncio
import time as _time
from pathlib import Path
from typing import Any

from settings import Settings
from js_bridge import JSBridge
from console_logger import log
from modules.base import Module as BaseModule


HANDLER_TIMEOUT = 8.0
MAX_ERROR_LEN = 500
MAX_BOT_TASKS = 64
TICK_INTERVAL = 1.0
#: Общий лимит на on_disconnected/on_stopped при остановке: зависший модуль
#: не должен задерживать выход из программы.
STOP_HOOK_TIMEOUT = 2.5


class BotController:
    """Тонкое ядро бота.

    Контроллер отвечает только за lifecycle, транспорт до Node, общее
    состояние и универсальные примитивы. Он не знает ни об одном
    конкретном модуле: рубка, еда, бой, следование и чат-команды живут
    в модулях.
    """

    def __init__(self, settings: Settings):
        self.settings = settings
        self.modules: list[BaseModule] = []
        self._bridge: JSBridge | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._tasks: set[asyncio.Task] = set()
        self._ticker_task: asyncio.Task | None = None
        self._connected = False
        #: Вход в play-состояние. На серверах с капчей login приходит,
        #: а spawn задерживается до прохождения проверки человеком.
        self._logged_in = False
        self._pathfinder_ready = False
        self._last_error: str | None = None
        self._start_pending = False
        self._start_error: str | None = None
        self._user_stopped = False
        #: Причина разрыва, которую ещё не доставили модулям. Нужна, чтобы
        #: stop(), отменивший фоновый dispatch из _on_end, не потерял
        #: on_disconnected (иначе модули сохранят цель/задачу с прошлой сессии).
        self._disconnect_reason: str | None = None

        self._health = 20.0
        self._food = 20
        self._food_saturation = 20.0
        self._game_mode: str | None = None
        self._difficulty: str | None = None
        self._position = (0.0, 0.0, 0.0)
        self._players: dict[str, dict] = {}
        self._player_positions: dict[str, tuple] = {}

        self._inventory: dict[str, int] = {}
        self._empty_slots = 36

        self._last_stats_signature: tuple | None = None

        # кэш: какие модули переопределяют какие события
        # {id(module): {event: handler}}
        self._module_handlers: dict[int, dict[str, Any]] = {}
        self._module_event_handlers: dict[int, Any] = {}

        #: Обработчик выгрузки модуля устанавливает main.py. Ядро не
        #: импортирует ModuleManager и не знает имён конкретных модулей.
        self._module_unload_handler: Any = None
        self._pending_unloads: set[str] = set()

    # ==================== свойства ====================
    @property
    def is_running(self) -> bool:
        return self._bridge is not None

    @property
    def is_connected(self) -> bool:
        return self._connected and self._bridge is not None and not self.bridge_dead

    @property
    def user_stopped(self) -> bool:
        """True, если бот остановлен пользователем (п.2 меню), а не аварией."""
        return self._user_stopped

    def is_owner(self, username: str | None) -> bool:
        """Может ли игрок управлять ботом из чата.

        Пустой ``settings.owners`` — открытый режим (обратная совместимость):
        команды доступны всем; при старте об этом пишется предупреждение.
        """
        name = (username or "").strip()
        if not name:
            return False
        owners = self.settings.owners
        if not owners:
            return True
        key = name.casefold()
        if any(o.casefold() == key for o in owners):
            return True
        log.debug(f"нет прав на команду: {name}", "perm")
        return False

    @property
    def health(self) -> float:
        return self._health

    @property
    def food(self) -> int:
        return self._food

    @property
    def food_saturation(self) -> float:
        return self._food_saturation

    @property
    def game_mode(self) -> str | None:
        return self._game_mode

    @property
    def difficulty(self) -> str | None:
        return self._difficulty

    @property
    def hunger_blocked(self) -> bool:
        if self._difficulty == "peaceful":
            return True
        if self._game_mode in ("creative", "spectator"):
            return True
        return False

    @property
    def pathfinder_ready(self) -> bool:
        return self._pathfinder_ready

    @property
    def collectblock_ready(self) -> bool:
        return self._connected

    @property
    def bridge_dead(self) -> bool:
        return self._bridge is None or self._bridge._closed

    @property
    def inventory_has_space(self) -> bool:
        return self._empty_slots > 0

    @property
    def empty_slots(self) -> int:
        return self._empty_slots

    @property
    def position(self) -> dict:
        return {
            "x": self._position[0],
            "y": self._position[1],
            "z": self._position[2],
        }

    def get_status(self) -> dict:
        pos = self.position
        hunger_note = ""
        if self.hunger_blocked:
            hunger_note = f" (⚠ {self._difficulty or self._game_mode}: не тратится)"

        data: dict[str, Any] = {
            "Запущен": "да" if self.is_running else "нет",
            "Подключён": "да" if self.is_connected else "нет",
            "Мост": "жив" if not self.bridge_dead else "мёртв",
            "Никнейм": self.settings.username,
            "Сервер": f"{self.settings.host or '—'}:{self.settings.port or '—'}",
            "Версия": self.settings.version,
            "HP": round(float(self._health), 1),
            "Голод": f"{self._food}/20{hunger_note}",
            "Сатюрация": round(float(self._food_saturation), 1),
            "GameMode": self._game_mode or "?",
            "Difficulty": self._difficulty or "?",
            "Позиция": f"x={pos['x']:.1f}, y={pos['y']:.1f}, z={pos['z']:.1f}",
            "Игроков": len(self._players),
            "Pathfinder": "да" if self._pathfinder_ready else "нет",
            "CollectBlock": "да" if self.collectblock_ready else "нет",
            "Свободных слотов": self._empty_slots,
            "Ошибка": self._last_error or "нет",
            "Задач": len(self._tasks),
        }

        for module in self.modules[:]:
            try:
                extra = module.status()
            except Exception as exc:
                log.error(f"status: {exc}", getattr(module, "name", "?"))
                continue
            if isinstance(extra, dict):
                data.update(extra)

        return data

    def get_help(self) -> dict[str, str]:
        """Собрать команды всех загруженных модулей."""
        out: dict[str, str] = {}
        for module in self.modules[:]:
            entries = getattr(module, "help", {}) or {}
            if not isinstance(entries, dict):
                continue
            for command, description in entries.items():
                if command:
                    out[str(command)] = str(description)
        return out

    def help_text(self) -> str:
        entries = self.get_help()
        if not entries:
            return "Команды не зарегистрированы"
        return "Команды: " + ", ".join(sorted(entries))

    def emit(self, event: str, **data: Any) -> None:
        """Универсальная шина: доставить событие всем модулям.

        Модули общаются между собой через имена событий, а не через
        приватные поля друг друга. Ядро лишь вызывает ``on_event``.
        """
        payload = dict(data)
        for module in self.modules[:]:
            handler = self._module_event_handlers.get(id(module))
            if handler is None:
                continue
            name = getattr(module, "name", "?")
            try:
                result = handler(event, dict(payload))
                if asyncio.iscoroutine(result):
                    self._spawn_task(
                        self._wrap_handler(result, name, f"event:{event}"),
                        also_close=result,
                    )
            except Exception as exc:
                log.error(f"ошибка в event {event}: {exc}", name)

    # ==================== запуск / остановка ====================
    async def start(self):
        # Защита от параллельного запуска: меню и auto_reconnect могут
        # вызвать start() одновременно, пока мост ещё не создан.
        if self._start_pending:
            raise RuntimeError("Запуск уже выполняется.")
        if self.is_running:
            raise RuntimeError("Бот уже запущен.")
        if not all([self.settings.username, self.settings.host,
                    self.settings.port, self.settings.version]):
            raise RuntimeError("Не все настройки заполнены.")

        self._loop = asyncio.get_running_loop()
        self._last_error = None
        self._start_error = None
        self._start_pending = True
        self._user_stopped = False
        self._connected = False
        self._logged_in = False
        self._pathfinder_ready = False
        self._last_stats_signature = None
        self._disconnect_reason = None

        try:
            await self._start_bridge()
        except Exception as e:
            # Ошибка на любом этапе старта не должна оставлять
            # «запущенный» бот: иначе меню заблокировано, а повторный
            # запуск невозможен до ручного «Отключиться».
            self._last_error = str(e)[:MAX_ERROR_LEN]
            log.error(f"старт не удался: {e}", "connect")
            try:
                await self.stop()
            except Exception as cleanup_err:
                log.error(f"откат старта: {cleanup_err}", "controller")
            raise
        finally:
            self._start_pending = False

    async def _start_bridge(self):
        script = Path(__file__).parent / "bot_server.js"
        self._bridge = JSBridge(script)
        log.info(f"запуск Node: {script.name}", "bridge")
        await self._bridge.start()
        log.info("Node-процесс запущен", "bridge")

        self._bridge.on("login",            self._on_login)
        self._bridge.on("spawn",            self._on_spawn)
        self._bridge.on("end",              self._on_end)
        self._bridge.on("kicked",           self._on_kicked)
        self._bridge.on("error",            self._on_error)
        self._bridge.on("death",            self._on_death)
        self._bridge.on("chat",             self._on_chat)
        self._bridge.on("message",          self._on_server_message)
        self._bridge.on("player_join",      self._on_player_join)
        self._bridge.on("player_leave",     self._on_player_leave)
        self._bridge.on("status",           self._on_status)
        self._bridge.on("inventory_status", self._on_inventory)
        self._bridge.on("log",              self._on_node_log)
        self._bridge.on("bridge_closed",    self._on_bridge_closed)

        log.info(f"подключение к {self.settings.host}:{self.settings.port} "
                 f"как {self.settings.username}...", "connect")

        try:
            await self._bridge.send(
                "connect",
                _wait=60.0,
                host=self.settings.host,
                port=int(self.settings.port),
                username=self.settings.username,
                version=self.settings.version,
                auth="offline",
            )
        except Exception as e:
            log.error(f"connect: {e}", "connect")
            raise RuntimeError(f"connect: {e}") from e

        deadline = _time.monotonic() + 60.0
        while (
            not (self._connected or self._logged_in)
            and _time.monotonic() < deadline
        ):
            if self._start_error:
                log.error(f"соединение закрыто: {self._start_error}", "connect")
                raise RuntimeError(f"соединение закрыто: {self._start_error}")
            if self._bridge is None or self._bridge._closed:
                msg = self._last_error or "unknown"
                log.error(f"соединение закрыто: {msg}", "connect")
                raise RuntimeError(f"соединение закрыто: {msg}")
            await asyncio.sleep(0.1)

        if not (self._connected or self._logged_in):
            log.error("нет входа за 60 сек", "connect")
            raise RuntimeError(
                f"нет входа за 60 сек: {self._last_error or 'timeout'}"
            )
        if not self._connected:
            # Например, капча: вход выполнен, но сервер ещё не заспавнил
            # игрока. Не рвём соединение — человек может пройти проверку
            # позже, и тогда придёт spawn.
            log.warn(
                "вход выполнен, spawn задерживается (возможно, капча) — "
                "соединение остаётся активным",
                "connect",
            )

        self._ticker_task = asyncio.create_task(self._tick_loop(), name="bot-tick")
        log.info("tick-цикл запущен", "controller")

        await self._dispatch("connected")

    async def stop(self, user_initiated: bool = False):
        was_running = self.is_running
        was_connected = self._connected or self._logged_in
        if user_initiated:
            # Чтобы авто-реконнект не «воскресил» бота после ручного п.2.
            self._user_stopped = True

        if self._ticker_task:
            self._ticker_task.cancel()
            try:
                await self._ticker_task
            except (asyncio.CancelledError, Exception):
                pass
            self._ticker_task = None
            log.info("tick-цикл остановлен", "controller")

        # Фоновые задачи (send/tick-хендлеры) не должны пережить отключение:
        # иначе они продолжат слать команды в уже мёртвый мост.
        await self._cancel_all_tasks()

        if self._bridge:
            # Снимаем обработчики ДО quit(): иначе Node пришлёт end и мы
            # примем штатную остановку за аварию (лишний on_disconnected,
            # попытка авто-реконнекта). Пендинги RPC при этом живы —
            # remove_listeners чистит только события.
            self._bridge.remove_listeners()
            try:
                await self._bridge.send("disconnect", _wait=10.0)
            except Exception:
                pass
            await self._bridge.stop()
            self._bridge = None
            log.info("Node-процесс остановлен", "bridge")

        # Второй проход: события, пришедшие до снятия обработчиков, могли
        # породить новые задачи уже после первой отмены.
        await self._cancel_all_tasks()

        self._mark_disconnected()

        if was_running:
            # Ручная остановка тоже является разрывом связи: модули должны
            # сбросить цели/задачи, иначе рубка или следование переживут
            # отключение и «проснутся» в следующей сессии. Если end/kicked
            # уже доставлен, повтор не нужен; но dispatch мог быть отменён
            # этой самой остановкой — тогда доставляем по метке.
            pending_reason = self._disconnect_reason
            try:
                async with asyncio.timeout(STOP_HOOK_TIMEOUT):
                    if was_connected or pending_reason:
                        reason = pending_reason or (
                            "user" if user_initiated else "stop"
                        )
                        await self._dispatch("disconnected", reason)
                        if self._disconnect_reason == pending_reason:
                            self._disconnect_reason = None
                    await self._dispatch("stopped")
            except (asyncio.TimeoutError, TimeoutError):
                log.warn(
                    "модули не завершили остановку за "
                    f"{STOP_HOOK_TIMEOUT:.1f} сек — продолжаю выход",
                    "controller",
                )

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        await self.stop()

    async def reconnect(self, delay: float = 5.0) -> bool:
        if self._bridge:
            await self.stop()
        log.info(f"реконнект через {delay:.1f} сек", "connect")
        await asyncio.sleep(delay)
        try:
            await self.start()
            return True
        except Exception as e:
            self._last_error = str(e)[:MAX_ERROR_LEN]
            log.error(f"реконнект: {e}", "connect")
            return False

    # ==================== tick-цикл ====================
    async def _tick_loop(self):
        """Каждую секунду вызывает on_tick только у тех, кто его переопределил."""
        try:
            while self.is_running:
                self._dispatch_async("tick")
                await asyncio.sleep(TICK_INTERVAL)
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error(f"tick loop: {e}", "controller")

    def _dispatch_async(self, event: str, *args):
        """Fire-and-forget: только для модулей с реальным хендлером."""
        for m in self.modules[:]:
            handlers = self._module_handlers.get(id(m))
            if handlers is None:
                continue
            handler = handlers.get(event)
            if handler is None:
                continue
            name = getattr(m, "name", "?")
            try:
                res = handler(*args)
                if asyncio.iscoroutine(res):
                    self._spawn_task(
                        self._wrap_handler(res, name, event),
                        also_close=res,
                    )
            except Exception as e:
                log.error(f"ошибка в {event}: {e}", name)

    async def _wrap_handler(self, coro, name: str, event: str):
        try:
            async with asyncio.timeout(HANDLER_TIMEOUT):
                await coro
        except (asyncio.TimeoutError, TimeoutError):
            log.warn(f"таймаут в {event}", name)
        except Exception as e:
            log.error(f"ошибка в {event}: {e}", name)

    # ==================== универсальный RPC ====================
    async def _rpc(self, cmd: str, _wait: float = 30.0, **params: Any) -> Any:
        if not self.is_connected or not self._bridge:
            raise RuntimeError("not connected")
        return await self._bridge.send(cmd, _wait=_wait, **params)

    # ==================== универсальные действия ====================
    async def send_chat(self, message: str, *, sensitive: bool = False):
        if not self._connected or not self._bridge:
            return
        try:
            await self._bridge.send("chat", _wait=5.0, message=message)
            shown = message
            if sensitive:
                # Не пишем в консоль/лог секретные команды (/login, /register).
                head = message.split(maxsplit=1)[0] if message else ""
                shown = f"{head} ***"
            log.info(f"→ {shown}", "send")
        except Exception as e:
            self._last_error = f"chat: {e}"[:MAX_ERROR_LEN]
            log.error(f"chat: {e}", "send")

    async def jump(self):
        if not self._connected:
            return
        try:
            await self._bridge.send("jump", _wait=3.0)
        except Exception:
            pass

    async def respawn(self) -> bool:
        if not self._connected:
            return False
        try:
            await self._bridge.send("respawn", _wait=3.0)
            log.info("респавн", "action")
            return True
        except Exception:
            return False

    async def equip(self, name: str) -> bool:
        if not self._connected:
            return False
        try:
            r = await self._bridge.send("equip", _wait=3.0, name=name)
            ok = bool(r and r.get("ok"))
            if ok:
                log.debug(f"экипировано: {name}", "action")
            return ok
        except Exception:
            return False

    async def consume(self) -> bool:
        if not self._connected:
            return False
        try:
            r = await self._bridge.send("consume", _wait=5.0)
            return bool(r and r.get("ok"))
        except Exception:
            return False

    async def get_game_info(self) -> dict:
        if not self._connected or not self._bridge:
            return {}
        try:
            r = await self._bridge.send("game_info", _wait=5.0)
            return r or {}
        except Exception as e:
            log.error(f"game_info: {e}", "action")
            return {}

    # ==================== универсальные примитивы модулей ====================
    async def find_blocks(
        self,
        names: list[str],
        radius: int = 32,
        count: int = 32,
    ) -> list[dict]:
        """Найти блоки по именам и вернуть список позиций."""
        if not names or not self.is_connected:
            return []
        try:
            result = await self._rpc(
                "find_blocks",
                _wait=10.0,
                names=list(names),
                radius=int(radius),
                count=int(count),
            )
            return result if isinstance(result, list) else []
        except Exception as e:
            log.error(f"find_blocks: {e}", "action")
            return []

    async def blocks_at(self, positions: list[dict]) -> list[str]:
        """Вернуть имена блоков в указанных позициях."""
        if not positions or not self.is_connected:
            return []
        try:
            result = await self._rpc(
                "blocks_at",
                _wait=10.0,
                positions=positions,
            )
            return result if isinstance(result, list) else []
        except Exception as e:
            log.error(f"blocks_at: {e}", "action")
            return []

    async def collect_blocks(
        self,
        positions: list[dict],
        timeout: float = 60.0,
    ) -> dict:
        """Собрать/сломать блоки через mineflayer-collectblock."""
        if not positions or not self.is_connected:
            return {"ok": False, "error": "not connected"}
        try:
            result = await self._rpc(
                "collect_blocks",
                _wait=timeout + 5.0,
                positions=positions,
                timeout=float(timeout),
            )
            return result if isinstance(result, dict) else {"ok": True}
        except Exception as e:
            self.stop_collect()
            log.error(f"collect_blocks: {e}", "action")
            return {"ok": False, "error": str(e)}

    def stop_collect(self) -> None:
        """Остановить текущую задачу collectblock (fire-and-forget)."""
        if not self.is_connected or not self._bridge:
            return
        self._fire_and_forget("stop_collect", _wait=5.0)

    async def toss_items(self, names: list[str]) -> dict:
        """Выкинуть из инвентаря все стеки с указанными именами."""
        empty = {"stacks": 0, "total": 0}
        if not names or not self.is_connected:
            return empty
        try:
            result = await self._rpc(
                "toss_items",
                _wait=20.0,
                names=list(names),
            )
            return result if isinstance(result, dict) else empty
        except Exception as e:
            log.error(f"toss_items: {e}", "action")
            return empty

    async def attack_nearest(
        self,
        names: list[str],
        max_dist: float = 3.0,
    ) -> dict:
        """Атаковать ближайшую сущность из списка имён."""
        empty = {"attacked": False}
        if not names or not self.is_connected:
            return empty
        try:
            result = await self._rpc(
                "attack_nearest",
                _wait=5.0,
                names=list(names),
                max_dist=float(max_dist),
            )
            return result if isinstance(result, dict) else empty
        except Exception:
            return empty

    async def follow_player(self, username: str, distance: int = 2) -> bool:
        """Запустить следование за игроком через pathfinder."""
        if not self.is_connected:
            return False
        try:
            result = await self._rpc(
                "follow_player",
                _wait=8.0,
                username=username,
                distance=int(distance),
            )
            return bool(result and result.get("ok"))
        except Exception as e:
            log.error(f"follow_player {username}: {e}", "action")
            return False

    async def stop_pathfinding(self) -> bool:
        """Остановить текущую цель pathfinder."""
        if not self.is_connected:
            return False
        try:
            result = await self._rpc("stop_pathfind", _wait=5.0)
            return bool(result and result.get("ok"))
        except Exception:
            return False

    async def get_entities(self) -> list[dict]:
        """Снимок сущностей вокруг бота."""
        if not self.is_connected:
            return []
        try:
            result = await self._rpc("entities", _wait=5.0)
            return result if isinstance(result, list) else []
        except Exception as e:
            log.error(f"entities: {e}", "action")
            return []

    async def refresh_inventory(self) -> dict[str, int]:
        """Запросить актуальный инвентарь у Node и обновить кэш."""
        if not self.is_connected:
            return dict(self._inventory)
        try:
            result = await self._rpc("inventory", _wait=5.0)
        except Exception as e:
            log.error(f"inventory: {e}", "action")
            return dict(self._inventory)

        if isinstance(result, dict):
            inventory = result.get("inventory")
            if isinstance(inventory, dict):
                self._inventory = dict(inventory)
            empty = result.get("empty_slots")
            if empty is not None:
                self._empty_slots = int(empty)

        return dict(self._inventory)

    # ==================== игроки / инвентарь ====================
    def get_players(self) -> dict:
        return {
            name: {"ping": value.get("ping")}
            for name, value in self._players.items()
        }

    def get_inventory(self) -> dict[str, int]:
        return dict(self._inventory)

    def get_player_distance(self, username: str) -> float | None:
        if not self._connected:
            return None
        target = (username or "").strip()
        if not target:
            return None
        target_lower = target.lower()
        found = None
        for name in self._players.keys():
            if name.lower() == target_lower:
                found = name
                break
        if not found:
            log.debug(f"'{target}' нет в bot.players", "distance")
            return None
        data = self._players[found]
        if not data.get("has_entity"):
            return None
        ppos = self._player_positions.get(found)
        if not ppos:
            return None
        try:
            dx = float(ppos[0]) - float(self._position[0])
            dy = float(ppos[1]) - float(self._position[1])
            dz = float(ppos[2]) - float(self._position[2])
            return (dx * dx + dy * dy + dz * dz) ** 0.5
        except Exception:
            return None

    # ==================== служебное ====================
    def _fire_and_forget(self, cmd: str, _wait: float = 5.0, **params):
        if not self._bridge or self._bridge._closed or not self._loop:
            return
        try:
            task = self._loop.create_task(
                self._safe_send(cmd, _wait=_wait, **params)
            )
            self._tasks.add(task)
            task.add_done_callback(self._on_task_done)
        except RuntimeError:
            pass

    async def _safe_send(self, cmd: str, _wait: float = 5.0, **params):
        if not self._bridge or self._bridge._closed:
            return
        try:
            await self._bridge.send(cmd, _wait=_wait, **params)
        except Exception:
            pass

    async def _cancel_all_tasks(self):
        """Отменить фоновые задачи (send/tick-хендлеры).

        Задача, из которой вызван ``stop()``, не отменяется: иначе
        ``CancelledError`` вылетит наружу и остановка оборвётся на середине
        (так бывает, когда ``stop()`` зовут из модуля-хендлера).
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        current = asyncio.current_task()

        victims: list[asyncio.Task] = []
        for t in list(self._tasks):
            if t is current or t.done():
                self._tasks.discard(t)
                continue
            if loop is not None and t.get_loop() is not loop:
                # задача из другой петли: отменять её отсюда нельзя
                self._tasks.discard(t)
                continue
            victims.append(t)

        for t in victims:
            try:
                t.cancel()
            except Exception:
                pass

        if victims:
            try:
                async with asyncio.timeout(2.0):
                    await asyncio.gather(*victims, return_exceptions=True)
            except Exception:
                pass

        for t in victims:
            self._tasks.discard(t)

    def _reset_state(self) -> None:
        """Сбросить кэш игрового состояния.

        После отключения данные от Node неактуальны: иначе статус и
        модули видят «последнюю» позицию/инвентарь/HP с прошлой сессии.
        """
        self._health = 20.0
        self._food = 20
        self._food_saturation = 20.0
        self._game_mode = None
        self._difficulty = None
        self._position = (0.0, 0.0, 0.0)
        self._players = {}
        self._player_positions = {}
        self._inventory = {}
        self._empty_slots = 36
        self._last_stats_signature = None

    def _mark_disconnected(self) -> None:
        """Единая точка «связи нет»: флаги + сброс кэша."""
        self._connected = False
        self._logged_in = False
        self._pathfinder_ready = False
        self._reset_state()

    def _on_task_done(self, task: asyncio.Task):
        self._tasks.discard(task)
        if task.cancelled():
            return
        exc = task.exception()
        if exc:
            log.error(f"task: {exc}", "task")

    def _spawn_task(self, coro, also_close=None):
        if not self._loop:
            for c in (coro, also_close):
                try:
                    if c is not None:
                        c.close()
                except Exception:
                    pass
            return None
        if len(self._tasks) >= MAX_BOT_TASKS:
            # Лимит достигнут: закрываем и обёртку, и исходную корутину,
            # иначе Python сообщит «coroutine was never awaited».
            for c in (coro, also_close):
                try:
                    if c is not None:
                        c.close()
                except Exception:
                    pass
            log.debug(f"лимит задач ({MAX_BOT_TASKS}) — задача пропущена", "task")
            return None
        try:
            task = self._loop.create_task(coro)
        except RuntimeError:
            # loop уже закрывается (например, bridge_closed при shutdown)
            for c in (coro, also_close):
                try:
                    if c is not None:
                        c.close()
                except Exception:
                    pass
            return None
        self._tasks.add(task)
        task.add_done_callback(self._on_task_done)
        return task

    # ==================== модули ====================
    def register_module(self, module: BaseModule):
        if module in self.modules:
            return

        self.modules.append(module)

        # строим кэш реальных хендлеров (только переопределённых)
        handlers: dict[str, Any] = {}
        for event in (
            "load", "unload", "connected", "disconnected", "spawn",
            "health_change", "chat", "message", "death", "tick", "stopped",
            "player_join", "player_leave",
        ):
            base = getattr(BaseModule, f"on_{event}", None)
            current = getattr(type(module), f"on_{event}", None)
            if current is not None and current is not base:
                handlers[event] = current.__get__(module, type(module))
        self._module_handlers[id(module)] = handlers

        event_handler = getattr(type(module), "on_event", None)
        if event_handler is not None and event_handler is not BaseModule.on_event:
            self._module_event_handlers[id(module)] = module.on_event

    def unregister_module(self, module: BaseModule):
        if module in self.modules:
            self.modules.remove(module)
        self._module_handlers.pop(id(module), None)
        self._module_event_handlers.pop(id(module), None)

    def is_module_loaded(self, name: str) -> bool:
        return any(getattr(m, "name", None) == name for m in self.modules)

    def set_module_unload_handler(self, handler) -> None:
        """Установить обработчик выгрузки (обычно ``ModuleManager.unload``)."""
        self._module_unload_handler = handler

    def request_module_unload(self, name: str, delay: float = 0.0) -> bool:
        """Попросить ядро выгрузить модуль, не останавливая бота.

        Модуль может вызвать метод из своего хука: выгрузка идёт отдельной
        задачей, чтобы текущий обработчик успел завершиться. Повторный
        запрос для того же модуля игнорируется до конца выгрузки.
        """
        name = (name or "").strip()
        if not name or self._module_unload_handler is None or not self._loop:
            return False
        if name in self._pending_unloads or not self.is_module_loaded(name):
            return False
        try:
            delay = max(0.0, float(delay))
        except (TypeError, ValueError):
            delay = 0.0

        self._pending_unloads.add(name)
        task = self._spawn_task(self._run_module_unload(name, delay))
        if task is None:
            self._pending_unloads.discard(name)
            return False
        return True

    async def _run_module_unload(self, name: str, delay: float):
        try:
            if delay:
                await asyncio.sleep(delay)
            handler = self._module_unload_handler
            if handler is None:
                return
            result = handler(name, force=True)
            if asyncio.iscoroutine(result):
                await result
        except asyncio.CancelledError:
            raise
        except Exception as e:
            log.error(f"unload {name}: {e}", "module")
        finally:
            self._pending_unloads.discard(name)

    # ==================== события Node ====================
    def _on_login(self, data):
        """Вход в play-состояние (spawn может задержаться из-за капчи)."""
        self._logged_in = True
        log.event(
            "login",
            f"{data.get('username')} ({data.get('version')}) — ожидаю spawn",
        )

    def _on_spawn(self, data):
        self._connected = True
        self._logged_in = True
        # Node сообщает, удалось ли настроить Movements: если нет,
        # pathfinder-команды заведомо упадут, и модули должны это знать.
        self._pathfinder_ready = bool(data.get("pathfinder_ready", True))
        gm = data.get("game_mode") or "?"
        df = data.get("difficulty")
        self._game_mode = data.get("game_mode")
        if df is not None and df != "?" and df != "":
            self._difficulty = df
        df_display = self._difficulty or df or "?"

        log.event(
            "spawn",
            f"{data.get('username')} ({data.get('version')}) "
            f"game_mode={gm} difficulty={df_display}",
        )

        if self.hunger_blocked:
            log.warn(
                f"{df_display}/{gm} — голод НЕ будет уменьшаться. "
                f"Для проверки механик голода смените сложность на Normal.",
                "connect",
            )

        self._spawn_task(self._dispatch("spawn"))

    def _on_end(self, data):
        self._mark_disconnected()
        reason = data.get("reason") or "unknown"
        self._last_error = f"end: {reason}"[:MAX_ERROR_LEN]
        if self._start_pending and not self._start_error:
            self._start_error = self._last_error
        log.event("disconnect", reason)
        self._disconnect_reason = str(reason)
        self._spawn_task(self._dispatch_disconnected(self._disconnect_reason))

    def _on_kicked(self, data):
        self._mark_disconnected()
        reason = data.get("reason") or "unknown"
        self._last_error = f"kicked: {reason}"[:MAX_ERROR_LEN]
        if self._start_pending and not self._start_error:
            self._start_error = self._last_error
        log.error(f"кикнут: {reason}", "connect")
        self._disconnect_reason = f"kicked: {reason}"
        self._spawn_task(self._dispatch_disconnected(self._disconnect_reason))

    def _on_bridge_closed(self, data):
        # Процесс Node завершился (не наш штатный stop()).
        was_connected = self._connected
        self._mark_disconnected()
        reason = (data or {}).get("reason") or "node process ended"
        self._last_error = f"bridge: {reason}"[:MAX_ERROR_LEN]
        log.error(f"мост закрыт: {reason}", "bridge")
        if was_connected:
            self._disconnect_reason = f"bridge: {reason}"
            self._spawn_task(
                self._dispatch_disconnected(self._disconnect_reason)
            )

    def _on_error(self, data):
        err = data.get("error") or "unknown"
        self._last_error = str(err)[:MAX_ERROR_LEN]
        if self._start_pending and not self._start_error:
            self._start_error = self._last_error
        log.error(str(err)[:200], "node")

    def _on_death(self, data):
        log.event("death")
        self._spawn_task(self._dispatch("death"))

    def _on_chat(self, data):
        username = data.get("username") or ""
        message = data.get("message") or ""
        if message:
            log.chat(username, message)
        self._spawn_task(self._dispatch("chat", username, message))

    def _on_server_message(self, data):
        """Системное сообщение сервера с необязательными clickEvent-ссылками."""
        text = data.get("text")
        if not isinstance(text, str):
            text = str(text or "")
        text = text[:4096]

        position = data.get("position")
        if not isinstance(position, str):
            position = ""

        links: list[str] = []
        raw_links = data.get("links")
        if isinstance(raw_links, list):
            for link in raw_links[:32]:
                if isinstance(link, str) and link:
                    links.append(link[:1024])

        if not text.strip() and not links:
            return
        self._spawn_task(self._dispatch("message", text, position, links))

    def _on_player_join(self, data):
        username = data.get("username") or "?"
        log.event("player_join", username)
        self._spawn_task(self._dispatch("player_join", username))

    def _on_player_leave(self, data):
        username = data.get("username") or "?"
        self._players.pop(username, None)
        self._player_positions.pop(username, None)
        log.event("player_leave", username)
        self._spawn_task(self._dispatch("player_leave", username))

    def _on_status(self, data):
        if not data:
            return
        try:
            h = data.get("health")
            f = data.get("food")
            fs = data.get("food_saturation")
            gm = data.get("game_mode")
            df = data.get("difficulty")

            if h is not None:
                self._health = float(h)
            if f is not None:
                self._food = int(f)
            if fs is not None:
                self._food_saturation = float(fs)
            if gm is not None:
                self._game_mode = gm
            if df is not None and df != "?" and df != "":
                self._difficulty = df

            pos = data.get("position")
            if pos:
                self._position = (
                    float(pos["x"]),
                    float(pos["y"]),
                    float(pos["z"]),
                )

            players = data.get("players")
            if players is not None:
                self._players = players
                new_positions = {}
                for name, value in players.items():
                    ppos = value.get("position")
                    if ppos:
                        new_positions[name] = (
                            float(ppos["x"]),
                            float(ppos["y"]),
                            float(ppos["z"]),
                        )
                self._player_positions = new_positions

            sig = (
                int(self._health),
                self._food,
                int(self._food_saturation / 3),
            )
            if sig != self._last_stats_signature:
                self._last_stats_signature = sig
                log.stats(
                    f"HP={self._health:.1f} food={self._food}/20 "
                    f"sat={self._food_saturation:.1f}"
                )
                self._spawn_task(
                    self._dispatch(
                        "health_change",
                        self._health,
                        self._food,
                    )
                )
        except Exception as e:
            log.error(f"status parse: {e}", "controller")

    def _on_inventory(self, data):
        if not data:
            return
        try:
            inv = data.get("inventory")
            if inv is not None:
                self._inventory = dict(inv)
            empty = data.get("empty_slots")
            if empty is not None:
                self._empty_slots = int(empty)
        except Exception as e:
            log.error(f"inventory parse: {e}", "controller")

    def _on_node_log(self, data):
        level = data.get("level", "info")
        msg = data.get("message", "")
        if not msg:
            return
        if level == "warn":
            log.warn(msg, "node")
        elif level == "error":
            log.error(msg, "node")
        else:
            log.info(msg, "node")

    # ==================== диспетчеризация (blocking) ====================
    async def _dispatch_disconnected(self, reason: str):
        """Доставить ``on_disconnected`` и снять метку только после успеха.

        Если задачу отменит ``stop()``, метка останется, и остановка
        повторит доставку сама (см. ``stop``).
        """
        await self._dispatch("disconnected", reason)
        if self._disconnect_reason == reason:
            self._disconnect_reason = None

    async def _dispatch(self, event: str, *args):
        """Await handlers по очереди (для spawn/chat/etc.)."""
        for m in self.modules[:]:
            handlers = self._module_handlers.get(id(m), {})
            handler = handlers.get(event)
            if handler is None:
                continue
            name = getattr(m, "name", "?")
            try:
                res = handler(*args)
                if asyncio.iscoroutine(res):
                    try:
                        async with asyncio.timeout(HANDLER_TIMEOUT):
                            await res
                    except (asyncio.TimeoutError, TimeoutError):
                        log.warn(f"таймаут в {event}", name)
                    except Exception as e:
                        # Падение одного модуля не должно лишать остальные
                        # события: иначе, например, сломанный on_chat
                        # блокирует !help у всех следующих модулей.
                        log.error(f"ошибка в {event}: {e}", name)
            except Exception as e:
                log.error(f"ошибка в {event}: {e}", name)
