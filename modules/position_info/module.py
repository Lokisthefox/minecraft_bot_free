from __future__ import annotations

from ..base import Module


class PositionInfoModule(Module):
    name = "position_info"
    description = "Команда !pos — координаты бота"
    version = "1.1"

    help = {
        "!pos": "координаты бота",
    }

    async def on_chat(self, username, message):
        if not username or username == self.bot.settings.username:
            return
        if (message or "").strip().lower() != "!pos":
            return
        p = self.bot.position
        await self.bot.send_chat(
            f"Я на x={p['x']:.1f}, y={p['y']:.1f}, z={p['z']:.1f}"
        )
