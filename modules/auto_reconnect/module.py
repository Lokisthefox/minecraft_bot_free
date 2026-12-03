from __future__ import annotations

import asyncio

from ..base import Module


class AutoReconnectModule(Module):
    name = "auto_reconnect"
    description = "Переподключается при разрыве соединения"
    version = "1.1"

    config_defaults = {
        "delay": 5.0,
        "max_attempts": 10,
    }

    def __init__(self, bot):
        super().__init__(bot)
        self._delay = max(0.0, float(self.config.get("delay", 5.0)))
        self._max = max(1, int(self.config.get("max_attempts", 10)))
        self._task: asyncio.Task | None = None

    async def on_disconnected(self, reason=None):
        # При ручной остановке ядро тоже шлёт on_disconnected (reason="user"),
        # но ставит user_stopped — переподключаться в этом случае нельзя.
        if self.bot.user_stopped:
            return
        if not self.bot.is_running:
            return
        if reason and "kicked" in str(reason).lower():
            print("[auto_reconnect] кик — не переподключаюсь")
            return
        if self._task and not self._task.done():
            return
        self._task = asyncio.create_task(self._loop())

    async def _loop(self):
        for attempt in range(1, self._max + 1):
            print(
                f"[auto_reconnect] попытка {attempt}/{self._max} "
                f"через {self._delay:.1f} сек..."
            )
            await asyncio.sleep(self._delay)
            if self.bot.user_stopped:
                return
            if self.bot.is_connected:
                return
            try:
                if self.bot.is_running:
                    await self.bot.stop()
                await self.bot.start()
                print("[auto_reconnect] подключён заново")
                return
            except Exception as e:
                print(f"[auto_reconnect] ошибка: {e}")
        print("[auto_reconnect] лимит попыток исчерпан")

    def cleanup(self):
        if self._task and not self._task.done():
            self._task.cancel()
        self._task = None
