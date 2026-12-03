"""Загрузка ``.env`` без внешних зависимостей.

Формат — по одной паре ``KEY=VALUE`` на строку. Поддерживаются пустые
строки, комментарии ``#``, префикс ``export``, значения в одинарных или
двойных кавычках и inline-комментарии. Файл читается как ``utf-8-sig``,
поэтому BOM от Блокнота Windows 11 не мешает.

Приоритет: уже заданные переменные окружения не перезаписываются.
``.env`` — удобный дефолт, а не способ незаметно подменить окружение.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

ENV_PATH = Path(__file__).resolve().parent / ".env"
MAX_ENV_BYTES = 64 * 1024

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse_env(text: str) -> dict[str, str]:
    """Разобрать содержимое ``.env`` в словарь (без побочных эффектов)."""
    values: dict[str, str] = {}

    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export") and len(line) > 6 and line[6].isspace():
            line = line[6:].lstrip()
        if "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        if not _KEY_RE.match(key):
            continue

        value = value.strip()
        if value[:1] in ("'", '"'):
            # Значение в кавычках: берём содержимое до парной кавычки,
            # всё после неё (например, комментарий) игнорируем.
            quote = value[0]
            end = value.find(quote, 1)
            if end != -1:
                value = value[1:end]
            else:
                # Незакрытая кавычка: не тащим её в значение (типичная
                # опечатка в .env), считаем остаток строки значением.
                value = value[1:]
        else:
            comment = value.find(" #")
            if comment != -1:
                value = value[:comment].rstrip()

        values[key] = value

    return values


def load_env(
    path: Path | str | None = None,
    *,
    override: bool = False,
) -> dict[str, str]:
    """Загрузить ``.env`` в ``os.environ`` и вернуть применённые пары.

    Ошибки чтения игнорируются: отсутствие или порча файла не должны
    мешать запуску бота. Повторный вызов перечитывает файл, но уже
    заданные переменные не трогает (если ``override=False``).
    """
    env_path = Path(path) if path is not None else ENV_PATH
    try:
        if env_path.stat().st_size > MAX_ENV_BYTES:
            return {}
        text = env_path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return {}

    applied: dict[str, str] = {}
    for key, value in parse_env(text).items():
        if not override and key in os.environ:
            continue
        os.environ[key] = value
        applied[key] = value
    return applied
