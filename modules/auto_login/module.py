from __future__ import annotations

import asyncio
import os

from env_loader import load_env

from ..base import Module

PASSWORD_ENV = "MC_PASSWORD"
MAX_CHAT = 256


class AutoLoginModule(Module):
    name = "auto_login"
    description = "Sends /login or /register after spawn (password from .env)"
    version = "1.2"

    config_defaults = {
        "register": False,
        "delay": 1.0,
    }

    def _password(self) -> str:
        # Повторный вызов безопасен: уже заданное окружение не перезаписывается,
        # поэтому приоритет у реальных переменных, а .env — удобный дефолт.
        load_env()
        return os.environ.get(PASSWORD_ENV, "")

    async def on_spawn(self):
        # strip убирает случайный \r/пробел в конце строки .env; внутренние
        # пробелы оставляем для явной проверки ниже.
        password = self._password().strip()
        if not password:
            print(f"[auto_login] {PASSWORD_ENV} не задан — добавьте его в .env")
            return

        # Старый пароль из modules_config.json больше не используется:
        # предупреждаем, чтобы его убрали из файла, а не хранили в git.
        if self.config.get("password"):
            print("[auto_login] password из modules_config.json игнорируется — "
                  "перенесите его в .env")

        if "\n" in password or "\r" in password:
            print("[auto_login] пароль содержит перевод строки — пропуск")
            return

        if any(ch.isspace() for ch in password):
            # В команде Minecraft пробел разделяет аргументы: /login a b
            # уйдёт как два аргумента, и пароль заведомо будет неверным.
            print("[auto_login] пароль содержит пробелы/табы — пропуск "
                  "(Minecraft разделил бы его на аргументы)")
            return

        register = bool(self.config.get("register", False))
        delay = max(0.0, float(self.config.get("delay", 1.0)))
        if delay:
            await asyncio.sleep(delay)

        if register:
            command = f"/register {password} {password}"
        else:
            command = f"/login {password}"

        if len(command) > MAX_CHAT:
            print("[auto_login] команда длиннее лимита чата — пропуск")
            return

        # sensitive=True: пароль не попадает в консоль и файл лога.
        await self.bot.send_chat(command, sensitive=True)
        print("[auto_login] command sent")
