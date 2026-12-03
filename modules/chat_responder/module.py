from __future__ import annotations

from ..base import Module


class ChatResponderModule(Module):
    name = "chat_responder"
    description = "Отвечает: !help, !hp, !food, !game"
    version = "1.5"

    help = {
        "!help": "список команд",
        "!hp": "здоровье бота",
        "!food": "голод и сатюрация",
        "!game": "режим игры и сложность",
    }

    def __init__(self, bot):
        super().__init__(bot)
        self._handlers = {
            "!help": self._cmd_help,
            "!hp": self._cmd_hp,
            "!food": self._cmd_food,
            "!game": self._cmd_game,
        }

    async def on_chat(self, username, message):
        if not username or username == self.bot.settings.username:
            return
        msg = (message or "").strip().lower()
        handler = self._handlers.get(msg)
        if handler is None:
            return
        await handler()

    async def _cmd_help(self):
        await self.bot.send_chat(self.bot.help_text())

    async def _cmd_hp(self):
        hp = round(float(self.bot.health), 1)
        await self.bot.send_chat(f"HP: {hp}")

    async def _cmd_food(self):
        food = self.bot.food
        sat = round(float(self.bot.food_saturation), 1)
        gm = self.bot.game_mode or "?"
        df = self.bot.difficulty or "?"
        note = ""
        if self.bot.hunger_blocked:
            note = f" ⚠ голод не тратится ({df}/{gm})"
        await self.bot.send_chat(
            f"Голод: {food}/20, сатюрация: {sat}{note}"
        )

    async def _cmd_game(self):
        info = await self.bot.get_game_info()
        if not info or not info.get("connected"):
            await self.bot.send_chat("Нет данных об игре")
            return
        gm = info.get("game_mode", "?")
        df = info.get("difficulty", "?")
        if df is None:
            df = "?"
        hardcore = info.get("hardcore", False)
        food = info.get("food")
        sat = info.get("food_saturation")
        if food is None:
            food = "?"
        if isinstance(sat, (int, float)):
            sat = round(float(sat), 1)
        elif sat is None:
            sat = "?"
        hc = " (hardcore)" if hardcore else ""
        line = (f"GameMode: {gm}{hc} | Difficulty: {df} | "
                f"Голод: {food}/20 | Сатюрация: {sat}")
        if df == "peaceful" or gm in ("creative", "spectator"):
            line += " | ⚠ голод НЕ уменьшается"
        await self.bot.send_chat(line)
