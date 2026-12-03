from __future__ import annotations

import asyncio
import gc
import os
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from bot_controller import BotController
    from module_manager import ModuleManager


def _mem_mb() -> float | None:
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / 1024 / 1024
    except Exception:
        pass
    try:
        import sys
        import resource
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        # Linux/macOS считают по-разному: KiB против байт.
        if sys.platform == "darwin":
            return rss / 1024 / 1024
        return rss / 1024
    except Exception:
        pass
    return None


def _open_fds() -> int | None:
    # Linux: быстрый и точный подсчёт через procfs.
    try:
        return len(os.listdir(f"/proc/{os.getpid()}/fd"))
    except Exception:
        pass
    # Windows: у Process есть num_handles(); POSIX — num_fds().
    try:
        import psutil
        proc = psutil.Process(os.getpid())
        num_handles = getattr(proc, "num_handles", None)
        if callable(num_handles):
            return int(num_handles())
        num_fds = getattr(proc, "num_fds", None)
        if callable(num_fds):
            return int(num_fds())
    except Exception:
        pass
    return None


def _live_tasks() -> int:
    try:
        return sum(1 for t in asyncio.all_tasks() if not t.done())
    except Exception:
        return 0


async def snapshot(bot: "BotController", mm: "ModuleManager") -> dict[str, Any]:
    """Лёгкий снимок — БЕЗ gc.collect() (вызывать в горячем пути нельзя)."""
    bot_tasks = getattr(bot, "_tasks", set())
    bridge = getattr(bot, "_bridge", None)
    bridge_alive = bool(bridge) and not getattr(bridge, "_closed", True)
    return {
        "Память, MB":          _mem_mb(),
        "Открытые файлы/FD":   _open_fds(),
        "Задач asyncio (все)": _live_tasks(),
        "Задач бота (трек)":   len(bot_tasks),
        "Модулей загружено":   len(mm.modules),
        "Бот запущен":         bot.is_running,
        "Бот подключён":       bot.is_connected,
        "Node-процесс":        "жив" if bridge_alive else "мёртв",
        "Объектов в GC":       len(gc.get_objects()),
    }


async def force_cleanup(bot: "BotController", mm: "ModuleManager") -> None:
    """Жёсткая очистка — остановить бота, выгрузить модули, отменить задачи, GC."""
    if bot.is_running:
        try:
            await bot.stop(user_initiated=True)
        except Exception as e:
            print(f"[cleanup] stop: {e}")
    await mm.unload_all(force=True)

    tasks = list(getattr(bot, "_tasks", set()) or [])
    for t in tasks:
        if not t.done():
            try:
                t.cancel()
            except Exception:
                pass
    same_loop = [t for t in tasks if not t.done()]
    if same_loop:
        try:
            async with asyncio.timeout(2.0):
                await asyncio.gather(*same_loop, return_exceptions=True)
        except Exception:
            pass
    try:
        (bot._tasks or set()).clear()
    except Exception:
        pass

    gc.collect()