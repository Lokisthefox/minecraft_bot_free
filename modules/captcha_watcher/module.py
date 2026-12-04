from __future__ import annotations

import asyncio
import re
import time
from typing import Any

from ..base import Module

DEFAULT_URL_REGEX = (
    r"""(?:https?://)?(?:www\.)?captcha\.reallyworld\.(?:ru|me)[^\s<>"']*"""
)
DEFAULT_SUCCESS_PATTERNS = [
    r"капч\w*\s+(?:успешно\s+)?пройден",
    r"проверк\w*\s+(?:успешно\s+)?пройден",
    r"вы\s+(?:успешно\s+)?прошли\s+проверку",
    r"успешно\s+прошли\s+капчу",
    r"пройден\w*\s+(?:успешно\s+)?(?:капч|проверк)\w*",
    r"проверк\w*\s+(?:успешно\s+)?завершен\w*",
    r"captcha\s+(?:passed|solved|completed)",
    r"verification\s+(?:successful|complete|passed)",
]
TRAILING = ".,;:!?)]}»…"
MAX_URL_LEN = 1024
_SCHEME_RE = re.compile(r"^https?://", re.IGNORECASE)


class CaptchaWatcherModule(Module):
    name = "captcha_watcher"
    description = (
        "Показывает ссылку captcha.reallyworld.ru в консоли "
        "и выгружается после прохождения"
    )
    version = "1.0"

    config_defaults = {
        "url_regex": DEFAULT_URL_REGEX,
        "success_patterns": list(DEFAULT_SUCCESS_PATTERNS),
        "scan_chat": True,
        "scan_server_messages": True,
        "unload_on_success": True,
        "unload_on_spawn": True,
        "unload_delay": 3.0,
        "unload_after": 900.0,
        "reprint_after": 0.0,
        "print_links": True,
    }

    def __init__(self, bot: Any) -> None:
        super().__init__(bot)

        self._url_re = self._compile_url_regex(
            self.config.get("url_regex", DEFAULT_URL_REGEX)
        )
        self._success_res = self._compile_success_patterns(
            self.config.get("success_patterns", DEFAULT_SUCCESS_PATTERNS)
        )
        self._scan_chat = bool(self.config.get("scan_chat", True))
        self._scan_server_messages = bool(
            self.config.get("scan_server_messages", True)
        )
        self._unload_on_success = bool(
            self.config.get("unload_on_success", True)
        )
        self._unload_on_spawn = bool(
            self.config.get("unload_on_spawn", True)
        )
        self._unload_delay = self._as_float(
            self.config.get("unload_delay", 3.0), 3.0
        )
        self._unload_after = self._as_float(
            self.config.get("unload_after", 900.0), 900.0
        )
        self._reprint_after = self._as_float(
            self.config.get("reprint_after", 0.0), 0.0
        )
        self._print_links = bool(self.config.get("print_links", True))

        self._seen: dict[str, float] = {}
        self._last_signature: tuple[str, tuple[str, ...]] | None = None
        self._link_printed = False
        self._solved = False
        self._timeout_task: asyncio.Task | None = None
        self._unload_task: asyncio.Task | None = None
        self._status_text = "ожидание"

    @staticmethod
    def _as_float(value: Any, default: float) -> float:
        try:
            return max(0.0, float(value))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _compile_url_regex(value: Any) -> re.Pattern[str]:
        candidates = [value, DEFAULT_URL_REGEX]
        for candidate in candidates:
            if not isinstance(candidate, str) or not candidate.strip():
                continue
            try:
                return re.compile(candidate, re.IGNORECASE)
            except re.error as exc:
                print(
                    f"[captcha_watcher] url_regex: {exc} — использую дефолт",
                    flush=True,
                )
        return re.compile(DEFAULT_URL_REGEX, re.IGNORECASE)

    @staticmethod
    def _compile_success_patterns(value: Any) -> list[re.Pattern[str]]:
        if isinstance(value, str):
            raw = [value]
        elif isinstance(value, (list, tuple)):
            raw = list(value)
        else:
            raw = []

        patterns: list[re.Pattern[str]] = []
        for item in raw:
            if not isinstance(item, str) or not item.strip():
                continue
            try:
                patterns.append(re.compile(item, re.IGNORECASE))
            except re.error as exc:
                print(
                    f"[captcha_watcher] success_patterns: {exc} — пропуск",
                    flush=True,
                )

        if not patterns:
            for item in DEFAULT_SUCCESS_PATTERNS:
                patterns.append(re.compile(item, re.IGNORECASE))
        return patterns

    # ==================== lifecycle ====================
    async def on_load(self) -> None:
        print(
            "[captcha_watcher] активен: жду ссылку captcha.reallyworld.ru",
            flush=True,
        )

    async def on_spawn(self) -> None:
        if self._solved:
            # Успех уже распознан, выгрузка запланирована — не сбрасываем.
            return
        if self._link_printed:
            # На серверах с капчей spawn приходит только после проверки.
            # Это надёжнее текста об успехе и не зависит от формулировки.
            if self._unload_on_spawn:
                print(
                    "[captcha_watcher] получен spawn — капча пройдена",
                    flush=True,
                )
                self._on_success()
            return
        self._reset_session()
        print(
            "[captcha_watcher] spawn — ожидаю капчу после входа",
            flush=True,
        )

    async def on_disconnected(self, reason: str | None = None) -> None:
        self._reset_session()

    async def on_message(
        self, text: str, position: str, links: list[str]
    ) -> None:
        if not self._scan_server_messages:
            return
        self._handle_text(text or "", links or [])

    async def on_chat(self, username: str, message: str) -> None:
        if not self._scan_chat:
            return
        bot_name = getattr(self.bot.settings, "username", None)
        if username and username == bot_name:
            return
        self._handle_text(message or "", [])

    # ==================== обработка ====================
    def _handle_text(self, text: str, links: list[str]) -> None:
        if self._solved:
            return

        # Сервер повторяет одно и то же сообщение с капчей несколько раз.
        # После выдачи ссылки повторную обработку можно пропустить.
        signature = (text, tuple(links))
        if (
            self._last_signature is not None
            and self._reprint_after <= 0
            and self._link_printed
            and signature == self._last_signature
        ):
            return
        self._last_signature = signature

        for url in self._extract_urls(text, links):
            self._show_link(url)

        if self._link_printed and not self._solved:
            for pattern in self._success_res:
                if pattern.search(text):
                    self._on_success()
                    break

    def _extract_urls(self, text: str, links: list[str]) -> list[str]:
        found: list[str] = []

        for raw in links:
            if not isinstance(raw, str):
                continue
            value = raw.strip()
            if not value or not self._url_re.search(value):
                continue
            url = self._normalize_url(value)
            if url and url not in found:
                found.append(url)

        try:
            matches = self._url_re.findall(text or "")
        except (TypeError, re.error):
            matches = []

        for raw in matches:
            # findall() возвращает кортежи, если в пользовательской
            # регулярке есть группы: берём первую непустую строку.
            if isinstance(raw, tuple):
                raw = next(
                    (part for part in raw if isinstance(part, str) and part),
                    "",
                )
            if not isinstance(raw, str):
                continue
            url = self._normalize_url(raw)
            if url and url not in found:
                found.append(url)

        return found

    @staticmethod
    def _normalize_url(url: str) -> str:
        value = (url or "").strip().strip("\"'")
        value = value.rstrip(TRAILING)
        if not value:
            return ""
        if not _SCHEME_RE.match(value):
            value = "https://" + value
        return value[:MAX_URL_LEN]

    def _show_link(self, url: str) -> None:
        last = self._seen.get(url)
        if last is not None:
            if self._reprint_after <= 0:
                return
            if (time.monotonic() - last) < self._reprint_after:
                return

        # Время нужно только для повторной печати.
        self._seen[url] = time.monotonic() if self._reprint_after > 0 else 0.0
        self._link_printed = True
        self._status_text = "ссылка выдана"

        if self._print_links:
            print("\n" + "=" * 60, flush=True)
            print("[captcha_watcher] ССЫЛКА НА КАПЧУ", flush=True)
            print(url, flush=True)
            print(
                "Откройте ссылку в браузере и пройдите капчу.",
                flush=True,
            )
            print(
                "После подтверждения модуль выгрузится автоматически.",
                flush=True,
            )
            print("=" * 60 + "\n", flush=True)

        if self._unload_after > 0 and self._timeout_task is None:
            self._timeout_task = asyncio.create_task(self._timeout_loop())

    def _on_success(self) -> None:
        if self._solved:
            return
        self._solved = True
        self._status_text = "пройдена"
        self._cancel_task(self._timeout_task)
        self._timeout_task = None

        if not self._unload_on_success:
            print(
                "[captcha_watcher] капча пройдена (автовыгрузка отключена)",
                flush=True,
            )
            return

        print("[captcha_watcher] капча пройдена, выгружаю модуль", flush=True)
        if self._unload_delay <= 0:
            self._request_unload()
        else:
            self._unload_task = asyncio.create_task(self._delayed_unload())

    def _request_unload(self) -> None:
        if not self.bot.request_module_unload(self.name):
            print(
                "[captcha_watcher] не удалось запросить выгрузку — "
                "модуль останется загруженным",
                flush=True,
            )

    async def _delayed_unload(self) -> None:
        try:
            await asyncio.sleep(self._unload_delay)
            self._request_unload()
        except asyncio.CancelledError:
            raise
        finally:
            if asyncio.current_task() is self._unload_task:
                self._unload_task = None

    async def _timeout_loop(self) -> None:
        try:
            await asyncio.sleep(self._unload_after)
            if self._solved or not self._link_printed:
                return
            self._status_text = "таймаут"
            print(
                "[captcha_watcher] капча не подтверждена за "
                f"{self._unload_after:.0f} сек — выгружаю модуль",
                flush=True,
            )
            self._request_unload()
        except asyncio.CancelledError:
            raise
        finally:
            if asyncio.current_task() is self._timeout_task:
                self._timeout_task = None

    # ==================== состояние ====================
    def _reset_session(self) -> None:
        self._cancel_task(self._timeout_task)
        self._cancel_task(self._unload_task)
        self._timeout_task = None
        self._unload_task = None
        self._seen.clear()
        self._last_signature = None
        self._link_printed = False
        self._solved = False
        self._status_text = "ожидание"

    @staticmethod
    def _cancel_task(task: asyncio.Task | None) -> None:
        if task is not None and not task.done():
            task.cancel()

    def status(self) -> dict[str, Any]:
        return {"Капча": self._status_text}

    def cleanup(self) -> None:
        self._reset_session()
