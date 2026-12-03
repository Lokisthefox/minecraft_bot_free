"""Менеджер модулей.

Модуль — это пакет ``modules/<name>/`` с ``__init__.py``,
реэкспортирующим класс из ``module.py``.

Менеджер не знает о конкретных модулях: он находит наследников
:class:`modules.base.Module`, загружает/выгружает их и агрегирует
их вклад в статус и ``!help``.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import sys
import time
from pathlib import Path
from types import ModuleType
from typing import Any

from modules.base import Module

MAX_MODULES = 32
DISCOVER_TTL = 2.0
UNLOAD_TIMEOUT = 10.0


class ModuleManager:
    """Discovery, загрузка и выгрузка модулей."""

    def __init__(self, bot_controller: Any) -> None:
        self.bot = bot_controller

        #: Загруженные экземпляры: ``{name: module_instance}``.
        self.modules: dict[str, Module] = {}

        #: Найденные классы: ``{name: module_class}``.
        self._registry: dict[str, type[Module]] = {}

        #: Откуда взят модуль — для диагностики.
        self._sources: dict[str, str] = {}

        self._last_discover = 0.0
        self._last_dir_state: tuple[tuple[str, float], ...] | None = None

    # ==================== discovery ====================
    @staticmethod
    def _dir_state(pkg_path: Path) -> tuple[tuple[str, float], ...] | None:
        """Снимок всех ``*.py`` внутри ``modules`` для TTL-кэша."""
        try:
            files: list[tuple[str, float]] = []
            for path in pkg_path.rglob("*.py"):
                if "__pycache__" in path.parts:
                    continue
                files.append(
                    (str(path.relative_to(pkg_path)), path.stat().st_mtime)
                )
            return tuple(sorted(files))
        except Exception:
            return None

    def discover(self, force: bool = False) -> None:
        """Найти все модули-пакеты и обновить ``_registry``.

        Ошибка импорта одного модуля не мешает остальным.
        """
        import modules as pkg

        pkg_file = getattr(pkg, "__file__", None)
        if not pkg_file:
            print("[!] Не удалось определить путь пакета modules.")
            return

        pkg_path = Path(pkg_file).resolve().parent
        state = self._dir_state(pkg_path)
        now = time.monotonic()

        if (
            not force
            and state is not None
            and state == self._last_dir_state
            and self._registry
            and (now - self._last_discover) < DISCOVER_TTL
        ):
            return

        registry: dict[str, type[Module]] = {}
        sources: dict[str, str] = {}

        for entry in sorted(pkg_path.iterdir(), key=lambda p: p.name):
            if not entry.is_dir() or entry.name.startswith(("_", ".")):
                continue
            if not (entry / "__init__.py").exists():
                continue

            modname = f"modules.{entry.name}"
            mod = self._reload_module(modname)
            if mod is None:
                continue
            self._collect(mod, modname, entry, registry, sources)

        self._registry = registry
        self._sources = sources
        self._last_discover = now
        self._last_dir_state = state

    @staticmethod
    def _reload_module(modname: str) -> ModuleType | None:
        """Импортировать или перезагрузить модуль, не роняя discovery."""
        try:
            return ModuleManager._reload_package(modname)
        except Exception as exc:  # noqa: BLE001 — один модуль не должен ломать остальные
            print(f"[!] Ошибка загрузки {modname}: {exc}")
            return None

    @staticmethod
    def _reload_package(modname: str) -> ModuleType:
        """Перезагрузить пакет вместе с его подмодулями.

        Сначала перезагружаются листовые подмодули, затем сам пакет:
        так ``__init__.py`` переимпортирует уже обновлённые классы.
        """
        prefix = modname + "."
        children = [
            name
            for name, module in list(sys.modules.items())
            if name.startswith(prefix) and module is not None
        ]
        children.sort(key=lambda name: name.count("."), reverse=True)

        for child in children:
            try:
                importlib.reload(sys.modules[child])
            except Exception as exc:  # noqa: BLE001 — пакет может быть ещё валиден
                print(f"[!] Не удалось перезагрузить {child}: {exc}")

        if modname in sys.modules:
            return importlib.reload(sys.modules[modname])
        return importlib.import_module(modname)

    @staticmethod
    def _is_module_class(cls: type[Any], modname: str) -> bool:
        """Проверить, что класс объявлен именно этим пакетом."""
        if cls is Module or not issubclass(cls, Module):
            return False

        # Класс может лежать в modules.<pkg>.module, а __init__.py
        # лишь реэкспортирует его.
        owner = getattr(cls, "__module__", "")
        return owner == modname or owner.startswith(modname + ".")

    def _collect(
        self,
        mod: ModuleType,
        modname: str,
        source: Path,
        registry: dict[str, type[Module]],
        sources: dict[str, str],
    ) -> None:
        for _, cls in inspect.getmembers(mod, inspect.isclass):
            if not self._is_module_class(cls, modname):
                continue

            name = getattr(cls, "name", "")
            if not isinstance(name, str) or not name or name == "base":
                print(f"[!] {source}: у класса {cls.__name__} нет корректного name")
                continue

            if name in registry:
                print(
                    f"[!] Дубликат модуля '{name}': "
                    f"{sources.get(name, '?')} и {source}; оставляю первый."
                )
                continue

            registry[name] = cls
            sources[name] = str(source)

    # ==================== загрузка / выгрузка ====================
    async def load(self, name: str) -> bool:
        """Создать экземпляр модуля и дождаться ``on_load``.

        ``on_load`` может быть корутиной: её нужно дождаться до того, как
        модуль начнёт получать события. Если хук упал (sync или async) или
        не уложился в таймаут, загрузка полностью откатывается.
        """
        if self.bot.is_running:
            print("[!] Нельзя загружать модули, пока бот запущен.")
            return False
        if name in self.modules:
            print(f"[!] Модуль '{name}' уже загружен.")
            return False
        if len(self.modules) >= MAX_MODULES:
            print(f"[!] Лимит модулей ({MAX_MODULES}) достигнут.")
            return False

        self.discover()

        cls = self._registry.get(name)
        if cls is None:
            print(f"[!] Модуль '{name}' не найден.")
            return False

        try:
            inst = cls(self.bot)
        except Exception as exc:  # noqa: BLE001 — ошибка модуля не должна ронять меню
            print(f"[!] Ошибка инициализации модуля '{name}': {exc}")
            return False

        self.modules[name] = inst
        self.bot.register_module(inst)

        try:
            ok = await self._call_async(inst, "on_load")
        except BaseException:
            # Отмена (Ctrl+C, shutdown) не должна оставлять модуль
            # зарегистрированным в ядре.
            self._rollback(name, inst)
            raise

        if not ok:
            self._rollback(name, inst)
            print(f"[!] Модуль '{name}' не загружен (on_load упал), откат.")
            return False

        print(f"[+] Модуль '{name}' загружен.")
        return True

    def _rollback(self, name: str, inst: Module) -> None:
        """Снять модуль с ядра и очистить его ресурсы после сбоя on_load."""
        try:
            self.bot.unregister_module(inst)
        except Exception as exc:  # noqa: BLE001 — модуль всё равно убираем
            print(f"[!] Ошибка отвязки модуля '{name}': {exc}")
        self.modules.pop(name, None)
        try:
            inst.cleanup()
        except Exception:
            pass
        inst.bot = None

    async def unload(self, name: str, force: bool = False) -> bool:
        """Вызвать ``on_unload``/``cleanup`` и убрать модуль из ядра.

        ``on_unload`` может быть корутиной: её нужно дождаться, пока
        ``inst.bot`` ещё указывает на ядро. Иначе модуль завершает работу
        уже отвязанным и падает на первом же ``self.bot.*``.
        """
        if self.bot.is_running and not force:
            print("[!] Нельзя выгружать модули, пока бот запущен.")
            return False

        inst = self.modules.pop(name, None)
        if inst is None:
            print(f"[!] Модуль '{name}' не загружен.")
            return False

        try:
            self.bot.unregister_module(inst)
        except Exception as exc:  # noqa: BLE001 — модуль всё равно выгружаем
            print(f"[!] Ошибка отвязки модуля: {exc}")

        await self._call_async(inst, "on_unload")

        try:
            inst.cleanup()
        except Exception as exc:  # noqa: BLE001 — cleanup не должен мешать выгрузке
            print(f"[!] Ошибка cleanup модуля '{name}': {exc}")

        inst.bot = None
        print(f"[-] Модуль '{name}' выгружен.")
        return True

    async def unload_all(self, force: bool = False) -> None:
        for name in list(self.modules.keys()):
            try:
                await self.unload(name, force=force)
            except Exception as exc:  # noqa: BLE001 — один модуль не блокирует остальные
                print(f"[!] Ошибка выгрузки '{name}': {exc}")

    # ==================== информация ====================
    def list_modules(self) -> None:
        # Без force: discover() и так перечитывает каталог при изменении
        # mtime, а принудительный reload плодит новые классы на каждый показ.
        self.discover()

        print("\n--- МОДУЛИ ---")
        if not self._registry:
            print("  (модулей не найдено)")

        for name, cls in sorted(self._registry.items()):
            status = "ЗАГРУЖЕН" if name in self.modules else "выгружен"
            source = self._sources.get(name, "?")
            version = str(getattr(cls, "version", "?"))
            description = str(getattr(cls, "description", ""))
            print(
                f"  * {name:18s} [{status:9s}] "
                f"v{version:4s} — {description}"
            )
            print(f"      {source}")

        print("--------------")

    def get(self, name: str) -> Module | None:
        return self.modules.get(name)

    def loaded_names(self) -> list[str]:
        return list(self.modules.keys())

    def status(self) -> dict[str, Any]:
        """Собрать вклад всех загруженных модулей в общий статус."""
        out: dict[str, Any] = {}

        for name, inst in self.modules.items():
            try:
                data = inst.status()
            except Exception as exc:  # noqa: BLE001 — статус не должен падать
                print(f"[module {name}] status: {exc}")
                continue

            if isinstance(data, dict):
                out.update(data)

        return out

    def help_entries(self) -> dict[str, str]:
        """Собрать команды всех загруженных модулей."""
        out: dict[str, str] = {}

        for name, inst in self.modules.items():
            entries = getattr(inst, "help", {}) or {}
            if not isinstance(entries, dict):
                print(f"[module {name}] help должен быть словарём")
                continue

            for command, description in entries.items():
                if not command:
                    continue
                out[str(command)] = str(description)

        return out

    def help_text(self, prefix: str = "Команды: ") -> str:
        entries = self.help_entries()
        if not entries:
            return "Команды не зарегистрированы"
        return prefix + ", ".join(sorted(entries))

    # ==================== вызов хуков ====================
    async def _call_async(self, inst: Module, method: str, *args: Any) -> bool:
        """Вызвать хук и дождаться корутины.

        Таймаут не даёт зависшему хуку заблокировать загрузку/выгрузку.
        """
        handler = getattr(inst, method, None)
        if handler is None:
            return True

        try:
            result = handler(*args)
            if inspect.iscoroutine(result):
                await asyncio.wait_for(result, timeout=UNLOAD_TIMEOUT)
            return True
        except (asyncio.TimeoutError, TimeoutError):
            print(f"[module {inst.name}] таймаут в {method}")
            return False
        except Exception as exc:  # noqa: BLE001 — хук не должен ронять менеджер
            print(f"[module {inst.name}] ошибка в {method}: {exc}")
            return False
