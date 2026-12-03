from __future__ import annotations

import asyncio
import time

from ..base import Module


FOOD_PRIORITY = [
    "golden_apple", "enchanted_golden_apple",
    "cooked_beef", "cooked_porkchop", "cooked_mutton",
    "cooked_chicken", "cooked_rabbit", "cooked_cod", "cooked_salmon",
    "bread", "baked_potato", "golden_carrot",
    "apple", "carrot", "melon_slice", "sweet_berries", "cookie",
    "beef", "porkchop", "mutton", "chicken", "rabbit", "cod", "salmon",
    "potato",
]


class AutoEatModule(Module):
    name = "auto_eat"
    description = "Автоматически ест при низком голоде"
    version = "1.7"

    config_defaults = {
        "threshold": 17,
        "verbose": True,
        "eat_attempts": 3,
        "retry_delay": 0.5,
        "consume_wait": 1.2,
    }

    help = {
        "!eat": "съесть еду",
        "!eatdebug": "диагностика еды",
    }

    def __init__(self, bot):
        super().__init__(bot)
        self._threshold = int(self.config.get("threshold", 17))
        self._cooldown = 0
        self._verbose = bool(self.config.get("verbose", True))
        self._miss_streak = 0
        self._backoff_until = 0.0
        self._last_tick_log = 0.0
        self._busy = False
        self._attempts = max(1, int(self.config.get("eat_attempts", 3)))
        self._retry_delay = max(0.0, float(self.config.get("retry_delay", 0.5)))
        self._consume_wait = max(0.0, float(self.config.get("consume_wait", 1.2)))

    # ==================== поиск еды ====================
    @staticmethod
    def _find_food(inventory: dict[str, int]) -> str | None:
        for name in FOOD_PRIORITY:
            if int(inventory.get(name, 0)) > 0:
                return name
        return None

    @staticmethod
    def _inventory_food(inventory: dict[str, int]) -> list[dict]:
        out = []
        for name in FOOD_PRIORITY:
            count = int(inventory.get(name, 0))
            if count > 0:
                out.append({"name": name, "count": count})
        return out

    # ==================== одна попытка ====================
    async def _eat_once(self) -> dict:
        food_before = float(self.bot.food)
        sat_before = float(self.bot.food_saturation)

        if food_before >= 20:
            return {
                "ate": False, "reason": "food_full",
                "food_before": food_before, "food_after": food_before,
                "sat_before": sat_before, "sat_after": sat_before,
            }

        inventory = await self.bot.refresh_inventory()
        item = self._find_food(inventory)
        if not item:
            return {
                "ate": False, "reason": "no_food",
                "food_before": food_before, "food_after": food_before,
                "sat_before": sat_before, "sat_after": sat_before,
                "inventory_food": None,
            }

        count_before = int(inventory.get(item, 0))

        if not await self.bot.equip(item):
            return {
                "ate": False, "reason": "equip_failed", "item": item,
                "food_before": food_before, "food_after": food_before,
                "sat_before": sat_before, "sat_after": sat_before,
                "count_before": count_before, "count_after": count_before,
            }

        if not await self.bot.consume():
            inventory_after = await self.bot.refresh_inventory()
            return {
                "ate": False, "reason": "consume_failed", "item": item,
                "food_before": food_before,
                "food_after": float(self.bot.food),
                "sat_before": sat_before,
                "sat_after": float(self.bot.food_saturation),
                "count_before": count_before,
                "count_after": int(inventory_after.get(item, 0)),
            }

        await asyncio.sleep(self._consume_wait)
        inventory_after = await self.bot.refresh_inventory()
        food_after = float(self.bot.food)
        sat_after = float(self.bot.food_saturation)
        count_after = int(inventory_after.get(item, 0))

        consumed = count_after < count_before or food_after != food_before
        if not consumed:
            print(
                f"[auto_eat] НЕ СРАБОТАЛО ({item}) — "
                f"food={food_before}→{food_after}, "
                f"sat={sat_before}→{sat_after}, "
                f"count={count_before}→{count_after}"
            )
            return {
                "ate": False, "reason": "not_consumed", "item": item,
                "food_before": food_before, "food_after": food_after,
                "sat_before": sat_before, "sat_after": sat_after,
                "count_before": count_before, "count_after": count_after,
            }

        print(
            f"[auto_eat] съел {item} — "
            f"food={food_before}→{food_after}, "
            f"sat={sat_before}→{sat_after}, "
            f"count={count_before}→{count_after}"
        )
        return {
            "ate": True, "item": item,
            "food_before": food_before, "food_after": food_after,
            "sat_before": sat_before, "sat_after": sat_after,
            "count_before": count_before, "count_after": count_after,
        }

    async def _eat(self, force: bool) -> dict:
        if not self.bot.is_connected:
            return {"ate": False, "reason": "not connected"}

        food = float(self.bot.food)
        if not force and food > self._threshold:
            inventory = self.bot.get_inventory()
            return {
                "ate": False, "reason": "not_hungry",
                "food": food, "threshold": self._threshold,
                "food_in_inventory": "yes" if self._find_food(inventory) else "no",
            }

        if not force and self.bot.hunger_blocked:
            return {
                "ate": False, "reason": "hunger_blocked",
                "food": food, "threshold": self._threshold,
            }

        last: dict | None = None
        for attempt in range(self._attempts):
            last = await self._eat_once()
            if last.get("ate"):
                return last
            reason = last.get("reason", "")
            if reason in ("no_food", "food_full"):
                return last
            if reason in ("consume_failed", "not_consumed", "equip_failed"):
                if attempt + 1 < self._attempts:
                    await asyncio.sleep(self._retry_delay)
                continue
            break
        return last or {"ate": False, "reason": "unknown"}

    async def force_eat(self) -> dict:
        """Принудительно поесть (используется командой !eat)."""
        if not self.bot.is_connected:
            return {"ate": False, "reason": "not connected"}
        if self._busy:
            # Тик уже ест: второй consume() подряд ломает инвентарь/сервер
            # и может «съесть» два предмета за один вызов.
            return {"ate": False, "reason": "busy"}
        self._busy = True
        try:
            return await self._eat(force=True)
        finally:
            self._busy = False

    # ==================== тик ====================
    async def on_tick(self):
        if not self.bot.is_connected:
            return
        if self._busy:
            return
        if self._cooldown > 0:
            self._cooldown -= 1
            return

        now = time.monotonic()

        if self._verbose and (now - self._last_tick_log) > 10:
            self._last_tick_log = now
            food = self.bot.food
            if food <= self._threshold:
                print(
                    f"[auto_eat] tick food={food} threshold={self._threshold} "
                    f"blocked={self.bot.hunger_blocked} "
                    f"backoff={'yes' if now < self._backoff_until else 'no'}"
                )

        if now < self._backoff_until:
            return

        if self.bot.food > self._threshold:
            return

        if self.bot.hunger_blocked:
            if self._verbose:
                print(
                    f"[auto_eat] пропуск: hunger_blocked "
                    f"({self.bot.difficulty}/{self.bot.game_mode})"
                )
            self._backoff_until = now + 30.0
            return

        self._busy = True
        try:
            result = await self._eat(force=False)
        finally:
            self._busy = False

        if not isinstance(result, dict):
            return

        # _eat() мог занять несколько секунд: backoff считаем от текущего
        # момента, иначе он окажется короче задуманного.
        now = time.monotonic()

        ate = bool(result.get("ate"))
        reason = result.get("reason", "")

        if ate:
            if self._verbose:
                item = result.get("item", "?")
                fb = result.get("food_before")
                fa = result.get("food_after")
                sb = result.get("sat_before")
                sa = result.get("sat_after")
                print(f"[auto_eat] съел {item}: "
                      f"food {fb}→{fa}, sat {sb}→{sa}")
            self._cooldown = 3
            self._miss_streak = 0
            self._backoff_until = 0.0
            return

        if reason in ("no_food", "food_full"):
            if self._verbose and reason == "no_food":
                print(f"[auto_eat] нет еды в инвентаре (food={self.bot.food})")
            self._backoff_until = now + 10.0
            return

        if reason in ("not_hungry",):
            return

        self._miss_streak += 1
        if self._verbose:
            item = result.get("item", "?")
            fb = result.get("food_before")
            fa = result.get("food_after")
            sb = result.get("sat_before")
            sa = result.get("sat_after")
            err = result.get("error", "")
            print(f"[auto_eat] НЕ съел {item} ({reason}): "
                  f"food {fb}→{fa}, sat {sb}→{sa}"
                  + (f", error: {err}" if err else ""))

        if self._miss_streak >= 3:
            self._backoff_until = now + 15.0
            self._miss_streak = 0

    # ==================== чат ====================
    async def on_chat(self, username, message):
        if not username or username == self.bot.settings.username:
            return
        if not self.can_command(username):
            return
        msg = (message or "").strip().lower()
        if msg == "!eat":
            await self._cmd_eat()
        elif msg == "!eatdebug":
            await self._cmd_eat_debug()

    async def _cmd_eat(self):
        result = await self.force_eat()
        if result.get("ate"):
            item = result.get("item", "?")
            fb = result.get("food_before")
            fa = result.get("food_after")
            await self.bot.send_chat(f"Съел {item}: голод {fb} → {fa}")
            return

        reason = result.get("reason", "unknown")
        if reason == "no_food":
            await self.bot.send_chat("Нет еды в инвентаре")
        elif reason == "food_full":
            await self.bot.send_chat("Голод уже полный (20/20)")
        elif reason == "busy":
            await self.bot.send_chat("Уже ем, подожди")
        elif reason == "not_consumed":
            fb = result.get("food_before")
            fa = result.get("food_after")
            sb = result.get("sat_before")
            sa = result.get("sat_after")
            await self.bot.send_chat(
                f"Не удалось поесть: food {fb}→{fa}, sat {sb}→{sa}"
            )
        else:
            err = result.get("error", "")
            await self.bot.send_chat(
                f"Ошибка еды: {reason}" + (f" ({err})" if err else "")
            )

    async def _cmd_eat_debug(self):
        if not self.bot.is_connected:
            await self.bot.send_chat("eat_debug: нет подключения")
            return

        inventory = await self.bot.refresh_inventory()
        foods = self._inventory_food(inventory)
        if not foods:
            food_list = "нет"
        else:
            food_list = ", ".join(
                f"{f['name']}×{f['count']}" for f in foods[:5]
            )
            if len(foods) > 5:
                food_list += f" (+{len(foods) - 5})"

        food = self.bot.food
        sat = round(float(self.bot.food_saturation), 1)
        gm = self.bot.game_mode or "?"
        df = self.bot.difficulty or "?"
        can_eat = food < 20
        await self.bot.send_chat(
            f"food={food}/20 sat={sat} gm={gm} df={df} "
            f"еда=[{food_list}] can_eat={can_eat}"
        )

    def cleanup(self):
        self._cooldown = 0
        self._miss_streak = 0
        self._backoff_until = 0.0
        self._last_tick_log = 0.0
        self._busy = False
