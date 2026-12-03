from __future__ import annotations

from ..base import Module


class AutoRespawnModule(Module):
    name = "auto_respawn"
    description = "Respawns automatically after death"
    version = "1.0"

    async def on_death(self):
        print("[auto_respawn] bot died, respawning...")
        await self.bot.respawn()
