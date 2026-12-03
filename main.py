import asyncio
import gc
import os
import signal
import sys

from settings import Settings, MINECRAFT_VERSIONS, validate_version
from bot_controller import BotController
from module_manager import ModuleManager
from resource_monitor import snapshot, force_cleanup
from console_logger import log
from env_loader import load_env


MENU = """
╔════════════ МЕНЮ УПРАВЛЕНИЯ ════════════╗
  1. Подключиться к серверу        {conn}
  2. Отключиться от сервера
  3. Установить никнейм            [{username}]
  4. Установить IP сервера         [{host}]
  5. Установить порт               [{port}]
  6. Установить версию Minecraft   [{version}]
  7. Показать статус
  8. Загрузить модуль
  9. Выгрузить модуль
 10. Список модулей
 11. Мониторинг ресурсов
 12. Принудительная очистка
 13. Сбросить настройки (config.json)
 14. Переключить уровень логов
 15. Владельцы команд (чат)
  0. Выход
╚═════════════════════════════════════════╝
   (настройки хранятся в config.json)
"""


_LEVELS = ["error", "warn", "event", "action", "chat", "stats", "info", "debug"]


class _StdinClosed(Exception):
    """stdin закрыт (EOF): дальше спрашивать пользователя бессмысленно."""


class Application:
    def __init__(self):
        self.settings = Settings.load()
        self.bot = BotController(self.settings)
        self.mm = ModuleManager(self.bot)
        self.mm.discover()
        self._shutting_down = False
        self._stopping = False
        self._level_idx = _LEVELS.index("info")

        if self.settings.username or self.settings.host:
            log.info(f"настройки из config.json: "
                     f"{self.settings.username or '—'} → "
                     f"{self.settings.host or '—'}:{self.settings.port or '—'} "
                     f"(MC {self.settings.version or '—'})", "config")

        if not self.settings.owners:
            log.warn("владельцы команд не заданы — управлять ботом из чата "
                     "может любой игрок (п.15)", "config")
        else:
            log.info(f"владельцы команд: {', '.join(self.settings.owners)}", "config")

    @staticmethod
    async def prompt(text):
        try:
            return (await asyncio.to_thread(input, text)).strip()
        except (EOFError, OSError, ValueError, RuntimeError):
            # stdin закрыт (пайп, перенаправление, закрытая консоль) —
            # не подставляем фиктивное значение и не зацикливаемся.
            raise _StdinClosed() from None

    def locked(self):
        if self.bot.is_running:
            log.warn("нельзя менять, пока бот запущен. Отключитесь (п.2).", "menu")
            return True
        return False

    async def ensure_settings(self):
        changed = False
        while not self.settings.username:
            v = await self.prompt("Никнейм не задан. Введите: ")
            if v:
                self.settings.username = v
                changed = True
        while not self.settings.host:
            v = await self.prompt("IP не задан. Введите: ")
            if v:
                self.settings.host = v
                changed = True
        while not self.settings.port:
            v = await self.prompt("Порт не задан (1-65535): ")
            try:
                p = int(v)
                if 1 <= p <= 65535:
                    self.settings.port = p
                    changed = True
                else:
                    log.warn("порт вне диапазона", "menu")
            except ValueError:
                log.warn("некорректный порт", "menu")
        while not self.settings.version or not validate_version(self.settings.version):
            v = await self.prompt(f"Версия (например, {MINECRAFT_VERSIONS[-1]}): ")
            if validate_version(v):
                self.settings.version = v
                changed = True
            else:
                log.warn("неизвестная версия", "menu")
        if changed:
            self.settings.save()
            log.info("настройки сохранены в config.json", "config")

    async def run(self):
        log.event("start",
                  f"Minecraft Bot (Python {sys.version_info.major}.{sys.version_info.minor})")
        try:
            while not self._stopping:
                conn = ("[ПОДКЛЮЧЁН]" if self.bot.is_connected
                        else "[ЗАПУЩЕН]" if self.bot.is_running
                        else "[НЕ ЗАПУЩЕН]")
                print(MENU.format(
                    conn=conn,
                    username=self.settings.username or "не задан",
                    host=self.settings.host or "не задан",
                    port=self.settings.port or "не задан",
                    version=self.settings.version or "не задана",
                ))
                choice = await self.prompt("> ")

                if not choice:
                    continue

                if   choice == "0":  self._stopping = True
                elif choice == "1":  await self.do_connect()
                elif choice == "2":
                    if self.bot.is_running:
                        await self.bot.stop(user_initiated=True)
                        log.event("disconnect", "вручную")
                    else:
                        log.warn("бот и так не запущен", "menu")
                elif choice == "3":
                    if self.locked(): continue
                    v = await self.prompt("Новый никнейм: ")
                    if v:
                        self.settings.username = v
                        self.settings.save()
                        log.info(f"никнейм: {v}", "config")
                elif choice == "4":
                    if self.locked(): continue
                    v = await self.prompt("Новый IP: ")
                    if v:
                        self.settings.host = v
                        self.settings.save()
                        log.info(f"IP: {v}", "config")
                elif choice == "5":
                    if self.locked(): continue
                    v = await self.prompt("Новый порт: ")
                    try:
                        p = int(v)
                        if 1 <= p <= 65535:
                            self.settings.port = p
                            self.settings.save()
                            log.info(f"порт: {p}", "config")
                        else:
                            log.warn("порт вне диапазона", "menu")
                    except ValueError:
                        log.warn("некорректный порт", "menu")
                elif choice == "6":
                    if self.locked(): continue
                    v = await self.prompt("Версия Minecraft: ")
                    if validate_version(v):
                        self.settings.version = v
                        self.settings.save()
                        log.info(f"версия: {v}", "config")
                    else:
                        log.warn("неизвестная версия", "menu")
                elif choice == "7":  self.print_status()
                elif choice == "8":
                    if self.locked(): continue
                    name = await self.prompt("Имя модуля: ")
                    await self.mm.load(name)
                elif choice == "9":
                    if self.locked(): continue
                    name = await self.prompt("Имя модуля: ")
                    await self.mm.unload(name)
                elif choice == "10": self.mm.list_modules()
                elif choice == "11": await self.do_monitor()
                elif choice == "12": await self.do_force_cleanup()
                elif choice == "13":
                    if self.locked(): continue
                    confirm = await self.prompt("Сбросить ВСЕ настройки? (y/N): ")
                    if confirm.lower() == "y":
                        self.settings.reset()
                        log.info("настройки сброшены, файл удалён", "config")
                    else:
                        log.info("отменено", "menu")
                elif choice == "14":
                    self._level_idx = (self._level_idx + 1) % len(_LEVELS)
                    new_level = _LEVELS[self._level_idx]
                    log.setup(level=new_level,
                              use_color=log.use_color,
                              log_file=str(log.log_file) if log.log_file else None)
                    log.event("log_level", new_level)
                elif choice == "15":
                    if self.locked(): continue
                    cur = ", ".join(self.settings.owners) or "все"
                    v = await self.prompt(
                        f"Владельцы команд [{cur}] "
                        f"(через запятую, '-' = очистить): "
                    )
                    if v == "-":
                        self.settings.owners = []
                        self.settings.save()
                        log.info("владельцы очищены — команды открыты всем", "config")
                    elif v:
                        owners = Settings.parse_owners(v)
                        self.settings.owners = owners
                        self.settings.save()
                        log.info(f"владельцы: {', '.join(owners) or '—'}", "config")
                else:
                    log.warn("неизвестный пункт меню", "menu")
        except _StdinClosed:
            print()
            log.info("ввод завершён (EOF) — выход", "menu")
        finally:
            await self.shutdown()

    async def do_connect(self):
        if self.bot.is_running:
            log.warn("бот уже запущен", "menu")
            return
        await self.ensure_settings()
        try:
            await self.bot.start()
        except Exception as e:
            log.error(f"старт: {e}", "connect")

    def print_status(self):
        print("\n--- СТАТУС ---")
        for k, v in self.bot.get_status().items():
            print(f"  {k}: {v}")
        print("--------------")

    async def do_monitor(self):
        data = await snapshot(self.bot, self.mm)
        print("\n--- РЕСУРСЫ ---")
        for k, v in data.items():
            if isinstance(v, float):
                print(f"  {k}: {v:.1f}")
            else:
                print(f"  {k}: {v}")
        print(f"  Uptime: {log.uptime()}")
        print("---------------")

    async def do_force_cleanup(self):
        if self.bot.is_running:
            log.warn("сначала отключите бота (п.2)", "menu")
            return
        log.info("принудительная очистка...", "cleanup")
        try:
            await force_cleanup(self.bot, self.mm)
            log.info("готово", "cleanup")
        except Exception as e:
            log.error(f"очистка: {e}", "cleanup")

    async def shutdown(self):
        if self._shutting_down:
            return
        self._shutting_down = True
        log.info("завершение работы...", "shutdown")
        try:
            await self.bot.stop(user_initiated=True)
        except Exception as e:
            log.error(f"stop: {e}", "shutdown")
        try:
            await self.mm.unload_all(force=True)
        except Exception as e:
            log.error(f"unload: {e}", "shutdown")
        gc.collect()
        log.info("очистка завершена", "shutdown")
        log.close()

    async def emergency_shutdown(self):
        try:
            await asyncio.wait_for(self.bot.stop(user_initiated=True), 5.0)
        except Exception:
            pass
        try:
            await self.mm.unload_all(force=True)
        except Exception:
            pass
        gc.collect()
        log.close()


def _install_signal_handlers():
    def _raise_kbi(signum, frame):
        raise KeyboardInterrupt
    for name in ("SIGTERM", "SIGHUP"):
        sig = getattr(signal, name, None)
        if sig is None:
            continue
        try:
            signal.signal(sig, _raise_kbi)
        except (ValueError, OSError):
            pass


def main():
    # Windows: при редиректе stdout/stderr кодировка может быть cp1251/cp866,
    # и рамка меню (╔═╗) роняет print с UnicodeEncodeError. Заменяем символы,
    # а не падаем; на обычной консоли Windows 11 (UTF-8) вывод не меняется.
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(errors="replace")
        except Exception:
            pass

    # .env: секреты (MC_PASSWORD) и переопределения логгера (BOT_LOG_*).
    # Загружаем до чтения os.environ ниже; уже заданные переменные в приоритете.
    load_env()

    # === настройка логгера: env → modules_config.json → default ===
    import json as _json
    _cfg_path = os.path.join(os.path.dirname(__file__), "modules_config.json")
    _console_cfg = {}
    try:
        with open(_cfg_path, "r", encoding="utf-8-sig") as _f:
            _console_cfg = _json.load(_f).get("console", {}) or {}
    except Exception:
        pass

    level = (os.environ.get("BOT_LOG_LEVEL")
             or _console_cfg.get("level", "info")).lower()

    color_env = os.environ.get("BOT_LOG_COLOR", "").lower()
    if color_env in ("1", "true", "yes"):
        color_val = True
    elif color_env in ("0", "false", "no"):
        color_val = False
    else:
        color_val = _console_cfg.get("color", None)
        if color_val is not None:
            color_val = bool(color_val)

    log_file = (os.environ.get("BOT_LOG_FILE")
                or _console_cfg.get("file", "")
                or "")

    log.setup(
        level=level,
        use_color=color_val,
        log_file=log_file or None,
    )

    _install_signal_handlers()
    app = Application()
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        print()
        log.warn("прервано (Ctrl+C)", "shutdown")
        try:
            asyncio.run(app.emergency_shutdown())
        except Exception as e:
            log.error(f"emergency: {e}", "shutdown")
        sys.exit(130)
    except SystemExit:
        raise
    except Exception as e:
        log.error(f"необработанная ошибка: {e}", "fatal")
        import traceback
        traceback.print_exc()
        try:
            asyncio.run(app.emergency_shutdown())
        except Exception:
            pass
        sys.exit(1)


if __name__ == "__main__":
    main()