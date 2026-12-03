"""Шаблон нового модуля.

Скопируйте каталог::

    cp -r modules/_template modules/my_module

Затем переименуйте класс здесь и в ``__init__.py``, задайте свой ``name``
(он должен совпадать с именем каталога) и реализуйте нужные хуки.

Каталоги, имя которых начинается с ``_``, discovery пропускает, поэтому
шаблон не появляется в списке модулей.
"""

from __future__ import annotations

from typing import Any

from ..base import Module


class TemplateModule(Module):
    """Пример модуля: команда в чате, статус, событие и очистка."""

    #: Уникальное имя. Совпадает с каталогом и секцией modules_config.json.
    name = "template"
    description = "Шаблон нового модуля — скопируйте и переименуйте"
    version = "1.0"

    #: Дефолты. Пользователь переопределяет их секцией "template"
    #: в modules_config.json; отсутствующие ключи берутся отсюда.
    config_defaults = {
        "enabled": True,
        "greeting": "Привет",
        "answer_keywords": ["!template", "!шаблон"],
    }

    #: Команды для агрегированного !help.
    help = {
        "!template": "пример команды шаблонного модуля",
    }

    def __init__(self, bot: Any) -> None:
        super().__init__(bot)

        # Читаем настройки один раз и держим в полях модуля.
        self._enabled = bool(self.config.get("enabled", True))
        self._greeting = str(self.config.get("greeting", "Привет"))
        self._keywords = {
            str(keyword).strip().lower()
            for keyword in self.config.get("answer_keywords", [])
            if str(keyword).strip()
        }

        # Собственное состояние модуля: ядро о нём ничего не знает.
        self._requests = 0

    # ==================== вклад в общий статус ====================
    def status(self) -> dict[str, Any]:
        return {
            "Шаблон": "вкл" if self._enabled else "выкл",
        }

    # ==================== жизненный цикл ====================
    async def on_load(self) -> None:
        print(f"[{self.name}] загружен (v{self.version})")

    async def on_unload(self) -> None:
        print(f"[{self.name}] выгружен")

    async def on_spawn(self) -> None:
        # Пример реакции на подключение. Ничего не отправляем в чат,
        # чтобы шаблон не мешал на сервере.
        if self._enabled:
            print(f"[{self.name}] бот появился в мире")

    async def on_disconnected(self, reason: str | None = None) -> None:
        # Сбрасываем состояние, которое относится к конкретной сессии.
        self._requests = 0
        print(f"[{self.name}] соединение потеряно: {reason or 'unknown'}")

    # ==================== команды в чате ====================
    async def on_chat(self, username: str, message: str) -> None:
        if not self._enabled:
            return
        if not username or username == self.bot.settings.username:
            return
        if not self.can_command(username):
            return

        text = (message or "").strip().lower()
        if text not in self._keywords:
            return

        self._requests += 1

        # Сообщаем другим модулям через шину, не трогая их поля.
        self.bot.emit(
            "template.request",
            source=self.name,
            username=username,
            count=self._requests,
        )

        pos = self.bot.position
        await self.bot.send_chat(
            f"{username}, {self._greeting.lower()}! "
            f"Я на x={pos['x']:.0f}, y={pos['y']:.0f}, z={pos['z']:.0f}; "
            f"запросов: {self._requests}"
        )

    # ==================== события других модулей ====================
    async def on_event(self, event: str, data: dict[str, Any]) -> None:
        # Пример: другой модуль может отправить
        # bot.emit("example.ping", source="...")
        if event == "example.ping":
            await self.bot.send_chat(
                f"Получил example.ping от {data.get('source', '?')}"
            )

    # ==================== очистка ====================
    def cleanup(self) -> None:
        # Синхронно освобождаем ресурсы: отменяем задачи, закрываем файлы.
        self._requests = 0
