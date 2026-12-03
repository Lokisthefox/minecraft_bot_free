import json
import os
import re
import tempfile
from dataclasses import dataclass, asdict, field
from pathlib import Path

MAX_OWNERS = 16

MINECRAFT_VERSIONS = [
    "1.8.9", "1.9.4", "1.10.2", "1.11.2", "1.12.2",
    "1.13.2", "1.14.4", "1.15.2", "1.16.5",
    "1.17.1", "1.18.2", "1.19.2", "1.19.4",
    "1.20", "1.20.1", "1.20.2", "1.20.3", "1.20.4", "1.20.5", "1.20.6",
    "1.21", "1.21.1", "1.21.2", "1.21.3", "1.21.4",
    "1.21.5", "1.21.6", "1.21.7", "1.21.8",
    "1.21.9", "1.21.10", "1.21.11",
    "26.1", "26.2", "26.3",
]

CONFIG_PATH = Path(__file__).parent / "config.json"


def validate_version(v: str) -> bool:
    return v in MINECRAFT_VERSIONS


@dataclass
class Settings:
    username: str | None = None
    host: str | None = None
    port: int | None = None
    version: str | None = None
    #: Ники, которым разрешено управлять ботом из чата.
    #: Пустой список = команды открыты всем (см. README).
    owners: list[str] = field(default_factory=list)

    @staticmethod
    def parse_owners(value: object) -> list[str]:
        """Разобрать список владельцев из строки или JSON-массива."""
        if isinstance(value, str):
            parts = re.split(r"[,;]", value)
        elif isinstance(value, (list, tuple, set)):
            parts = [str(v) for v in value]
        else:
            return []

        out: list[str] = []
        seen: set[str] = set()
        for part in parts:
            name = part.strip()
            if not name or len(name) > 32:
                continue
            key = name.casefold()
            if key in seen:
                continue
            seen.add(key)
            out.append(name)
            if len(out) >= MAX_OWNERS:
                break
        return out

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "Settings":
        if not path.exists():
            return cls()
        try:
            # utf-8-sig: Блокнот Windows 11 может сохранить config.json с BOM.
            with path.open("r", encoding="utf-8-sig") as f:
                data = json.load(f)
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as e:
            print(f"[!] Не удалось прочитать {path.name}: {e}. Использую пустые настройки.")
            return cls()

        if not isinstance(data, dict):
            print(f"[!] {path.name}: ожидался JSON-объект, получено "
                  f"{type(data).__name__}. Использую пустые настройки.")
            return cls()

        s = cls()
        if isinstance(data.get("username"), str) and data["username"].strip():
            s.username = data["username"].strip()
        if isinstance(data.get("host"), str) and data["host"].strip():
            s.host = data["host"].strip()
        raw_port = data.get("port")
        if not isinstance(raw_port, bool):  # True/False — это не порт
            try:
                p = int(raw_port)
                if 1 <= p <= 65535:
                    s.port = p
            except (TypeError, ValueError):
                pass
        v = data.get("version")
        if isinstance(v, str) and validate_version(v):
            s.version = v
        elif v:
            print(f"[!] Сохранённая версия '{v}' неизвестна — сброшена.")
        s.owners = cls.parse_owners(data.get("owners"))
        return s

    def save(self, path: Path = CONFIG_PATH) -> None:
        data = asdict(self)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(
                prefix=".config_", suffix=".tmp", dir=str(path.parent)
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, path)
            except Exception:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
        except OSError as e:
            print(f"[!] Не удалось сохранить {path.name}: {e}")

    def reset(self, path: Path = CONFIG_PATH) -> None:
        self.username = None
        self.host = None
        self.port = None
        self.version = None
        self.owners = []
        try:
            if path.exists():
                path.unlink()
        except OSError as e:
            print(f"[!] Не удалось удалить {path.name}: {e}")