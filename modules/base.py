"""Базовый контракт модулей и загрузка ``modules_config.json``.

Модули лежат в ``modules/<name>/`` и пишутся только на Python 3.12.
JS-кода в ``modules/`` быть не должно: Node-часть — это универсальные
примитивы в ``bot_server.js``.

Наследник ``Module`` объявляет:

* ``name``, ``description``, ``version``;
* ``config_defaults`` — дефолты, которые переопределяются секцией
  модуля из ``modules_config.json``;
* ``help`` — словарь ``{команда: описание}`` для агрегированного ``!help``.

Ядро вызывает хуки ``on_*``. Переопределять их не обязательно.
"""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

MODULES_CONFIG_PATH = Path(__file__).resolve().parent.parent / "modules_config.json"

# Глобальный кэш конфига — перезагружается только при изменении файла.
_config_cache: dict[str, Any] = {}
_config_mtime: float = 0.0
_config_loaded: bool = False


def load_root_config() -> dict[str, Any]:
    """Вернуть содержимое ``modules_config.json`` с кэшем по mtime.

    При любой ошибке чтения возвращается пустой словарь: модуль должен
    работать и на дефолтах.
    """
    global _config_cache, _config_mtime, _config_loaded

    try:
        mtime = MODULES_CONFIG_PATH.stat().st_mtime
    except OSError:
        _config_cache = {}
        _config_mtime = 0.0
        _config_loaded = False
        return {}

    # Пустой или битый файл тоже кэшируем: иначе он перечитывался бы на
    # каждый вызов и печатал предупреждение при инициализации каждого модуля.
    if _config_loaded and mtime == _config_mtime:
        return _config_cache

    try:
        # utf-8-sig: Блокнот Windows 11 может добавить BOM, из-за которого
        # json.loads падал и ВСЕ модули молча работали на дефолтах.
        data = json.loads(
            MODULES_CONFIG_PATH.read_text(encoding="utf-8-sig")
        )
        _config_cache = data if isinstance(data, dict) else {}
        if not isinstance(data, dict):
            print("[!] modules_config.json: ожидался JSON-объект — "
                  "используются значения по умолчанию")
    except Exception as exc:
        _config_cache = {}
        print(f"[!] modules_config.json: {exc} — используются значения "
              f"по умолчанию")

    _config_mtime = mtime
    _config_loaded = True
    return _config_cache


def get_module_config(name: str) -> dict[str, Any]:
    """Вернуть пользовательскую секцию конфига для модуля ``name``."""
    root = load_root_config()
    section = root.get(name)
    if not isinstance(section, dict):
        return {}
    # Копия, чтобы модуль не мог случайно изменить общий кэш.
    return copy.deepcopy(section)


class Module:
    """Базовый класс модуля.

    Модуль полностью владеет своей логикой, состоянием, чат-командами,
    конфигом и вкладом в статус. Ядро не должно знать о конкретных
    модулях ничего, кроме этого контракта.
    """

    name: str = "base"
    description: str = "Базовый модуль"
    version: str = "1.0"

    #: Дефолтные настройки модуля. Пользователь переопределяет их
    #: одноимённой секцией в ``modules_config.json``.
    config_defaults: dict[str, Any] = {}

    #: Команды для агрегированного ``!help``: ``{"!eat": "съесть еду"}``.
    help: dict[str, str] = {}

    def __init__(self, bot: Any) -> None:
        self.bot = bot

        defaults = getattr(type(self), "config_defaults", {}) or {}
        defaults = dict(defaults) if isinstance(defaults, dict) else {}

        try:
            user = get_module_config(self.name)
        except Exception as exc:  # noqa: BLE001 — конфиг не должен ронять модуль
            print(f"[module {self.name}] config: {exc}")
            user = {}

        self.config: dict[str, Any] = {**defaults, **user}

    # ==================== lifecycle ====================
    async def on_load(self) -> None: ...

    async def on_unload(self) -> None: ...

    async def on_connected(self) -> None: ...

    async def on_disconnected(self, reason: str | None = None) -> None: ...

    async def on_spawn(self) -> None: ...

    async def on_health_change(self, health: float, food: int) -> None: ...

    async def on_chat(self, username: str, message: str) -> None: ...

    async def on_message(
        self, text: str, position: str, links: list[str]
    ) -> None:
        """Системное сообщение сервера и ссылки из clickEvent."""
        ...

    async def on_death(self) -> None: ...

    async def on_tick(self) -> None: ...

    async def on_stopped(self) -> None: ...

    async def on_player_join(self, username: str) -> None: ...

    async def on_player_leave(self, username: str) -> None: ...

    async def on_event(self, event: str, data: dict[str, Any]) -> None:
        """Универсальная шина между модулями.

        Пример: woodcutter сообщает ``movement.claim``, follow_player
        сбрасывает своё состояние. Конкретные имена событий — дело
        модулей, ядро лишь доставляет их всем загруженным модулям.
        """

    # ==================== права ====================
    def can_command(self, username: str | None) -> bool:
        """Разрешено ли игроку управлять ботом (см. ``Settings.owners``).

        Модули, реагирующие на команды в чате, должны вызывать это
        перед действием. Информационные команды (``!pos``, ``!inv``,
        ``!help``) можно оставлять публичными.
        """
        check = getattr(self.bot, "is_owner", None)
        if check is None:
            return True
        return bool(check(username))

    # ==================== вклад модуля ====================
    def status(self) -> dict[str, Any]:
        """Дополнительные поля для общего статуса бота."""
        return {}

    def cleanup(self) -> None:
        """Синхронная очистка ресурсов при выгрузке."""
        pass

    def __repr__(self) -> str:
        return f"<{type(self).__name__} name={self.name!r} v{self.version}>"
