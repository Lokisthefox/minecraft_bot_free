from __future__ import annotations

import re

from ..base import Module


# «стой!», «!stop.», «!follow,» — хвостовая пунктуация не должна мешать
# распознаванию команды.
_TRAIL_PUNCT = re.compile(r"[\s\.\,\?\;\:\!]+$")
_LEAD_SEP = re.compile(r"^[\s\.\,\?\;\:\!]+")


class FollowPlayerModule(Module):
    name = "follow_player"
    description = "Следует за игроком по команде в чате (лимит дистанции)"
    version = "1.3"

    help = {
        "!follow": "идти за игроком",
        "!stop": "остановить следование",
    }

    config_defaults = {
        "distance": 2,
        "max_dist": 10,
        "follow_keywords": ["за мной", "!follow", "иди за мной"],
        "stop_keywords": ["стой", "!stop", "стоп"],
    }

    def __init__(self, bot):
        super().__init__(bot)
        self._distance = int(self.config.get("distance", 2))
        self._max_dist = float(self.config.get("max_dist", 10.0))

        self._follow_keywords = [
            k.lower().strip()
            for k in self.config.get(
                "follow_keywords", ["за мной", "!follow", "иди за мной"]
            )
            if k.strip()
        ]
        self._stop_keywords = [
            k.lower().strip()
            for k in self.config.get(
                "stop_keywords", ["стой", "!stop", "стоп"]
            )
            if k.strip()
        ]

        self._target: str | None = None

    def status(self) -> dict:
        return {"Следую за": self._target or "—"}

    async def on_load(self):
        if self.bot.is_connected and not self.bot.pathfinder_ready:
            print("[follow_player] ВНИМАНИЕ: pathfinder не загружен.")
            print("                Установите: npm install mineflayer-pathfinder")

    async def on_spawn(self):
        if not self.bot.pathfinder_ready:
            print("[follow_player] pathfinder не готов после spawn — проверьте установку")

    async def on_event(self, event, data):
        # Другой модуль (например, woodcutter) забирает управление
        # движением — сбрасываем своё состояние и обязательно гасим
        # pathfinder, иначе бот продолжит идти за старой целью и будет
        # бороться с новым владельцем движения.
        if event in ("follow.stop", "movement.claim"):
            if not self._target:
                return
            self._target = None
            await self.bot.stop_pathfinding()

    @staticmethod
    def _norm(msg: str) -> str:
        return _TRAIL_PUNCT.sub("", msg.strip().lower())

    @staticmethod
    def _match_keyword(msg: str, keywords: list[str]) -> str | None:
        if not msg:
            return None
        for kw in keywords:
            if (msg == kw
                    or msg.startswith(kw + " ")
                    or msg.startswith(kw + ",")
                    or msg.startswith(kw + ".")):
                return kw
        return None

    def _resolve_player(self, name: str) -> str:
        target_lower = name.lower()
        for candidate in self.bot.get_players():
            if candidate.lower() == target_lower:
                return candidate
        return name

    async def on_chat(self, username, message):
        if not username:
            return
        if username == self.bot.settings.username:
            return
        if not self.can_command(username):
            return

        msg = self._norm(message or "")
        if not msg:
            return

        # ---------- СТОП ----------
        if self._match_keyword(msg, self._stop_keywords) is not None:
            prev = self._target
            if prev:
                await self.bot.stop_pathfinding()
                self._target = None
                await self.bot.send_chat(f"Больше не иду за {prev}")
            return

        # ---------- FOLLOW ----------
        target = None
        kw = self._match_keyword(msg, self._follow_keywords)
        if kw is not None:
            if msg == kw:
                target = username
            else:
                rest = _LEAD_SEP.sub("", msg[len(kw):].strip())
                parts = rest.split()
                if parts:
                    target = parts[0]

        if target is None:
            return

        target = self._resolve_player(target)

        if not self.bot.pathfinder_ready:
            await self.bot.send_chat("pathfinder не загружен, не могу идти")
            print("[follow_player] pathfinder_ready=False — команда отклонена")
            return

        # ---------- проверка дистанции ----------
        dist = self.bot.get_player_distance(target)
        print(f"[follow_player] distance to '{target}' = "
              f"{dist if dist is None else f'{dist:.1f}'} (max {self._max_dist})")

        if dist is None:
            await self.bot.send_chat(f"Не вижу игрока {target}")
            return

        if dist > self._max_dist:
            await self.bot.send_chat(
                f"{target} слишком далеко ({dist:.0f} блоков, максимум "
                f"{int(self._max_dist)}). Подойди ближе."
            )
            return

        # ---------- запуск следования ----------
        prev = self._target
        ok = await self.bot.follow_player(target, self._distance)

        if not ok:
            await self.bot.send_chat(f"Не удалось начать следование за {target}")
            return

        self._target = target

        if prev and prev.lower() != target.lower():
            await self.bot.send_chat(f"Переключаюсь с {prev} на {target}")
        elif target.lower() == username.lower():
            await self.bot.send_chat(f"Иду за тобой, {username} ({dist:.0f} блоков)")
        else:
            await self.bot.send_chat(f"Иду за {target} ({dist:.0f} блоков)")

    async def on_disconnected(self, reason=None):
        self._target = None

    def cleanup(self):
        self._target = None
