"""
Единый консольный логгер для бота.
"""
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Optional


if os.name == "nt":
    try:
        os.system("")
    except Exception:
        pass


_ANSI = {
    "reset":   "\033[0m", "gray":  "\033[90m", "white": "\033[97m",
    "blue":    "\033[94m", "cyan":  "\033[96m", "green": "\033[92m",
    "yellow":  "\033[93m", "red":   "\033[91m", "magenta": "\033[95m",
    "bold":    "\033[1m",  "dim":   "\033[2m",
}

_LEVEL_NUM = {
    "debug": 10, "info": 20, "stats": 25, "chat": 30,
    "action": 35, "event": 40, "warn": 50, "error": 60, "off": 999,
}

_LEVEL_COLOR = {
    "debug": "gray", "info": "white", "stats": "cyan", "chat": "blue",
    "action": "magenta", "event": "green", "warn": "yellow", "error": "red",
}


class _Logger:
    def __init__(self):
        self.level = "info"
        self.use_color = True
        self.log_file: Optional[Path] = None
        self._file_handle = None
        self._last_stats: str | None = None
        self._start_time = time.monotonic()

    def setup(self, level: str = "info",
              use_color: Optional[bool] = None,
              log_file: Optional[str] = None):
        self.close()
        self.level = (level or "info").lower()
        # После повторной настройки (пункт 14) первая строка статистики
        # должна снова печататься, даже если совпала с прошлой.
        self._last_stats = None
        if use_color is None:
            use_color = sys.stdout.isatty()
        self.use_color = use_color
        if log_file:
            path = Path(log_file)
            if not path.is_absolute():
                path = Path(__file__).parent / path
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                self._file_handle = path.open("a", encoding="utf-8")
                self.log_file = path
            except OSError as e:
                print(f"[logger] не открыть {path}: {e}")
                self._file_handle = None
                self.log_file = None

    def close(self):
        if self._file_handle:
            try: self._file_handle.close()
            except Exception: pass
            self._file_handle = None

    def _enabled(self, level: str) -> bool:
        return _LEVEL_NUM.get(level, 20) >= _LEVEL_NUM.get(self.level, 20)

    def _emit(self, level: str, category: str, message: str):
        if not self._enabled(level):
            return
        now = datetime.now().strftime("%H:%M:%S")
        color = _LEVEL_COLOR.get(level, "white")
        if self.use_color and color in _ANSI:
            line = (f"{_ANSI['dim']}[{now}]{_ANSI['reset']} "
                    f"{_ANSI[color]}[{category}]{_ANSI['reset']} {message}")
        else:
            line = f"[{now}] [{category}] {message}"
        try:
            print(line, flush=True)
        except UnicodeEncodeError:
            try:
                print(line.encode("ascii", "replace").decode("ascii"), flush=True)
            except Exception:
                pass
        if self._file_handle:
            try:
                self._file_handle.write(f"[{now}] [{level.upper()}] "
                                        f"[{category}] {message}\n")
                self._file_handle.flush()
            except Exception:
                pass

    def debug(self, msg, category="debug"): self._emit("debug", category, msg)
    def info(self, msg, category="info"): self._emit("info", category, msg)
    def warn(self, msg, category="warn"): self._emit("warn", category, msg)
    def error(self, msg, category="error"): self._emit("error", category, msg)

    def event(self, name, msg=""):
        self._emit("event", "event", f"{name}" + (f": {msg}" if msg else ""))

    def chat(self, username, message):
        self._emit("chat", "chat", f"<{username}> {message}")

    def action(self, module, msg):
        self._emit("action", module, msg)

    def stats(self, msg):
        if msg == self._last_stats:
            return
        self._last_stats = msg
        self._emit("stats", "stats", msg)

    def uptime(self):
        sec = int(time.monotonic() - self._start_time)
        h, rem = divmod(sec, 3600)
        m, s = divmod(rem, 60)
        if h: return f"{h}h{m:02d}m{s:02d}s"
        if m: return f"{m}m{s:02d}s"
        return f"{s}s"


log = _Logger()


def module_log(module_name, message, level="action"):
    if level == "warn": log.warn(message, category=module_name)
    elif level == "error": log.error(message, category=module_name)
    elif level == "debug": log.debug(message, category=module_name)
    else: log.action(module_name, message)
