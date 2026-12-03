from __future__ import annotations

from ..base import Module


class AntiAfkModule(Module):
    name = "anti_afk"
    description = "Прыгает раз в 30 сек, чтобы не кикало за AFK"
    version = "1.0"

    config_defaults = {
        "interval": 30,
    }

    def __init__(self, bot):
        super().__init__(bot)
        self._interval = max(1, int(self.config.get("interval", 30)))
        self._elapsed = 0

    async def on_tick(self):
        if not self.bot.is_connected:
            return
        self._elapsed += 1
        if self._elapsed >= self._interval:
            self._elapsed = 0
            await self.bot.jump()

    def cleanup(self):
        self._elapsed = 0
