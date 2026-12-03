from __future__ import annotations

import asyncio

from ..base import Module


class InventoryViewerModule(Module):
    name = "inventory_viewer"
    description = "Команда !inv в чате — показывает инвентарь"
    version = "1.1"

    help = {
        "!inv": "показать инвентарь",
    }

    async def on_chat(self, username, message):
        if not username or username == self.bot.settings.username:
            return
        if (message or "").strip().lower() != "!inv":
            return

        inv = await self.bot.refresh_inventory()
        if not inv:
            await self.bot.send_chat("Инвентарь пуст")
            return

        total = sum(int(c) for c in inv.values())
        slots = len(inv)
        await self.bot.send_chat(f"Инвентарь: {slots} видов, {total} предметов")

        # Лимит чата Minecraft — 256 символов: собираем сообщения не только
        # по 5 предметов, но и по фактической длине.
        chunk: list[tuple[str, int]] = []
        length = 0
        for name, count in inv.items():
            part = f"{name}×{count}"
            extra = len(part) + (2 if chunk else 0)
            if chunk and (len(chunk) >= 5 or length + extra > 240):
                await self.bot.send_chat(
                    ", ".join(f"{n}×{c}" for n, c in chunk)
                )
                await asyncio.sleep(0.4)
                chunk = []
                length = 0
                extra = len(part)
            chunk.append((name, count))
            length += extra
        if chunk:
            await self.bot.send_chat(", ".join(f"{n}×{c}" for n, c in chunk))
