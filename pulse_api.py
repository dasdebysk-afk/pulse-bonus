# -*- coding: utf-8 -*-
"""Клиент API pulsevisuals.pro для ежедневного бонуса."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlsplit

import requests

BASE = "https://pulsevisuals.pro/api"
ALLOWED_HOST = "pulsevisuals.pro"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/159.0.0.0 Safari/537.36"
)

MAX_RESPONSE_BYTES = 2 * 1024 * 1024   # ответы API маленькие; всё больше — подозрительно
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-\.=+/~]{1,8192}$")
_PATH_RE = re.compile(r"^/[A-Za-z0-9_\-./]+$")


def is_safe_token(value: Any) -> bool:
    """True, если значение безопасно класть в заголовок/тело запроса как токен.

    Отсекает переводы строк (инъекция заголовков), пробелы, кавычки, не-ASCII и гигантские строки.
    """
    return isinstance(value, str) and bool(_TOKEN_RE.match(value))


def sanitize_token(value: Any) -> str:
    """Возвращает токен как есть, если он безопасен, иначе пустую строку."""
    return value if is_safe_token(value) else ""


def validate_path(path: Any) -> str:
    """Проверяет путь API: только относительный '/...' без схемы, хоста, '..' и пробелов."""
    if not isinstance(path, str) or not path:
        raise ValueError("некорректный путь API")
    if path.startswith("//") or "://" in path or "\\" in path or ".." in path or not _PATH_RE.match(path):
        raise ValueError("некорректный путь API")
    return path


def _check_endpoint(url: str) -> str:
    """Страховка: запросы уходят только на https://pulsevisuals.pro."""
    parts = urlsplit(url)
    if parts.scheme != "https" or (parts.hostname or "").lower() != ALLOWED_HOST:
        raise ValueError("запрос заблокирован: недопустимый адрес")
    return url


def _too_large(resp: Any) -> bool:
    """True, если сервер заявляет ответ больше допустимого."""
    try:
        headers = getattr(resp, "headers", None) or {}
        value = headers.get("content-length") or headers.get("Content-Length")
        return value is not None and int(str(value).strip()) > MAX_RESPONSE_BYTES
    except (TypeError, ValueError):
        return False

# результат попытки обновить токены (try_refresh)
REFRESH_OK = "ok"              # токен получен
REFRESH_REJECTED = "rejected"  # сайт ответил и не выдал токен — сессия мертва
REFRESH_NETWORK = "network"    # нет связи / сайт недоступен — сессию не считаем мёртвой
REFRESH_NONE = "none"          # refresh-токена нет


class ApiError(RuntimeError):
    def __init__(self, message: str, status: int = 0, data: Any = None) -> None:
        super().__init__(message)
        self.status = status
        self.data = data

    @property
    def is_network(self) -> bool:
        """True, если запрос не дошёл до сайта (нет связи, таймаут, сбой соединения)."""
        return self.status == 0


class PulseApi:
    def __init__(self, access: str = "", refresh: str = "", timeout: Any = (5.0, 15.0)) -> None:
        self.access = sanitize_token(access)
        self.refresh = sanitize_token(refresh)
        self.timeout = timeout
        self.session = self._new_session()

    # ---------- низкий уровень ----------
    @staticmethod
    def _new_session() -> requests.Session:
        session = requests.Session()
        # не доверяем переменным окружения (HTTP_PROXY/HTTPS_PROXY, .netrc): только прямой HTTPS
        session.trust_env = False
        session.verify = True
        session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Origin": "https://pulsevisuals.pro",
            "Referer": "https://pulsevisuals.pro/cases",
        })
        return session

    def reset_session(self) -> None:
        """Сбрасывает HTTP-соединения: после сна ПК или смены сети старые могут быть мёртвыми."""
        try:
            self.session.close()
        except Exception:
            pass
        self.session = self._new_session()

    def _request(self, method: str, path: str, *, json_body: Any = None,
                 params_override: dict | None = None,
                 auth: bool = True, _retry: bool = True, _auth: bool = True) -> Any:
        validate_path(path)
        url = _check_endpoint(BASE + path)
        headers = {}
        if auth and is_safe_token(self.access):
            headers["Authorization"] = f"Bearer {self.access}"
        try:
            resp = self.session.request(
                method, url, json=json_body, params=params_override,
                headers=headers, timeout=self.timeout, allow_redirects=False,
            )
        except requests.RequestException as exc:
            # GET после сна/смены сети один раз повторяем со свежим соединением;
            # claim (POST) не повторяем, чтобы не отправить его дважды.
            # Повтор соединения не запрещает обновить токен, если повтор ответил 401.
            if method == "GET" and _retry and isinstance(exc, (requests.ConnectionError, requests.Timeout)):
                self.reset_session()
                return self._request(method, path, json_body=json_body, params_override=params_override,
                                     auth=auth, _retry=False, _auth=_auth)
            raise ApiError(f"нет связи с сайтом: {exc}", 0) from exc
        if 300 <= resp.status_code < 400:
            # API не должно редиректить; переход на другой адрес — попытка увести сессию
            raise ApiError(f"неожиданный редирект (HTTP {resp.status_code})", resp.status_code, None)
        if _too_large(resp):
            raise ApiError("слишком большой ответ API", resp.status_code, None)
        data: Any
        try:
            data = resp.json()
        except ValueError:
            data = None
        if resp.status_code == 401 and auth and _auth and self.refresh:
            if self.try_refresh() == REFRESH_OK:
                return self._request(method, path, json_body=json_body, params_override=params_override,
                                     auth=auth, _retry=False, _auth=False)
        if resp.status_code >= 400:
            message = ""
            if isinstance(data, dict):
                message = data.get("message") or data.get("error") or ""
                errors = data.get("errors")
                if not message and isinstance(errors, list) and errors:
                    message = "; ".join(str(e.get("message") if isinstance(e, dict) else e) for e in errors)
            raise ApiError(message or f"HTTP {resp.status_code}", resp.status_code, data)
        return data

    def try_refresh(self) -> str:
        """Обновляет access по refresh. Возвращает REFRESH_OK / REFRESH_REJECTED / REFRESH_NETWORK / REFRESH_NONE."""
        if not is_safe_token(self.refresh):
            return REFRESH_NONE
        try:
            resp = self.session.post(
                _check_endpoint(BASE + "/auth/refresh"), json={"refreshToken": self.refresh},
                timeout=self.timeout, allow_redirects=False,
            )
        except requests.RequestException:
            return REFRESH_NETWORK
        if 300 <= resp.status_code < 400:
            return REFRESH_NETWORK
        if _too_large(resp):
            return REFRESH_NETWORK
        if resp.status_code in (408, 425, 429) or resp.status_code >= 500:
            # таймаут/rate limit/сбой сайта — это не «сессия мертва»
            return REFRESH_NETWORK
        if resp.status_code >= 400:
            return REFRESH_REJECTED
        try:
            payload = resp.json() or {}
        except ValueError:
            # 200 с HTML (заглушка провайдера, captive portal) — не отказ сессии
            headers = getattr(resp, "headers", None) or {}
            ctype = str(headers.get("content-type") or headers.get("Content-Type") or "").lower()
            if not ctype or "json" not in ctype:
                return REFRESH_NETWORK
            return REFRESH_REJECTED
        if not isinstance(payload, dict):
            return REFRESH_REJECTED
        nested = payload.get("data")
        src = nested if isinstance(nested, dict) and nested.get("token") else payload
        token = src.get("token")
        if not is_safe_token(token):
            return REFRESH_REJECTED
        self.access = token
        if is_safe_token(src.get("refreshToken")):
            self.refresh = src["refreshToken"]
        return REFRESH_OK

    # ---------- бонус ----------
    def status(self) -> dict:
        data = self._request("GET", "/daily-bonus/status")
        return data if isinstance(data, dict) else {}

    def claim(self, card_index: int) -> dict:
        data = self._request("POST", "/daily-bonus/claim", json_body={"cardIndex": int(card_index)})
        return data if isinstance(data, dict) else {}

    def balance(self) -> dict:
        data = self._request("GET", "/balance")
        return data if isinstance(data, dict) else {}

    def history(self, page: int = 1, limit: int = 5) -> dict:
        data = self._request("GET", "/daily-bonus/history", params_override={"page": page, "limit": limit})
        return data if isinstance(data, dict) else {}


# ------------------------------------------------------------------ выбор карточки
_PAID_BOOL_KEYS = (
    "paid", "is_paid", "isPaid", "paid_only", "paidOnly", "requires_payment", "requiresPayment",
    "purchase", "buy", "is_purchase", "isPurchase",
)
_PAID_NUM_KEYS = (
    "price", "cost", "paid_price", "paidPrice", "open_price", "openPrice",
    "paid_cost", "paidCost", "purchase_price", "purchasePrice",
)
_PAID_TEXT_KEYS = ("label", "title", "name", "text", "type", "kind", "button", "action", "note", "description")
_PAID_WORDS = ("платн", "купить", "paid", "purchase")
# цена в тексте: «29 ₽», «29 руб.», «от 29 рублей» (но не «Баланс в рублях» без числа)
_PAID_PRICE_RE = re.compile(r"\d[\d\s.,]*\s*(?:₽|руб)", re.IGNORECASE)


def card_is_paid(card: Any) -> bool:
    """True, если в карточке есть признаки платного открытия (например, «Открыть · 29 ₽»)."""
    if not isinstance(card, dict):
        return False
    for key in _PAID_BOOL_KEYS:
        value = card.get(key)
        if value is True or (not isinstance(value, str) and value == 1) or (
            isinstance(value, str) and value.strip().lower() in ("true", "1", "yes")
        ):
            return True
    for key in _PAID_NUM_KEYS:
        value = card.get(key)
        if isinstance(value, bool):
            if value:
                return True
            continue
        if isinstance(value, (int, float)):
            if value > 0:
                return True
        elif isinstance(value, str) and value.strip():
            digits = re.sub(r"[^\d.]", "", value.replace(",", "."))
            try:
                if float(digits) > 0:
                    return True
            except ValueError:
                pass
    for key in _PAID_TEXT_KEYS:
        value = str(card.get(key) or "").lower()
        if not value:
            continue
        if any(word in value for word in _PAID_WORDS) or _PAID_PRICE_RE.search(value):
            return True
    return False


def pick_card_index(status: dict) -> int:
    """Индекс первой бесплатной закрытой карточки набора; платные карточки пропускаются.

    Если подходящей карточки нет, возвращает 0 (перед вызовом движок дополнительно проверяет
    card_is_paid и просто не открывает платную карточку).
    """
    cards = status.get("cards") or []
    for i, card in enumerate(cards):
        if isinstance(card, dict):
            if card.get("opened") or card_is_paid(card):
                continue
            return i
        if card is False or card is None:
            return i
    return 0
