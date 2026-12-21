# -*- coding: utf-8 -*-
"""Фоновый движок Pulse Bonus: сессия, статус бонуса, автоматическое получение.

Не зависит от Qt. Потокобезопасность обеспечивается снаружи (UI вызывает poll в одном потоке).
"""
from __future__ import annotations

import base64
import ctypes
import glob
import json
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Callable

from pulse_api import (
    ApiError, PulseApi, card_is_paid, is_safe_token, pick_card_index, sanitize_token,
    REFRESH_NETWORK, REFRESH_OK, REFRESH_REJECTED,
)

DAY = 24 * 60 * 60
HISTORY_LIMIT = 12              # сколько последних наград храним для истории/статистики
CLAIM_BACKOFF = (5, 15, 60, 300)  # пауза после неудачной попытки получения, секунды
BROWSER_SCAN_COOLDOWN = 150.0   # как часто можно пересканировать браузеры в поисках сессии

RARITY_RU = {
    "common": "Обычный",
    "rare": "Редкий",
    "epic": "Эпический",
    "mythic": "Мифический",
    "legendary": "Легендарный",
}

DEFAULT_SETTINGS = {
    "auto_claim": True,
    "notify": True,
    "sound": True,
    "start_minimized": True,
    "auto_update": True,
    "theme": "violet",
}

_BOOL_SETTINGS = ("auto_claim", "notify", "sound", "start_minimized", "auto_update")
_THEME_RE = re.compile(r"^[a-z0-9_-]{1,24}$")
MAX_HISTORY_STORED = 50
MAX_STATE_FILE_BYTES = 256 * 1024


# ------------------------------------------------------------------ утилиты
def _now() -> float:
    return time.time()


def _b64json(part: str) -> dict:
    try:
        raw = part + "=" * (-len(part) % 4)
        return json.loads(base64.urlsafe_b64decode(raw.encode("ascii")))
    except Exception:
        return {}


def token_exp(token: str) -> float:
    """unix-время истечения JWT (0, если не распознано)."""
    try:
        payload = _b64json(token.split(".")[1])
        return float(payload.get("exp") or 0)
    except Exception:
        return 0.0


def fmt_money(value: float) -> str:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return "—"
    if abs(value - round(value)) < 0.005:
        return f"{int(round(value))} ₽"
    return f"{value:.2f}".replace(".", ",") + " ₽"


def reward_to_text(reward: dict | None) -> str:
    """Человеческое описание награды из объекта {rarity, type, details}."""
    if not isinstance(reward, dict):
        return ""
    kind = str(reward.get("type") or "")
    details = reward.get("details") if isinstance(reward.get("details"), dict) else {}
    if kind == "balance":
        amount = details.get("amount")
        return f"Баланс +{fmt_money(amount)}" if amount is not None else "Баланс"
    if kind in ("promo", "promocode", "promo_code", "discount"):
        code = details.get("code") or details.get("promo") or ""
        discount = details.get("discount") or details.get("percent")
        if code and discount:
            return f"Промокод {code} (−{discount}%)"
        if code:
            return f"Промокод {code}"
        if discount:
            return f"Промокод на скидку {discount}%"
        amount = details.get("amount")
        return f"Промокод на {fmt_money(amount)}" if amount is not None else "Промокод"
    if kind == "subscription":
        days = details.get("days")
        return f"Подписка на {days} дн." if days else "Подписка"
    if kind == "freeze":
        return "Заморозка подписки"
    if kind in ("key", "license", "game_key"):
        days = details.get("days")
        return f"Ключ на {days} дн." if days else "Ключ"
    if kind in ("cosmetic", "cosmetics", "item"):
        name = details.get("name") or details.get("title")
        return f"Косметика: {name}" if name else "Предмет косметики"
    if kind == "config":
        name = details.get("name") or details.get("title")
        return f"Конфиг: {name}" if name else "Конфиг"
    if kind:
        return kind.capitalize()
    # неизвестный формат — показываем значения details
    parts = [str(v) for v in details.values() if isinstance(v, (str, int, float))]
    return " ".join(parts) if parts else "Награда"


def history_item_to_text(item: dict) -> str:
    return reward_to_text({
        "type": item.get("reward_type"),
        "details": item.get("reward_details") or {},
        "rarity": item.get("reward_rarity"),
    }) or "Награда"


def iso_to_local(iso: str) -> float | None:
    try:
        text = iso.replace("Z", "+00:00")
        dt = datetime.fromisoformat(text)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except Exception:
        return None


def human_time(ts: float | None, now: float | None = None) -> str:
    if not ts:
        return "—"
    now = now or _now()
    dt = datetime.fromtimestamp(ts)
    today = datetime.fromtimestamp(now).date()
    day = dt.date()
    delta_days = (today - day).days
    hm = dt.strftime("%H:%M")
    if delta_days == 0:
        return f"Сегодня, {hm}"
    if delta_days == 1:
        return f"Вчера, {hm}"
    return dt.strftime("%d.%m.%Y")


def fmt_hms(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


# ------------------------------------------------------------------ DPAPI
class _DataBlob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _make_blob(data: bytes):
    buf = ctypes.create_string_buffer(data, len(data))
    return _DataBlob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), buf


class SecretsError(RuntimeError):
    """Не удалось зашифровать секреты. Наружу не глотаем: открытым текстом токены не пишем."""


SECRETS_MAGIC = b"PB2\x00"       # версия формата secrets.dat (дальше — DPAPI-блоб)
MAX_TOKEN_FILE_BYTES = 64 * 1024


def dpapi_protect(data: bytes, entropy: bytes) -> bytes:
    if os.name != "nt":
        return data
    blob_out = None
    kernel32 = None
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        blob_in, _b1 = _make_blob(data)
        blob_ent, _b2 = _make_blob(entropy)
        blob_out = _DataBlob()
        ok = crypt32.CryptProtectData(
            ctypes.byref(blob_in), None, ctypes.byref(blob_ent), None, None, 0x01, ctypes.byref(blob_out),
        )
        if not ok:
            raise SecretsError("CryptProtectData: ошибка шифрования")
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            if blob_out.pbData:
                kernel32.LocalFree(blob_out.pbData)
    except SecretsError:
        raise
    except Exception as exc:
        # никакого fallback на открытый текст: при сбое DPAPI сохранение секретов отменяется
        raise SecretsError(str(exc)) from exc


def dpapi_unprotect(data: bytes, entropy: bytes) -> bytes:
    if os.name != "nt":
        return data
    try:
        crypt32 = ctypes.windll.crypt32
        kernel32 = ctypes.windll.kernel32
        blob_in, _b1 = _make_blob(data)
        blob_ent, _b2 = _make_blob(entropy)
        blob_out = _DataBlob()
        ok = crypt32.CryptUnprotectData(
            ctypes.byref(blob_in), None, ctypes.byref(blob_ent), None, None, 0x01, ctypes.byref(blob_out),
        )
        if not ok:
            return b""
        try:
            return ctypes.string_at(blob_out.pbData, blob_out.cbData)
        finally:
            kernel32.LocalFree(blob_out.pbData)
    except Exception:
        return b""


# ------------------------------------------------------------------ безопасная запись файлов
def _restrict_acl(path: str) -> None:
    """Best-effort: доступ к файлу только текущему пользователю Windows (или 0600 вне Windows)."""
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        return
    try:
        import subprocess
        user = os.environ.get("USERNAME") or ""
        domain = os.environ.get("USERDOMAIN") or ""
        if not user:
            return
        who = f"{domain}\\{user}" if domain else user
        subprocess.run(
            ["icacls", path, "/inheritance:r", "/grant:r", f"{who}:F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), timeout=5, check=False,
        )
    except Exception:
        pass


def _atomic_write_bytes(path: str, data: bytes) -> None:
    """Атомарная запись: tmp (0600) → fsync → replace; при сбое tmp удаляется, старый файл цел."""
    tmp = path + ".tmp"
    new_file = not os.path.exists(path)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_BINARY", 0), 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if new_file:
        _restrict_acl(path)


# ------------------------------------------------------------------ чтение сессии из браузеров
_JWT_RE = rb"(eyJ[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]+\.[A-Za-z0-9_\-]{10,})"
MAX_BROWSER_PROFILES = 16
MAX_BROWSER_FILES = 64
MAX_SCAN_FILE_MB = 12.0


def _browser_roots() -> list[str]:
    roots: list[str] = []
    local = os.environ.get("LOCALAPPDATA") or ""
    roam = os.environ.get("APPDATA") or ""
    for base, rel in (
        (local, ("Google", "Chrome Beta", "User Data")),
        (local, ("Google", "Chrome", "User Data")),
        (local, ("Google", "Chrome SxS", "User Data")),
        (local, ("Chromium", "User Data")),
        (local, ("Microsoft", "Edge", "User Data")),
        (local, ("BraveSoftware", "Brave-Browser", "User Data")),
        (local, ("Yandex", "YandexBrowser", "User Data")),
        (roam, ("Opera Software", "Opera Stable",)),
    ):
        if base:
            path = os.path.join(base, *rel)
            if os.path.isdir(path):
                roots.append(path)
    return roots


def _is_reparse(path: str) -> bool:
    """True для символических ссылок и junction/reparse point (чтобы не читать файлы за пределами профиля)."""
    try:
        if os.path.islink(path):
            return True
        if os.name == "nt":
            attrs = os.stat(path, follow_symlinks=False).st_file_attributes  # type: ignore[attr-defined]
            return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except (OSError, AttributeError):
        return True
    return False


def _inside(path: str, root: str) -> bool:
    """Файл физически лежит внутри root (после раскрытия ссылок)."""
    try:
        real_path = os.path.normcase(os.path.realpath(path))
        real_root = os.path.normcase(os.path.realpath(root))
        return os.path.commonpath([real_path, real_root]) == real_root
    except (OSError, ValueError):
        return False


def scan_browser_tokens(max_file_mb: float = 12.0) -> list[dict]:
    """Ищет JWT-кандидатов (refresh/access) в Local Storage Chromium-браузеров.

    Читает только обычные файлы *.log/*.ldb внутри профилей браузеров: без ссылок/reparse-точек,
    с ограничением на размер файла, число профилей и файлов.
    """
    try:
        limit_mb = min(float(max_file_mb), MAX_SCAN_FILE_MB)
    except (TypeError, ValueError):
        limit_mb = MAX_SCAN_FILE_MB
    found: list[dict] = []
    seen_refresh: set[str] = set()
    profiles_checked = 0
    files_checked = 0
    for root in _browser_roots():
        if _is_reparse(root):
            continue
        profile_dirs: list[str] = []
        try:
            entries = sorted(os.listdir(root))[:64]
        except OSError:
            continue
        for name in entries:
            full = os.path.join(root, name)
            if _is_reparse(full) or not os.path.isdir(full):
                continue
            if os.path.isdir(os.path.join(full, "Local Storage", "leveldb")):
                profile_dirs.append(full)
        # Opera хранит профиль сразу в корне
        if os.path.isdir(os.path.join(root, "Local Storage", "leveldb")):
            profile_dirs.append(root)
        for prof in profile_dirs:
            if profiles_checked >= MAX_BROWSER_PROFILES:
                break
            profiles_checked += 1
            ls_dir = os.path.join(prof, "Local Storage", "leveldb")
            if _is_reparse(ls_dir):
                continue
            try:
                files = sorted(glob.glob(os.path.join(ls_dir, "*.log")) + glob.glob(os.path.join(ls_dir, "*.ldb")))
            except OSError:
                continue
            for path in files:
                if files_checked >= MAX_BROWSER_FILES:
                    break
                files_checked += 1
                try:
                    if _is_reparse(path) or not _inside(path, ls_dir):
                        continue
                    if os.path.getsize(path) > limit_mb * 1024 * 1024:
                        continue
                    with open(path, "rb") as fh:
                        data = fh.read(int(limit_mb * 1024 * 1024) + 1)
                except OSError:
                    continue
                if b"refreshToken" not in data and b"pulsevisuals" not in data:
                    continue
                # refresh-токен: ключ "refreshToken" и рядом JWT
                for m in re.finditer(rb"refreshToken[^\x00]{0,32}?" + _JWT_RE, data):
                    token = m.group(1).decode("ascii", "ignore")
                    if is_safe_token(token) and token not in seen_refresh:
                        seen_refresh.add(token)
                        found.append({"access": "", "refresh": token, "source": os.path.basename(path)})
                # access-токен: ключ "token" (не "refreshToken") и рядом JWT
                for m in re.finditer(rb"(?<!refresh)(?<!ws)token[^\x00]{0,24}?" + _JWT_RE, data):
                    token = m.group(1).decode("ascii", "ignore")
                    payload = _b64json(token.split(".")[1])
                    if "exp" not in payload:
                        continue
                    if is_safe_token(token) and token not in seen_refresh:
                        seen_refresh.add(token)
                        found.append({"access": token, "refresh": "", "source": os.path.basename(path)})
    return found


# ------------------------------------------------------------------ движок
class BonusEngine:
    def __init__(self, base_dir: str, log: Callable[[str], None] | None = None) -> None:
        self.base_dir = base_dir
        self.state_path = os.path.join(base_dir, "state.json")
        self.secrets_path = os.path.join(base_dir, "secrets.dat")
        self.api = PulseApi()
        self.entropy = b"pulse-bonus-freecode-v1"
        self.state: dict = self._default_state()
        # файлы сессии и состояния — только для текущего пользователя (best-effort, один раз при старте)
        for path in (self.secrets_path, self.state_path):
            try:
                if os.path.isfile(path):
                    _restrict_acl(path)
            except OSError:
                pass
        self._load_state()
        self._log_cb = log
        self.last_error = ""
        self.token_status = "unknown"           # ok | missing | error
        self.status_valid_until = 0.0
        self.last_status_at = 0.0
        self.status_data: dict = {}
        self._last_balance_at = 0.0
        self._last_history_at = 0.0
        self._last_refresh_attempt = 0.0
        self._claim_in_progress = False
        self._auth_ok = False
        self.force_claim = False
        self._saved_tokens: tuple[str, str] = ("", "")
        # предохранитель получения: пауза после неудачных попыток (5 → 15 → 60 → 300 с)
        self._claim_fail_count = 0
        self._next_claim_try_at = 0.0
        self._last_browser_scan = 0.0
        self._last_refresh_state = ""

    # ---------------- состояние/настройки ----------------
    @staticmethod
    def _default_state() -> dict:
        return {
            "settings": dict(DEFAULT_SETTINGS),
            "next_at": None,
            "last_claim_at": None,
            "last_reward": "",
            "balance": None,
            "history": [],
            "cards": [False, False, False],
            "claimed_today_at": None,
            "claimed_today_text": "",
            "autostart_touched": False,
        }

    @staticmethod
    def _sanitize_settings(raw: Any) -> dict:
        """Только известные настройки с правильными типами; чужие/битые значения — по умолчанию."""
        settings = dict(DEFAULT_SETTINGS)
        if not isinstance(raw, dict):
            return settings
        for key in _BOOL_SETTINGS:
            if isinstance(raw.get(key), bool):
                settings[key] = raw[key]
        theme = raw.get("theme")
        if isinstance(theme, str) and _THEME_RE.match(theme):
            settings["theme"] = theme
        return settings

    @staticmethod
    def _sanitize_state(raw: dict) -> dict:
        """Приводит state.json к известной схеме: отбрасывает лишнее и битые типы."""
        def _num(value: Any) -> float | int | None:
            return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

        def _text(value: Any, limit: int = 500) -> str:
            return value[:limit] if isinstance(value, str) else ""

        clean = BonusEngine._default_state()
        clean["settings"] = BonusEngine._sanitize_settings(raw.get("settings"))
        clean["next_at"] = _num(raw.get("next_at"))
        clean["last_claim_at"] = _num(raw.get("last_claim_at"))
        clean["claimed_today_at"] = _num(raw.get("claimed_today_at"))
        clean["last_reward"] = _text(raw.get("last_reward"))
        clean["claimed_today_text"] = _text(raw.get("claimed_today_text"))
        clean["balance"] = _num(raw.get("balance"))
        cards = raw.get("cards")
        if isinstance(cards, list) and len(cards) == 3 and all(isinstance(c, bool) for c in cards):
            clean["cards"] = list(cards)
        history: list[dict] = []
        raw_history = raw.get("history")
        if isinstance(raw_history, list):
            for item in raw_history[:MAX_HISTORY_STORED]:
                if not isinstance(item, dict):
                    continue
                history.append({
                    "ts": _num(item.get("ts")),
                    "text": _text(item.get("text")),
                    "rarity": _text(item.get("rarity"), 64),
                })
        clean["history"] = history
        if isinstance(raw.get("can_claim"), bool):
            clean["can_claim"] = raw["can_claim"]
        for key in ("paid_opens", "history_total"):
            value = raw.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                clean[key] = value
        notified = raw.get("ready_notified_for")
        if isinstance(notified, (int, float)) and not isinstance(notified, bool):
            clean["ready_notified_for"] = int(notified)
        if isinstance(raw.get("last_claim_error"), str):
            clean["last_claim_error"] = raw["last_claim_error"][:500]
        clean["autostart_touched"] = raw.get("autostart_touched") is True
        return clean

    def _load_state(self) -> None:
        try:
            if os.path.getsize(self.state_path) > MAX_STATE_FILE_BYTES:
                return
            with open(self.state_path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict):
                self.state = self._sanitize_state(raw)
        except Exception:
            pass

    def save(self) -> None:
        try:
            payload = json.dumps(self.state, ensure_ascii=False, indent=2).encode("utf-8")
            _atomic_write_bytes(self.state_path, payload)
        except Exception:
            pass

    @property
    def settings(self) -> dict:
        return self.state["settings"]

    def update_setting(self, key: str, value: Any) -> None:
        # только известные настройки и только с правильным типом
        if key in _BOOL_SETTINGS:
            if not isinstance(value, bool):
                return
        elif key == "theme":
            if not isinstance(value, str) or not _THEME_RE.match(value):
                return
        else:
            return
        self.state["settings"][key] = value
        self.save()

    # ---------------- токены ----------------
    def _load_tokens(self) -> None:
        try:
            if os.path.getsize(self.secrets_path) > MAX_TOKEN_FILE_BYTES:
                return
            with open(self.secrets_path, "rb") as fh:
                stored = fh.read()
            # новый формат — с магией; старые файлы (без магии) читаем как раньше
            blob = stored[len(SECRETS_MAGIC):] if stored.startswith(SECRETS_MAGIC) else stored
            raw = dpapi_unprotect(blob, self.entropy)
            if not raw:
                return
            data = json.loads(raw.decode("utf-8"))
            if not isinstance(data, dict):
                return
            self.api.access = sanitize_token(data.get("access"))
            self.api.refresh = sanitize_token(data.get("refresh"))
            self._saved_tokens = (self.api.access, self.api.refresh)
        except Exception:
            pass

    def _save_tokens(self) -> None:
        try:
            payload = json.dumps(
                {"access": sanitize_token(self.api.access), "refresh": sanitize_token(self.api.refresh)}
            ).encode("utf-8")
            # dpapi_protect при сбое бросает SecretsError: открытым текстом токены не пишем
            blob = SECRETS_MAGIC + dpapi_protect(payload, self.entropy)
            _atomic_write_bytes(self.secrets_path, blob)
            self._saved_tokens = (self.api.access, self.api.refresh)
        except Exception:
            # не удалось зашифровать/записать — оставляем прежний файл как есть
            pass

    def _persist_if_changed(self) -> None:
        if (self.api.access, self.api.refresh) != self._saved_tokens:
            self._save_tokens()

    def _refresh_tokens(self) -> str:
        """Обновляет токены. Возвращает REFRESH_OK / REFRESH_REJECTED / REFRESH_NETWORK / REFRESH_NONE."""
        if not self.api.refresh:
            return "none"
        self._last_refresh_attempt = _now()
        res = self.api.try_refresh()
        self._last_refresh_state = res
        if res == REFRESH_OK:
            self._save_tokens()
            self.token_status = "ok"
        return res

    def _ensure_session(self) -> bool:
        """Гарантирует рабочий access-токен. True — сессия есть.

        Если сайт недоступен по сети (token_status == "error"), это не «нужен вход»:
        сессию не считаем мёртвой и браузеры не сканируем.
        """
        if not self.api.refresh and not self.api.access:
            self._load_tokens()
        if not self.api.refresh and not self.api.access:
            self.token_status = "missing"
            return False
        # обновляем заранее, если access истекает в ближайшие 2 часа
        exp = token_exp(self.api.access) if self.api.access else 0
        if self.api.refresh and (not self.api.access or (exp and exp - _now() < 2 * 3600)):
            res = self._refresh_tokens()
            if res == REFRESH_OK:
                self._auth_ok = True
                return True
            if res == REFRESH_NETWORK:
                # нет связи с сайтом — не повод сканировать браузеры и слать «Открой Chrome»
                self.token_status = "error"
                return False
            if not self.api.access or (exp and exp - _now() < 60):
                # сохранённый refresh отклонён — пробуем взять сессию из браузера
                if self._adopt_browser_tokens():
                    self._auth_ok = True
                    return True
                if self._last_refresh_state == REFRESH_NETWORK:
                    self.token_status = "error"
                    return False
                self.token_status = "missing"
                return False
        self.token_status = "ok"
        self._auth_ok = True
        return True

    def _adopt_browser_tokens(self, force: bool = False) -> bool:
        """Пробует найти действующую сессию Pulse в Local Storage браузеров.

        Сканирование тяжёлое (файлы Local Storage браузеров), поэтому не чаще раза в
        BROWSER_SCAN_COOLDOWN секунд (force=True — по явному запросу пользователя).
        """
        now = _now()
        if not force and now - self._last_browser_scan < BROWSER_SCAN_COOLDOWN:
            return False
        self._last_browser_scan = now
        self._last_refresh_state = ""
        for cand in scan_browser_tokens()[:12]:
            probe = PulseApi(cand.get("access") or "", cand.get("refresh") or "", timeout=(4.0, 10.0))
            ok = False
            if probe.refresh:
                res = probe.try_refresh()
                self._last_refresh_state = res
                ok = res == REFRESH_OK
                if res == REFRESH_NETWORK:
                    return False  # сайт недоступен — остальные кандидаты тоже не ответят
            if not ok and probe.access:
                try:
                    probe.status()
                    ok = True
                except ApiError as exc:
                    if exc.is_network:
                        return False
                    ok = False
                except Exception:
                    ok = False
            if ok:
                self.api.access = probe.access
                self.api.refresh = probe.refresh or cand.get("refresh") or ""
                self._save_tokens()
                self.token_status = "ok"
                self.last_error = ""
                self.status_valid_until = 0
                return True
        return False

    # ---------------- основной цикл ----------------
    def manual_poll(self) -> None:
        """Ручная проверка («Проверить снова»): разрешает пересканировать браузеры и снять паузу."""
        self._last_browser_scan = 0.0
        self._last_refresh_attempt = 0.0
        self.status_valid_until = 0.0
        # ручная проверка снимает паузу после неудачной попытки получения
        self._next_claim_try_at = 0.0
        self._claim_fail_count = 0

    def poll(self, force: bool = False) -> list[dict]:
        """Один цикл синхронизации. Возвращает события для UI/уведомлений."""
        try:
            return self._poll_impl(force)
        finally:
            self._persist_if_changed()

    def _poll_impl(self, force: bool = False) -> list[dict]:
        events: list[dict] = []
        now = _now()
        # статус не чаще, чем нужно: при готовом бонусе _apply_status сам ставит короткий срок (2 с),
        # а во время паузы после неудачной попытки — срок до её окончания (иначе дёргали бы сайт каждую секунду)
        if not force and now < self.status_valid_until:
            return events

        if not self._ensure_session():
            if self.token_status == "missing":
                if self.last_error != "missing_session":
                    self.last_error = "missing_session"
                    events.append({"type": "need_login"})
                self.status_valid_until = now + 30
            else:
                self._handle_error(ApiError("Нет связи с сайтом", 0), events, "сессия")
                self.status_valid_until = now + 15
            return events

        # 1) статус
        try:
            raw = self.api.status()
            data = raw.get("data") if isinstance(raw, dict) else None
            if not isinstance(data, dict):
                raise ApiError("пустой ответ статуса")
            self.status_data = data
            self._auth_ok = True
            self.last_error = ""
            self.last_status_at = now
            self._apply_status(data, now, events)
        except ApiError as exc:
            if exc.status in (401, 403):
                # попытка восстановить сессию (не чаще раза в BROWSER_SCAN_COOLDOWN)
                if self._adopt_browser_tokens():
                    # сессия подхвачена заново — повторяем сразу и без ложной ошибки «нет связи»
                    self.status_valid_until = 0
                    return events
                self.token_status = "missing"
                if exc.status == 401:
                    # access больше не принимается: на следующем круге попробуем refresh/браузер
                    self.api.access = ""
                # сразу честное «Нужен вход», а не «HTTP 401» в пилюле
                if self.last_error != "missing_session":
                    self.last_error = "missing_session"
                    events.append({"type": "need_login"})
                self.status_valid_until = now + 30
                return events
            elif exc.is_network:
                # соединение могло умереть после сна/смены сети — следующая попытка со свежим
                reset = getattr(self.api, "reset_session", None)
                if callable(reset):
                    reset()
            self._handle_error(exc, events, "статус")
            self.status_valid_until = now + 15
            return events
        except Exception as exc:  # noqa: BLE001
            self._handle_error(exc, events, "статус")
            self.status_valid_until = now + 15
            return events

        # 2) баланс и история — редко
        if now - self._last_balance_at > 300 or force:
            self._refresh_balance(events)
        if now - self._last_history_at > 600 or force:
            self._refresh_history(events)

        # 3) получение бонуса
        can_claim = bool(self.status_data.get("canClaim"))
        manual = self.force_claim
        if can_claim and (self.settings.get("auto_claim", True) or manual) and not self._claim_in_progress:
            # после неудачной попытки — пауза (5 → 15 → 60 → 300 с); ручное нажатие её сбрасывает
            if manual or _now() >= self._next_claim_try_at:
                self.force_claim = False
                self._claim(events)

        return events

    def _apply_status(self, data: dict, now: float, events: list[dict]) -> None:
        can_claim = bool(data.get("canClaim"))
        prev_ready = bool(self.state.get("can_claim"))
        cards = data.get("cards") or []
        opened_flags = [bool(isinstance(c, dict) and c.get("opened")) for c in cards][:3]
        while len(opened_flags) < 3:
            opened_flags.append(False)
        until_ms = float(data.get("timeUntilNext") or 0)
        self.state["can_claim"] = can_claim
        self.state["cards"] = opened_flags
        self.state["paid_opens"] = int(data.get("paidOpensRemaining") or 0)
        if can_claim:
            self.state["next_at"] = now
            auto = bool(self.settings.get("auto_claim", True))
            self.status_valid_until = now + (2 if auto else 30)
            if self._next_claim_try_at > now:
                # идёт пауза после неудачной попытки — не дёргаем статус каждые 2 секунды
                self.status_valid_until = max(self.status_valid_until, self._next_claim_try_at)
        else:
            self.state["next_at"] = now + max(0.0, until_ms / 1000.0)
            # проверяемся с запасом: чуть раньше времени и затем каждые ~20 с возле нуля
            self.status_valid_until = now + max(5.0, min(30.0, until_ms / 1000.0 + 10))
            # карточка получена/недоступна — предохранитель больше не нужен
            self._claim_fail_count = 0
            self._next_claim_try_at = 0.0
            # старая ошибка получения больше не актуальна (например, бонус забрали на сайте)
            self.state["last_claim_error"] = ""
        if can_claim and not prev_ready:
            events.append({"type": "ready"})
            self.state["ready_notified_for"] = int(self.state.get("next_at") or 0)
        if not can_claim:
            self.state.pop("ready_notified_for", None)
        self.save()

    def _claim_pause(self) -> float:
        """Пауза перед следующей попыткой получения: 5 → 15 → 60 → 300 с."""
        step = CLAIM_BACKOFF[min(max(self._claim_fail_count - 1, 0), len(CLAIM_BACKOFF) - 1)]
        return float(step)

    def _fail_claim(self, events: list[dict], message: str, status: int = 0,
                    backoff: float | None = None) -> None:
        """Неудачная попытка: запоминаем ошибку для UI, эмитим claim_failed и ставим паузу."""
        self._claim_in_progress = False
        now = _now()
        self.last_error = message
        self.state["last_claim_error"] = message
        self._claim_fail_count += 1
        pause = float(backoff) if backoff is not None else self._claim_pause()
        self._next_claim_try_at = now + pause
        self.status_valid_until = now + pause
        self.save()
        events.append({"type": "claim_failed", "message": message, "status": status,
                       "retry_in": int(pause)})

    def _claim(self, events: list[dict]) -> None:
        cards = self.status_data.get("cards") or []
        index = pick_card_index(self.status_data)
        # предохранитель: никогда не нажимаем платную карточку («Открыть» за 29 ₽) и не шлём claim
        # на уже открытую. pick_card_index при отсутствии подходящей карточки возвращает 0,
        # поэтому проверяем именно ту карточку, которая будет отправлена
        bad = (not isinstance(cards, list) or not cards or not isinstance(index, int)
               or index < 0 or index >= len(cards))
        if not bad:
            card = cards[index]
            if isinstance(card, dict):
                bad = bool(card.get("opened")) or card_is_paid(card)
            elif card is not False and card is not None:
                # True/строка и т.п. — нет явного признака «закрыта и бесплатна»
                bad = True
        if bad:
            self._fail_claim(events, "Нет бесплатной карточки для получения — платную программа не открывает",
                             backoff=300)
            return
        self._claim_in_progress = True
        try:
            res = self.api.claim(index)
        except ApiError as exc:
            if exc.status == 403:
                self._fail_claim(events, str(exc) or "сайт отклонил получение (403)", 403, backoff=300)
                return
            if exc.status in (400, 409):
                # уже открыта / недоступна — перечитаем статус, но с паузой, чтобы не долбить API
                self._claim_in_progress = False
                self._claim_fail_count += 1
                pause = self._claim_pause()
                now = _now()
                self._next_claim_try_at = now + pause
                # это не ошибка связи: синхронизация прошла, а тексты status/claim_retry скажут сами
                self.last_error = ""
                self.status_valid_until = now + min(pause, 5.0)
                # событие без всплывающего уведомления: UI снимает «Забираю бонус…» и показывает подсказку
                events.append({"type": "claim_retry", "message": self.last_error,
                               "status": exc.status, "retry_in": int(pause)})
                return
            if exc.is_network:
                message = "Нет связи с сайтом — бонус не получен, повторю автоматически"
            elif exc.status >= 500:
                message = f"Сайт временно недоступен (HTTP {exc.status}) — повторю автоматически"
            else:
                message = str(exc) or f"Не удалось получить бонус (HTTP {exc.status})"
            self._fail_claim(events, message, exc.status)
            return
        except Exception as exc:  # noqa: BLE001
            self._fail_claim(events, f"Не удалось получить бонус: {exc}")
            return
        self._claim_in_progress = False
        self._claim_fail_count = 0
        self._next_claim_try_at = 0.0
        data = res.get("data") if isinstance(res, dict) else None
        if not isinstance(data, dict):
            data = res if isinstance(res, dict) else {}
        reward = data.get("reward") if isinstance(data.get("reward"), dict) else data
        text = reward_to_text(reward) or "Карточка открыта"
        rarity = str(reward.get("rarity") or "") if isinstance(reward, dict) else ""
        now = _now()
        self.state["last_claim_at"] = now
        self.state["last_reward"] = text
        self.state["claimed_today_at"] = now
        self.state["claimed_today_text"] = text
        self.state["next_at"] = now + DAY
        self.state["can_claim"] = False
        self.state["last_claim_error"] = ""
        self.last_error = ""
        self.status_valid_until = 0
        self._last_history_at = 0
        self._last_balance_at = 0
        self.save()
        # ответ claim иногда приходит в другом формате — уточняем награду по истории
        if not rarity or text in ("", "Награда", "Карточка открыта") or reward_to_text(reward) == "Награда":
            self._refresh_history(events)
            history = self.state.get("history") or []
            if history and history[0].get("ts") and abs(float(history[0]["ts"]) - now) < 180:
                text = history[0].get("text") or text
                rarity = str(history[0].get("rarity") or rarity)
                self.state["last_reward"] = text
                self.state["claimed_today_text"] = text
                self.save()
        events.append({"type": "claimed", "text": text, "rarity": rarity})

    def _refresh_balance(self, events: list[dict]) -> None:
        self._last_balance_at = _now()
        try:
            res = self.api.balance()
            data = res.get("data") if isinstance(res, dict) else None
            if isinstance(data, dict) and data.get("balance") is not None:
                self.state["balance"] = data.get("balance")
                self.save()
        except Exception:
            pass

    def _refresh_history(self, events: list[dict]) -> None:
        self._last_history_at = _now()
        try:
            res = self.api.history(1, HISTORY_LIMIT)
            data = res.get("data") if isinstance(res, dict) else None
            if isinstance(data, dict):
                for key in ("total", "totalCount", "count"):
                    if isinstance(data.get(key), int):
                        self.state["history_total"] = int(data[key])
                        break
            items = data if isinstance(data, list) else (data.get("items") if isinstance(data, dict) else None)
            if isinstance(items, list):
                history = []
                for it in items[:HISTORY_LIMIT]:
                    if not isinstance(it, dict):
                        continue
                    ts = iso_to_local(str(it.get("claimed_at") or ""))
                    history.append({
                        "ts": ts,
                        "text": history_item_to_text(it),
                        "rarity": str(it.get("reward_rarity") or ""),
                    })
                self.state["history"] = history
                self.save()
        except Exception:
            pass

    def _handle_error(self, exc: Exception, events: list[dict], where: str) -> None:
        message = str(exc) or exc.__class__.__name__
        if self.last_error != message:
            self.last_error = message
            events.append({"type": "error", "message": message, "where": where})

    # ---------------- снимок для интерфейса ----------------
    def snapshot(self) -> dict:
        now = _now()
        next_at = self.state.get("next_at")
        left = max(0.0, float(next_at) - now) if next_at else 0.0
        history = []
        for item in self.state.get("history") or []:
            history.append({
                "ts": item.get("ts"),
                "when": human_time(item.get("ts"), now),
                "text": item.get("text") or "",
                "rarity": item.get("rarity") or "",
                "rarity_ru": RARITY_RU.get(str(item.get("rarity") or ""), ""),
            })
        last_claim_at = self.state.get("last_claim_at")
        claimed_today_at = self.state.get("claimed_today_at")
        claimed_today_text = self.state.get("claimed_today_text") or ""
        last_reward = self.state.get("last_reward") or ""
        # если локальной записи о получении ещё нет, берём сведения из истории сайта
        if history:
            first_ts = history[0].get("ts")
            if first_ts and not last_claim_at:
                last_claim_at = first_ts
            if first_ts and not claimed_today_at:
                claimed_today_at = first_ts
                claimed_today_text = history[0].get("text") or ""
            if not last_reward:
                last_reward = history[0].get("text") or ""
            # обобщённое «Награда» заменяем на понятное описание из истории
            generic = ("", "Награда", "Карточка открыта")
            first_text = history[0].get("text") or ""
            first_ts = history[0].get("ts")
            if first_text and first_ts:
                try:
                    same_today = datetime.fromtimestamp(float(first_ts)).date() == datetime.fromtimestamp(now).date()
                except Exception:
                    same_today = False
                if same_today and claimed_today_text in generic:
                    claimed_today_text = first_text
                try:
                    recent = abs(float(first_ts) - float(last_claim_at or 0)) < 600
                except Exception:
                    recent = False
                if recent and last_reward in generic:
                    last_reward = first_text
        today = datetime.fromtimestamp(now).date()

        def _is_today(ts) -> bool:
            try:
                return ts is not None and datetime.fromtimestamp(float(ts)).date() == today
            except Exception:
                return False

        claimed_today = _is_today(claimed_today_at) or _is_today(last_claim_at)
        return {
            "can_claim": bool(self.state.get("can_claim")),
            "next_at": next_at,
            "left": left,
            "left_text": fmt_hms(left),
            "last_claim_at": last_claim_at,
            "claimed_today": bool(claimed_today),
            "claimed_today_text": claimed_today_text,
            "last_reward": last_reward,
            "balance": self.state.get("balance"),
            "balance_text": fmt_money(self.state["balance"]) if self.state.get("balance") is not None else "—",
            "cards": list(self.state.get("cards") or [False, False, False]),
            "history": history,
            "history_total": max(int(self.state.get("history_total") or 0), len(history)),
            "error": self.last_error if self.last_error and self.last_error != "missing_session" else "",
            "need_login": self.last_error == "missing_session",
            "claim_error": self.state.get("last_claim_error") or "",
            "settings": dict(self.settings),
            "last_sync": self.last_status_at,
            "auth_ok": self._auth_ok,
            "claiming": self._claim_in_progress,
        }
