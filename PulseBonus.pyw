# -*- coding: utf-8 -*-
"""Pulse · Ежедневный бонус — настольное приложение (PySide6).

Само забирает ежедневную бесплатную карточку на pulsevisuals.pro, как только
она становится доступной, работает из трея и запускается вместе с Windows.

Запуск: PulseBonus.pyw  (или PulseBonus.bat)
"""
from __future__ import annotations

import html
import math
import os
import random
import subprocess
import sys
import threading
import time
import winsound
from datetime import datetime, timedelta

from PySide6.QtCore import (
    Property, QEasingCurve, QEvent, QPoint, QPointF, QPropertyAnimation, QRectF,
    QSize, Qt, QTimer, QUrl, Signal, QThread, QLockFile,
)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtGui import (
    QAction, QBrush, QColor, QConicalGradient, QDesktopServices, QFont, QFontMetrics, QIcon,
    QKeySequence, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QRadialGradient, QRegion,
    QShortcut,
)
from PySide6.QtWidgets import (
    QAbstractButton, QApplication, QFrame, QGraphicsDropShadowEffect, QHBoxLayout, QLabel,
    QMenu, QMessageBox, QPushButton, QScrollArea, QSizeGrip, QSizePolicy, QSystemTrayIcon,
    QVBoxLayout, QWidget,
)
from PySide6.QtWebEngineCore import (
    QWebEnginePage, QWebEngineProfile, QWebEngineSettings, QWebEngineUrlRequestInterceptor,
)
from PySide6.QtWebEngineWidgets import QWebEngineView

from pulse_engine import BonusEngine, DAY, fmt_hms, fmt_money, RARITY_RU, HISTORY_LIMIT
import pulse_update

FROZEN = bool(getattr(sys, "frozen", False))
if FROZEN:
    # собранный exe: state.json, secrets.dat, webprofile и assets лежат рядом с ним
    BASE_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.join(BASE_DIR, "assets")
ICON_PATH = os.path.join(ASSETS, "icon.ico")
ICON_PNG = os.path.join(ASSETS, "icon.png")
URL = "https://pulsevisuals.pro/cases"
PRICING_URL = "https://pulsevisuals.pro/#pricing"
WEB_DIR = os.path.join(BASE_DIR, "webprofile")

FONT = "Segoe UI"
MONO = "Bahnschrift"
DIGITS = "Bahnschrift"

# ---------------------------------------------------------------------- темы
# Каждая тема задаётся набором seed-цветов, остальные оттенки вычисляются от них.
# bg — самый тёмный фон, deep — тёмный акцент, tint/tint2/tint3 — основной градиент акцента,
# cool — холодный блик для фона, pink — «малиновый» акцент второй карточки.
THEME_SEEDS = {
    "violet": {"title": "Фиолетовая", "bg": "#0d0b17", "deep": "#5b3dff", "tint": "#8b6cff",
               "tint2": "#b07cff", "tint3": "#e08cff", "cool": "#6082ff", "pink": "#b4539e"},
    "emerald": {"title": "Изумруд", "bg": "#07120e", "deep": "#0f9f6e", "tint": "#22c58b",
                "tint2": "#5ce0b0", "tint3": "#a7f3c9", "cool": "#2bb3c9", "pink": "#2f9f8f"},
    "ocean": {"title": "Океан", "bg": "#070d1a", "deep": "#2f6bff", "tint": "#4f8dff",
              "tint2": "#7cb2ff", "tint3": "#8fe0ff", "cool": "#3ad0e6", "pink": "#5a7fe0"},
    "crimson": {"title": "Кармин", "bg": "#15080d", "deep": "#c22a5a", "tint": "#f0437a",
                "tint2": "#ff7aa0", "tint3": "#ffb199", "cool": "#a44bff", "pink": "#ff6b9d"},
    "amber": {"title": "Золото", "bg": "#120c05", "deep": "#d97a0c", "tint": "#f5a623",
              "tint2": "#ffc65c", "tint3": "#ffe08a", "cool": "#e0642f", "pink": "#e0722a"},
    "graphite": {"title": "Графит", "bg": "#0b0c11", "deep": "#55607a", "tint": "#8b96b3",
                 "tint2": "#b4bfd9", "tint3": "#e2e9fa", "cool": "#5f7fa8", "pink": "#8a6fae"},
}
THEME_ORDER = ["violet", "emerald", "ocean", "crimson", "amber", "graphite"]
THEME = "violet"
# порядок редкостей для «лучшей награды» в истории
_RARITY_ORDER = {"common": 1, "rare": 2, "epic": 3, "mythic": 4, "legendary": 5}


def _rgb(c: str) -> tuple[int, int, int]:
    c = c.lstrip("#")
    return int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)


def _mix(c1: str, c2: str, k: float) -> str:
    """Смешивает два цвета: k=0 → c1, k=1 → c2."""
    r1, g1, b1 = _rgb(c1)
    r2, g2, b2 = _rgb(c2)
    return "#%02x%02x%02x" % (
        round(r1 + (r2 - r1) * k), round(g1 + (g2 - g1) * k), round(b1 + (b2 - b1) * k)
    )


def _with_alpha(c: str, a: int) -> QColor:
    r, g, b = _rgb(c)
    return QColor(r, g, b, a)


def _rgba_css(c: str, a: float) -> str:
    r, g, b = _rgb(c)
    return f"rgba({r},{g},{b},{a})"


# палитра (значения заполняет apply_theme)
BG = BG_TOP = PANEL = CARD = CARD_2 = BORDER = BORDER_SOFT = ""
TEXT = TEXT_DIM = MUTED = FAINT = ""
ACCENT = ACCENT_2 = ACCENT_3 = GREEN = ROSE = AMBER = BLUE = ""
BG_A = BG_B = BG_C = BLOB1 = BLOB2 = BLOB3 = ""
WIN_BORDER_A = WIN_BORDER_B = WIN_BORDER_C = ""
HERO_A = HERO_B = HERO_C = HERO_BORDER_A = HERO_BORDER_B = HERO_BORDER_C = ""
DECOR = DUST = SPARK = ""
RING_IN_A = RING_IN_B = RING_IN_C = RING_IN_BORDER = TRACK = TICK = ""
RING_1 = RING_2 = RING_3 = RING_4 = RING_5 = RING_6 = RING_TXT_B = RING_TXT_C = ""
CARD_A = CARD_B = CARD_C = CARD_BORDER_A = CARD_BORDER_B = CARD_BORDER_C = ""
GLOW_CARD = GLOW_PINK = STAT1_GLYPH = STAT2_GLYPH = ""
BTN_A = BTN_B = BTN_HOVER_A = BTN_HOVER_B = BTN_BORDER = BTN_PRESS = BTN_GLOW = ""
FEAT_A = FEAT_B = FEAT_C = FEAT_BORDER = ""
CHIP_ON_A = CHIP_ON_B = CHIP_ON_C = CHIP_ON_BORDER = CHIP_OFF_A = CHIP_OFF_B = CHIP_OFF_BORDER = ""
HOT_A = HOT_B = STREAK_BG = STREAK_BORDER = STREAK_TEXT = ""
ICON1 = ICON2 = ICON3 = ICON4 = ICON5 = ""
GHOST_BG = GHOST_BORDER = GHOST_HOVER = GHOST_HOVER_BORDER = GHOST_PRESS = GHOST_DISABLED_TEXT = ""
MENU_HOVER = ADDR_BG = WEBVIEW_BG = ""
PILL_ACCENT_BG = PILL_ACCENT_BORDER = PILL_ACCENT_TEXT = PILL_WAIT_BG = PILL_WAIT_BORDER = ""
RARITY_COLORS: dict = {}


def apply_theme(name: str) -> None:
    """Пересчитывает всю палитру модуля под выбранную тему."""
    global THEME
    global BG, BG_TOP, PANEL, CARD, CARD_2, BORDER, BORDER_SOFT, TEXT, TEXT_DIM, MUTED, FAINT
    global ACCENT, ACCENT_2, ACCENT_3, GREEN, ROSE, AMBER, BLUE
    global BG_A, BG_B, BG_C, BLOB1, BLOB2, BLOB3, WIN_BORDER_A, WIN_BORDER_B, WIN_BORDER_C
    global HERO_A, HERO_B, HERO_C, HERO_BORDER_A, HERO_BORDER_B, HERO_BORDER_C, DECOR, DUST, SPARK
    global RING_IN_A, RING_IN_B, RING_IN_C, RING_IN_BORDER, TRACK, TICK
    global RING_1, RING_2, RING_3, RING_4, RING_5, RING_6, RING_TXT_B, RING_TXT_C
    global CARD_A, CARD_B, CARD_C, CARD_BORDER_A, CARD_BORDER_B, CARD_BORDER_C
    global GLOW_CARD, GLOW_PINK, STAT1_GLYPH, STAT2_GLYPH
    global BTN_A, BTN_B, BTN_HOVER_A, BTN_HOVER_B, BTN_BORDER, BTN_PRESS, BTN_GLOW
    global FEAT_A, FEAT_B, FEAT_C, FEAT_BORDER
    global CHIP_ON_A, CHIP_ON_B, CHIP_ON_C, CHIP_ON_BORDER, CHIP_OFF_A, CHIP_OFF_B, CHIP_OFF_BORDER
    global HOT_A, HOT_B, STREAK_BG, STREAK_BORDER, STREAK_TEXT
    global ICON1, ICON2, ICON3, ICON4, ICON5
    global GHOST_BG, GHOST_BORDER, GHOST_HOVER, GHOST_HOVER_BORDER, GHOST_PRESS, GHOST_DISABLED_TEXT
    global MENU_HOVER, ADDR_BG, WEBVIEW_BG
    global PILL_ACCENT_BG, PILL_ACCENT_BORDER, PILL_ACCENT_TEXT, PILL_WAIT_BG, PILL_WAIT_BORDER

    if name not in THEME_SEEDS:
        name = "violet"
    THEME = name
    s = THEME_SEEDS[name]
    bg, deep, tint, tint2, tint3, cool, pink = (
        s["bg"], s["deep"], s["tint"], s["tint2"], s["tint3"], s["cool"], s["pink"]
    )
    W = "#ffffff"

    BG = bg
    BG_TOP = _mix(bg, tint, 0.10)
    PANEL = _mix(bg, W, 0.035)
    CARD = _mix(bg, tint, 0.035)
    CARD_2 = _mix(bg, tint, 0.06)
    BORDER = _mix(bg, tint, 0.16)
    BORDER_SOFT = _mix(bg, tint, 0.09)
    TEXT = _mix(W, tint, 0.06)
    TEXT_DIM = _mix("#e4e0f2", tint, 0.08)
    MUTED = _mix("#9a95b4", tint, 0.22)
    FAINT = _mix(MUTED, bg, 0.40)
    ACCENT, ACCENT_2, ACCENT_3 = tint, tint2, tint3
    GREEN, ROSE, AMBER, BLUE = "#4ade80", "#fb7185", "#fbbf24", "#60a5fa"
    # цвета редкостей не привязаны к акценту темы: эпик — фиолетовый, легендарка — золото,
    # мифик — розово-красный (иначе в «Изумруде» эпик сливался с зелёным «успехом»)
    RARITY_COLORS.update({
        "common": _mix("#a8a4bd", tint, 0.10), "rare": BLUE, "epic": "#a78bfa",
        "mythic": "#f43f5e", "legendary": "#fbbf24",
    })

    BG_A, BG_B, BG_C = _mix(bg, tint, 0.13), _mix(bg, tint, 0.05), _mix(bg, "#000000", 0.18)
    BLOB1, BLOB2, BLOB3 = tint, tint3, cool
    WIN_BORDER_A, WIN_BORDER_B, WIN_BORDER_C = (
        _mix(bg, tint, 0.42), _mix(bg, tint, 0.20), _mix(bg, tint, 0.12)
    )

    HERO_A, HERO_B, HERO_C = _mix(bg, tint, 0.24), _mix(bg, tint, 0.11), _mix(bg, tint, 0.05)
    HERO_BORDER_A, HERO_BORDER_B, HERO_BORDER_C = (
        _mix(bg, tint, 0.42), _mix(bg, tint, 0.26), _mix(bg, tint, 0.17)
    )
    DECOR = _mix(tint2, W, 0.20)
    DUST = _mix(W, tint, 0.16)
    SPARK = _mix(W, tint, 0.10)

    RING_IN_A, RING_IN_B, RING_IN_C = _mix(bg, tint, 0.07), _mix(bg, tint, 0.02), _mix(bg, "#000000", 0.35)
    RING_IN_BORDER = _mix(bg, tint, 0.28)
    TRACK = _mix(bg, tint, 0.17)
    TICK = _mix(tint2, W, 0.12)
    RING_1 = deep
    RING_2 = _mix(deep, tint, 0.55)
    RING_3 = _mix(tint2, tint3, 0.5)
    RING_4 = _mix(tint, deep, 0.40)
    RING_5 = tint2
    RING_6 = tint3
    RING_TXT_B = _mix(W, tint, 0.10)
    RING_TXT_C = _mix(tint2, tint3, 0.45)

    CARD_A, CARD_B, CARD_C = _mix(bg, tint, 0.14), _mix(bg, tint, 0.07), _mix(bg, tint, 0.03)
    CARD_BORDER_A, CARD_BORDER_B, CARD_BORDER_C = (
        _mix(bg, tint, 0.35), _mix(bg, tint, 0.18), _mix(bg, tint, 0.11)
    )
    GLOW_CARD = tint
    GLOW_PINK = pink
    STAT1_GLYPH = _mix(W, tint, 0.22)
    STAT2_GLYPH = _mix(W, pink, 0.20)

    BTN_A = _mix(deep, tint, 0.40)
    BTN_B = _mix(tint, tint2, 0.45)
    BTN_HOVER_A = _mix(BTN_A, W, 0.08)
    BTN_HOVER_B = _mix(BTN_B, W, 0.08)
    BTN_BORDER = _mix(BTN_B, W, 0.22)
    BTN_PRESS = _mix(BTN_A, "#000000", 0.12)
    BTN_GLOW = BTN_A
    FEAT_A = _mix(deep, tint, 0.35)
    FEAT_B = _mix(tint, tint2, 0.45)
    FEAT_C = _mix(tint2, tint3, 0.45)
    FEAT_BORDER = _mix(FEAT_C, W, 0.35)
    CHIP_ON_A = _mix(deep, tint, 0.45)
    CHIP_ON_B = _mix(tint, tint2, 0.30)
    CHIP_ON_C = tint3
    CHIP_ON_BORDER = _mix(tint2, W, 0.35)
    CHIP_OFF_A = _mix(bg, tint, 0.15)
    CHIP_OFF_B = BG_TOP
    CHIP_OFF_BORDER = _mix(bg, tint, 0.30)
    HOT_A = _mix(tint2, tint3, 0.35)
    HOT_B = CHIP_ON_A
    STREAK_BG = _rgba_css(tint, 0.16)
    STREAK_BORDER = _rgba_css(_mix(tint2, W, 0.25), 0.42)
    STREAK_TEXT = _mix(W, tint, 0.16)

    ICON1 = _mix(tint2, W, 0.25)
    ICON2 = _mix(cool, W, 0.30)
    ICON3 = "#7fe0b0"
    ICON4 = "#ffc978"
    ICON5 = "#ff9fb8"

    GHOST_BG = _mix(bg, tint, 0.06)
    GHOST_BORDER = _mix(bg, tint, 0.14)
    GHOST_HOVER = _mix(bg, tint, 0.11)
    GHOST_HOVER_BORDER = _mix(bg, tint, 0.30)
    GHOST_PRESS = _mix(bg, tint, 0.08)
    GHOST_DISABLED_TEXT = _mix(MUTED, bg, 0.25)
    MENU_HOVER = _mix(bg, tint, 0.13)
    ADDR_BG = _mix(bg, tint, 0.07)
    WEBVIEW_BG = BG_C
    PILL_ACCENT_BG = _mix(bg, tint, 0.09)
    PILL_ACCENT_BORDER = _mix(bg, tint, 0.28)
    PILL_ACCENT_TEXT = RING_TXT_B
    PILL_WAIT_BG = _mix(bg, tint, 0.05)
    PILL_WAIT_BORDER = _mix(bg, tint, 0.18)


apply_theme("violet")


# ====================================================================== автозапуск
def autostart_command() -> str:
    # list2cmdline корректно экранирует пробелы и кавычки в пути (правила MS C runtime)
    if getattr(sys, "frozen", False):
        return subprocess.list2cmdline([sys.executable, "--minimized"])
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    runner = pyw if os.path.exists(pyw) else exe
    return subprocess.list2cmdline([runner, os.path.abspath(__file__), "--minimized"])


def _winreg():
    import winreg
    return winreg


def autostart_saved_command() -> str:
    try:
        winreg = _winreg()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, "PulseBonus")
            return str(value)
    except Exception:
        return ""


_AUTOSTART_CACHE = {"at": 0.0, "value": False}


def autostart_enabled(force: bool = False) -> bool:
    """Читает реестр не чаще раза в 10 секунд (иначе таймер UI дёргал бы реестр 4 раза в секунду)."""
    now = time.time()
    if not force and now - _AUTOSTART_CACHE["at"] < 10.0:
        return bool(_AUTOSTART_CACHE["value"])
    value = bool(autostart_saved_command())
    _AUTOSTART_CACHE["at"] = now
    _AUTOSTART_CACHE["value"] = value
    return value


def set_autostart(enable: bool) -> bool:
    try:
        winreg = _winreg()
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run",
                            0, winreg.KEY_SET_VALUE) as key:
            if enable:
                winreg.SetValueEx(key, "PulseBonus", 0, winreg.REG_SZ, autostart_command())
            else:
                try:
                    winreg.DeleteValue(key, "PulseBonus")
                except FileNotFoundError:
                    pass
        _AUTOSTART_CACHE["at"] = time.time()
        _AUTOSTART_CACHE["value"] = bool(enable)
        return True
    except Exception:
        return False


def play_sound(kind: str) -> None:
    def worker() -> None:
        try:
            if kind == "claimed":
                for _ in range(2):
                    winsound.MessageBeep(winsound.MB_OK)
                    time.sleep(0.25)
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            elif kind == "ready":
                winsound.MessageBeep(winsound.MB_ICONASTERISK)
            else:
                winsound.MessageBeep(winsound.MB_ICONHAND)
        except Exception:
            pass
    threading.Thread(target=worker, daemon=True).start()


# ====================================================================== фоновый поток
class Worker(QThread):
    result = Signal(object)

    def __init__(self, engine: BonusEngine, parent=None) -> None:
        super().__init__(parent)
        self.engine = engine
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._commands: list[tuple] = []
        self._last_key = None

    def command(self, *cmd) -> None:
        with self._lock:
            self._commands.append(cmd)
        self._wake.set()

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()

    def _drain(self) -> list[tuple]:
        with self._lock:
            cmds, self._commands = self._commands, []
        return cmds

    def _check_update(self, manual: bool) -> dict:
        """Проверка последнего релиза на GitHub (выполняется в фоновом потоке)."""
        try:
            info = pulse_update.check_latest()
        except pulse_update.UpdateError as exc:
            return {"type": "update_check", "ok": False, "manual": manual, "message": str(exc)}
        except Exception:  # noqa: BLE001
            return {"type": "update_check", "ok": False, "manual": manual,
                    "message": "Не удалось проверить обновления"}
        return {"type": "update_check", "ok": True, "manual": manual, **info}

    def _install_update(self, info) -> dict:
        """Скачивает, проверяет и готовит обновление; запуск установки — уже после выхода приложения."""
        if not FROZEN:
            return {"type": "update_error", "message": "Обновление доступно только для exe-сборки"}
        if not isinstance(info, dict):
            return {"type": "update_error", "message": "Нет данных об обновлении"}
        total = info.get("size") if isinstance(info.get("size"), int) else 0
        last_emit = [0.0]

        def progress(done: int, _total: int) -> None:
            now = time.time()
            if now - last_emit[0] < 0.25:
                return
            last_emit[0] = now
            self.result.emit({
                "events": [{"type": "update_progress", "done": int(done), "total": int(total)}],
                "snapshot": self.engine.snapshot(),
            })

        try:
            apply_cmd = pulse_update.prepare_update(info, BASE_DIR, progress=progress)
        except pulse_update.UpdateError as exc:
            return {"type": "update_error", "message": str(exc)}
        except Exception:  # noqa: BLE001
            return {"type": "update_error", "message": "Не удалось подготовить обновление"}
        return {"type": "update_ready", "version": str(info.get("latest") or ""), "apply_cmd": apply_cmd}

    def run(self) -> None:
        # первый опрос — сразу
        force = True
        next_update_at = time.time() + 20.0  # первая автоматическая проверка обновлений — после старта
        while not self._stop.is_set():
            # сбрасываем сигнал до обработки команд: команда, пришедшая во время опроса,
            # не потеряется, а сразу разбудит ожидание в конце круга
            self._wake.clear()
            pending: list[dict] = []
            for cmd in self._drain():
                name = cmd[0]
                if name == "setting":
                    self.engine.update_setting(cmd[1], cmd[2])
                    if cmd[1] == "auto_claim":
                        force = True
                elif name == "state":
                    # служебные поля состояния меняем только здесь, чтобы не было гонки за state.json
                    self.engine.state[cmd[1]] = cmd[2]
                    self.engine.save()
                elif name == "claim":
                    self.engine.force_claim = True
                    self.engine.status_valid_until = 0
                    force = True
                elif name == "poll":
                    # ручная проверка: разрешаем пересканировать браузеры и снять паузы
                    manual_poll = getattr(self.engine, "manual_poll", None)
                    if callable(manual_poll):
                        manual_poll()
                    else:
                        self.engine.status_valid_until = 0
                    force = True
                elif name == "update_check":
                    pending.append(self._check_update(bool(cmd[1]) if len(cmd) > 1 else False))
                elif name == "update_install":
                    pending.append(self._install_update(cmd[1] if len(cmd) > 1 else None))
            if self._stop.is_set():
                break
            try:
                events = self.engine.poll(force=force)
            except Exception as exc:  # noqa: BLE001
                events = [{"type": "error", "message": str(exc)}]
            force = False
            if self._stop.is_set():
                break
            # плановая проверка обновлений (если включена в настройках)
            now = time.time()
            if now >= next_update_at:
                next_update_at = now + pulse_update.CHECK_INTERVAL
                if self.engine.settings.get("auto_update", True):
                    pending.append(self._check_update(False))
            events = pending + events
            snap = self.engine.snapshot()
            key = repr({k: v for k, v in snap.items() if k not in ("left", "left_text")})
            if events or key != self._last_key:
                self._last_key = key
                self.result.emit({"events": events, "snapshot": snap})
            # после получения — быстро дотягиваем баланс и историю
            after = 2.0 if any(e.get("type") == "claimed" for e in events) else 1.0
            self._wake.wait(after)
        # при выходе новый цикл не начинаем: состояние уже сохранено на каждом шаге


# ====================================================================== виджеты
class Backdrop(QFrame):
    """Фон окна: градиент, медленно плывущие цветные пятна (аврора) и рамка."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)

    def _tick(self) -> None:
        if self.isVisible():
            self._phase = (self._phase + 0.0016) % 1.0
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(r, 22, 22)
        p.setClipPath(path)
        w, h = self.width(), self.height()
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0.0, QColor(BG_A))
        g.setColorAt(0.35, QColor(BG_B))
        g.setColorAt(1.0, QColor(BG_C))
        p.fillRect(self.rect(), g)

        t = self._phase * 2 * math.pi
        # три пятна медленно дрейфуют по замкнутым траекториям
        blobs = [
            (0.50 + 0.20 * math.sin(t), 0.08 + 0.05 * math.cos(t * 2), 0.80, _with_alpha(BLOB1, 84)),
            (0.10 + 0.12 * math.cos(t + 1.1), 0.66 + 0.10 * math.sin(t + 0.4), 0.55, _with_alpha(BLOB2, 40)),
            (0.92 + 0.06 * math.cos(t * 1.3 + 2.0), 0.30 + 0.12 * math.sin(t * 1.2 + 1.0), 0.52,
             _with_alpha(BLOB3, 38)),
        ]
        for fx, fy, rad, col in blobs:
            center = QPointF(w * fx, h * fy)
            rg = QRadialGradient(center, w * rad)
            rg.setColorAt(0.0, col)
            mid = QColor(col)
            mid.setAlpha(int(col.alpha() * 0.35))
            rg.setColorAt(0.5, mid)
            end = QColor(col)
            end.setAlpha(0)
            rg.setColorAt(1.0, end)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(rg))
            p.drawEllipse(center, w * rad, w * rad)
        p.setClipping(False)
        # градиентная рамка окна
        border = QLinearGradient(0, 0, 0, h)
        border.setColorAt(0.0, QColor(WIN_BORDER_A))
        border.setColorAt(0.5, QColor(WIN_BORDER_B))
        border.setColorAt(1.0, QColor(WIN_BORDER_C))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(border), 1.2))
        p.drawRoundedRect(r, 22, 22)


def is_holiday_season() -> bool:
    """Новогодний сезон: весь декабрь и первая половина января."""
    now = datetime.now()
    return now.month == 12 or (now.month == 1 and now.day <= 14)


class SnowOverlay(QWidget):
    """Слой со снегом поверх содержимого окна (клики проходят сквозь него)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        rnd = random.Random(2027)
        self._flakes = []
        for _ in range(42):
            depth = rnd.random() ** 1.3  # ближние хлопья крупнее и быстрее
            self._flakes.append({
                "x": rnd.random(),
                "y": rnd.random(),
                "r": 0.9 + depth * 2.4,
                "vy": 16.0 + depth * 40.0,
                "amp": 5.0 + depth * 15.0,
                "freq": 0.18 + rnd.random() * 0.3,
                "ph": rnd.random() * 2 * math.pi,
                "a": 80 + int(depth * 150),
                "star": depth > 0.5,
                "rot": rnd.random() * 60.0,
                "spin": (rnd.random() - 0.5) * 50.0,
            })
        self._elapsed = 0.0
        self._last = time.time()
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(50)

    def _tick(self) -> None:
        if not self.isVisible():
            self._last = time.time()
            return
        now = time.time()
        self._elapsed += min(0.1, now - self._last)
        self._last = now
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if w < 10 or h < 10:
            return
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 22, 22)
        p.setClipPath(clip)
        t = self._elapsed
        for f in self._flakes:
            yy = (f["y"] * (h + 24) + f["vy"] * t) % (h + 24) - 12
            xx = f["x"] * w + math.sin(t * f["freq"] + f["ph"]) * f["amp"]
            # мягкое сияние вокруг хлопья
            halo_r = f["r"] * 3.4
            rg = QRadialGradient(QPointF(xx, yy), halo_r)
            rg.setColorAt(0.0, QColor(226, 236, 255, int(f["a"] * 0.45)))
            rg.setColorAt(1.0, QColor(226, 236, 255, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(rg))
            p.drawEllipse(QPointF(xx, yy), halo_r, halo_r)
            if f["star"]:
                # объёмная снежинка-звёздочка из шести лучей
                p.save()
                p.translate(xx, yy)
                p.rotate(f["rot"] + f["spin"] * t)
                pen = QPen(QColor(240, 246, 255, min(255, f["a"] + 20)), 1.0)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                ln = f["r"] * 1.9
                for k in range(3):
                    p.rotate(60.0)
                    p.drawLine(QPointF(-ln, 0), QPointF(ln, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(255, 255, 255, min(255, f["a"] + 50)))
                p.drawEllipse(QPointF(0, 0), f["r"] * 0.55, f["r"] * 0.55)
                p.restore()
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(243, 246, 255, f["a"]))
                p.drawEllipse(QPointF(xx, yy), f["r"], f["r"])


class BurstOverlay(QWidget):
    """Короткий салют поверх карточки с кольцом при получении награды (клики проходят сквозь него)."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._parts: list[dict] = []
        self._center = QPointF(0, 0)
        self._t0 = 0.0
        self._dur = 1.0
        self._power = 1
        self._colors: list[str] = []
        self._start_radius = 0.0
        self._timer = QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self.hide()

    def start(self, center: QPointF, power: int = 1, colors: list[str] | None = None,
              start_radius: float = 0.0) -> None:
        """center — центр кольца в координатах оверлея; power: 1 — искры, 2 — залп, 3 — легендарный.

        start_radius — радиус, на котором рождаются частицы (край кольца): так салют разлетается
        наружу и не перекрывает цифры таймера в центре.
        """
        power = max(1, min(3, int(power)))
        rnd = random.Random()
        n = {1: 20, 2: 38, 3: 58}[power]
        self._parts = []
        self._start_radius = max(0.0, float(start_radius))
        for i in range(n):
            ang = rnd.random() * math.tau
            speed = (0.35 + rnd.random() ** 0.7) * (150.0 + 70.0 * power)
            life = 0.6 + rnd.random() * 0.5 + (0.2 if power >= 2 and i % 3 == 0 else 0.0)
            self._parts.append({
                "ang": ang,
                "vx": math.cos(ang) * speed,
                "vy": math.sin(ang) * speed - 40.0 * power,
                "r": 1.3 + rnd.random() * (2.0 + 0.5 * power),
                "life": life,
                "color": rnd.randrange(5),
                "star": rnd.random() < (0.18 + 0.1 * power),
                "rot": rnd.random() * 360.0,
                "spin": (rnd.random() - 0.5) * 540.0,
            })
        self._center = QPointF(center)
        self._t0 = time.time()
        self._dur = max((p["life"] for p in self._parts), default=1.0)
        self._power = power
        self._colors = list(colors or [ACCENT_3, ACCENT_2, ROSE, SPARK, RING_TXT_B])
        parent = self.parentWidget()
        if parent is not None:
            self.setGeometry(parent.rect())
        self.raise_()
        self.show()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()
        self._parts = []
        self.hide()

    def _tick(self) -> None:
        if not self.isVisible() or time.time() - self._t0 >= self._dur:
            self.stop()
            return
        self.update()

    def _pos(self, part: dict, t: float) -> QPointF:
        life = part["life"]
        t = max(0.0, min(t, life))
        k = t / life
        drag = (1.0 - (1.0 - k) ** 2) * life * 0.55
        sr = self._start_radius
        ang = part.get("ang", 0.0)
        return QPointF(
            self._center.x() + math.cos(ang) * sr + part["vx"] * drag,
            self._center.y() + math.sin(ang) * sr + part["vy"] * drag + 210.0 * drag * drag,
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        if not self._parts:
            return
        t = time.time() - self._t0
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        clip = QPainterPath()
        clip.addRoundedRect(QRectF(0.5, 0.5, w - 1, h - 1), 18, 18)
        p.setClipPath(clip)
        # у залпа (эпик и выше) в начале расходится кольцо-вспышка
        if self._power >= 2 and t < 0.42:
            k = t / 0.42
            # кольцо-вспышка стартует от края кольца и расходится наружу, не задевая цифры
            rad = max(88.0, self._start_radius) + 70.0 * (1.0 - (1.0 - k) ** 2)
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.setPen(QPen(_with_alpha(RING_2, int(170 * (1.0 - k))), 2.4))
            p.drawEllipse(self._center, rad, rad)
        if t < 0.18:
            k = 1.0 - t / 0.18
            rg = QRadialGradient(self._center, 110.0)
            rg.setColorAt(0.0, _with_alpha(ACCENT_3, int(80 * k)))
            rg.setColorAt(1.0, _with_alpha(ACCENT_3, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(rg))
            p.drawEllipse(self._center, 110.0, 110.0)
        for part in self._parts:
            life = part["life"]
            if t >= life:
                continue
            k = t / life
            fade = max(0.0, 1.0 - k ** 1.6)
            col = self._colors[part["color"] % len(self._colors)]
            head = self._pos(part, t)
            tail = self._pos(part, max(0.0, t - 0.07))
            pen = QPen(_with_alpha(col, int(210 * fade)), max(1.0, part["r"] * 0.9))
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(tail, head)
            p.setPen(Qt.PenStyle.NoPen)
            if part["star"]:
                p.save()
                p.translate(head)
                p.rotate(part["rot"] + part["spin"] * t)
                size = part["r"] * (1.6 + 0.4 * life)
                path = QPainterPath()
                path.moveTo(0, -size)
                path.quadTo(size * 0.22, -size * 0.22, size, 0)
                path.quadTo(size * 0.22, size * 0.22, 0, size)
                path.quadTo(-size * 0.22, size * 0.22, -size, 0)
                path.quadTo(-size * 0.22, -size * 0.22, 0, -size)
                p.setBrush(_with_alpha("#ffffff", int(235 * fade)))
                p.drawPath(path)
                p.restore()
            else:
                p.setBrush(_with_alpha(col, int(235 * fade)))
                p.drawEllipse(head, part["r"], part["r"])


def burst_power_for_rarity(rarity: str) -> int:
    """Сила салюта по редкости награды: обычная/редкая — искры, эпик/мифик — залп, легендарная — максимум."""
    rarity = (rarity or "").lower()
    if rarity == "legendary":
        return 3
    if rarity in ("epic", "mythic"):
        return 2
    return 1


class HeroCard(QFrame):
    """Верхняя карточка: градиент, свечение, частицы и декоративные элементы."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._phase = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(60)
        # (x, y0, скорость, размер, сдвиг фазы, прозрачность)
        self._dust = [
            (0.08, 0.80, 0.055, 2.2, 0.00, 120),
            (0.14, 0.30, 0.040, 1.6, 0.35, 90),
            (0.22, 0.62, 0.070, 1.4, 0.70, 80),
            (0.33, 0.92, 0.045, 2.0, 0.15, 100),
            (0.71, 0.86, 0.060, 1.8, 0.55, 110),
            (0.80, 0.42, 0.038, 2.4, 0.25, 120),
            (0.88, 0.72, 0.050, 1.5, 0.85, 90),
            (0.93, 0.24, 0.066, 1.6, 0.45, 80),
            (0.60, 0.14, 0.042, 1.4, 0.10, 70),
            (0.40, 0.18, 0.050, 1.6, 0.65, 80),
        ]

    def _tick(self) -> None:
        if self.isVisible():
            self._phase = (self._phase + 0.004) % 1.0
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        p.setClipPath(path)
        w, h = self.width(), self.height()
        g = QLinearGradient(0, 0, 0, h)
        g.setColorAt(0.0, QColor(HERO_A))
        g.setColorAt(0.42, QColor(HERO_B))
        g.setColorAt(1.0, QColor(HERO_C))
        p.fillRect(self.rect(), g)

        # верхний блик-полоса
        hl = QLinearGradient(0, 0, 0, 60)
        hl.setColorAt(0.0, QColor(255, 255, 255, 26))
        hl.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(0, 0, w, 60), hl)

        # центр кольца берём из его фактической геометрии
        ring = self.findChild(Ring)
        if ring is not None and ring.geometry().width() > 0:
            c = ring.geometry().center()
            cx, cy = float(c.x()) + 0.5, float(c.y()) + 0.5
        else:
            cx, cy = w / 2.0, 14 + 102
        rg = QRadialGradient(QPointF(cx, cy), w * 0.74)
        rg.setColorAt(0.0, _with_alpha(BLOB1, 96))
        rg.setColorAt(0.5, _with_alpha(BLOB1, 26))
        rg.setColorAt(1.0, _with_alpha(BLOB1, 0))
        p.fillRect(self.rect(), rg)

        # декоративные окружности
        p.setBrush(Qt.BrushStyle.NoBrush)
        dashed = QPen(_with_alpha(DECOR, 40), 1.2)
        dashed.setStyle(Qt.PenStyle.CustomDashLine)
        dashed.setDashPattern([1.5, 5.0])
        p.setPen(dashed)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        p.save()
        p.translate(cx, cy)
        p.rotate(self._phase * 360.0 * 0.25)
        p.drawEllipse(QPointF(0, 0), 124, 124)
        p.restore()
        p.setPen(QPen(_with_alpha(DECOR, 18), 1.0))
        p.drawEllipse(QPointF(cx, cy), 136, 136)

        # плавающие пылинки
        p.setPen(Qt.PenStyle.NoPen)
        for fx, y0, speed, size, ph, alpha in self._dust:
            t = (y0 + self._phase * speed * 12.0 + ph) % 1.0
            yy = h * (1.0 - t * 0.86) - 8
            xx = w * fx + math.sin((t + ph) * 6.283 * 2.0) * 9.0
            fade = math.sin(math.pi * max(0.0, min(1.0, (t + 0.08) / 0.86))) ** 1.4
            p.setBrush(_with_alpha(DUST, int(alpha * fade)))
            p.drawEllipse(QPointF(xx, yy), size, size)

        # звёздочки-искры (мерцают)
        def spark(sx: float, sy: float, size: float, alpha: int) -> None:
            sp = QPainterPath()
            sp.moveTo(sx, sy - size)
            sp.quadTo(sx + size * 0.18, sy - size * 0.18, sx + size, sy)
            sp.quadTo(sx + size * 0.18, sy + size * 0.18, sx, sy + size)
            sp.quadTo(sx - size * 0.18, sy + size * 0.18, sx - size, sy)
            sp.quadTo(sx - size * 0.18, sy - size * 0.18, sx, sy - size)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_with_alpha(SPARK, alpha))
            p.drawPath(sp)

        def blink(shift: float) -> float:
            return 0.55 + 0.45 * math.sin((self._phase * 3.0 + shift) * 6.283)

        spark(42, 50, 7.5, int(170 * blink(0.0)))
        spark(64, 84, 3.5, int(110 * blink(0.3)))
        spark(w - 46, 66, 6.5, int(150 * blink(0.6)))
        spark(w - 72, 38, 3.2, int(100 * blink(0.15)))
        spark(54, h - 116, 4.2, int(100 * blink(0.8)))
        spark(w - 58, h - 60, 6.0, int(130 * blink(0.45)))

        if is_holiday_season():
            self._paint_snow_cap(p, w)

        p.setClipping(False)
        # градиентная обводка карточки
        border = QLinearGradient(0, 0, w, h)
        border.setColorAt(0.0, QColor(HERO_BORDER_A))
        border.setColorAt(0.5, QColor(HERO_BORDER_B))
        border.setColorAt(1.0, QColor(HERO_BORDER_C))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(border), 1.2))
        p.drawRoundedRect(r, 18, 18)

    @staticmethod
    def _paint_snow_cap(p: QPainter, w: int) -> None:
        """Снежная шапка с неровным краем по верху карточки."""
        bottom = 8.0
        path = QPainterPath()
        path.moveTo(-2, -2)
        path.lineTo(w + 2, -2)
        path.lineTo(w + 2, bottom)
        x = float(w + 2)
        while x > -2:
            nx = x - 26.0
            dip = bottom + 3.0 + 2.2 * math.sin(x * 0.052) + 1.6 * math.sin(x * 0.021 + 1.3)
            path.quadTo((x + nx) / 2.0, dip + 3.0, nx, dip)
            x = nx
        path.lineTo(-2, -2)
        path.closeSubpath()
        g = QLinearGradient(0, 0, 0, bottom + 11)
        g.setColorAt(0.0, QColor(246, 248, 255, 235))
        g.setColorAt(0.6, QColor(214, 224, 255, 170))
        g.setColorAt(1.0, QColor(180, 196, 255, 105))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        p.drawPath(path)
        # блёстки на снегу
        rnd = random.Random(11)
        for _ in range(16):
            sx = 16 + rnd.random() * max(1.0, w - 32)
            sy = 2.0 + rnd.random() * 5.5
            p.setBrush(QColor(255, 255, 255, 150 + int(rnd.random() * 95)))
            p.drawEllipse(QPointF(sx, sy), 0.9, 0.9)


class Ring(QWidget):
    """Круговой прогресс с обратным отсчётом внутри."""

    def __init__(self, parent=None, size: int = 204) -> None:
        super().__init__(parent)
        # рисуем всегда в логической сетке 204×204 и масштабируем под нужный размер
        self.setFixedSize(int(size), int(size))
        self.left = 0.0
        self.total = float(DAY)
        self.state = "wait"
        self._pulse = 0.0
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._animate)
        self._timer.start(50)

    def _animate(self) -> None:
        self._pulse = (self._pulse + 0.03) % 1.0
        if self.isVisible():
            self.update()

    def set_values(self, left: float, state: str) -> None:
        self.left = max(0.0, float(left))
        if state != self.state:
            self.state = state
        self.update()

    def _point(self, rect: QRectF, deg: float) -> QPointF:
        rad = math.radians(deg)
        cx, cy = rect.center().x(), rect.center().y()
        rr = rect.width() / 2.0
        return QPointF(cx + rr * math.cos(rad), cy - rr * math.sin(rad))

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        scale = min(self.width(), self.height()) / 204.0
        if scale <= 0:
            return
        if abs(scale - 1.0) > 1e-3:
            p.scale(scale, scale)
        w = h = 204.0
        cx, cy = w / 2.0, h / 2.0
        stroke = 10.0
        m = 20.0
        rect = QRectF(m, m, w - 2 * m, h - 2 * m)
        rr = rect.width() / 2.0
        center = QPointF(cx, cy)

        # «безель» из делений вокруг кольца
        p.setPen(Qt.PenStyle.NoPen)
        for i in range(60):
            ang = math.radians(i * 6.0)
            major = i % 5 == 0
            r0 = rr + 11.5
            r1 = r0 + (6.5 if major else 3.0)
            c = _with_alpha(TICK, 130 if major else 56)
            pen = QPen(c, 1.5 if major else 1.0)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(pen)
            p.drawLine(
                QPointF(cx + r0 * math.cos(ang), cy - r0 * math.sin(ang)),
                QPointF(cx + r1 * math.cos(ang), cy - r1 * math.sin(ang)),
            )

        # внутренний диск с лёгким градиентом
        inner_r = rr - stroke / 2.0 - 5.0
        ig = QRadialGradient(center, inner_r)
        ig.setColorAt(0.0, QColor(RING_IN_A))
        ig.setColorAt(0.75, QColor(RING_IN_B))
        ig.setColorAt(1.0, QColor(RING_IN_C))
        p.setPen(QPen(_with_alpha(RING_IN_BORDER, 34), 1.0))
        p.setBrush(QBrush(ig))
        p.drawEllipse(center, inner_r, inner_r)

        # фоновая дорожка
        track = QPen(QColor(TRACK), stroke)
        track.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(track)
        p.drawArc(rect, 0, 360 * 16)

        def conic(start_deg: float, colors: list[tuple[float, str]]) -> QConicalGradient:
            g = QConicalGradient(center, start_deg)
            for pos, col in colors:
                g.setColorAt(pos, QColor(col))
            return g

        if self.state == "ready":
            # зелёная пульсирующая дуга
            alpha = int(60 + 60 * (0.5 + 0.5 * math.sin(self._pulse * 2 * math.pi)))
            glow = QPen(QColor(74, 222, 128, alpha), stroke + 10.0)
            glow.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(glow)
            p.drawArc(rect, 0, 360 * 16)
            main = QPen(QColor(GREEN), stroke)
            main.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(main)
            p.drawArc(rect, 0, 360 * 16)
            # бегущий блик
            shine = conic(-self._pulse * 360.0, [
                (0.0, "#4ade80"), (0.12, "#eafff2"), (0.26, "#4ade80"), (1.0, "#4ade80"),
            ])
            spen = QPen(QBrush(shine), stroke)
            spen.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(spen)
            p.drawArc(rect, 0, 360 * 16)
        elif self.state == "claiming":
            # вращающаяся дуга
            grad = conic(-self._pulse * 360.0, [
                (0.0, RING_1), (0.35, RING_5), (0.6, RING_6), (1.0, RING_1),
            ])
            main = QPen(QBrush(grad), stroke)
            main.setCapStyle(Qt.PenCapStyle.RoundCap)
            p.setPen(main)
            start = int(self._pulse * 360.0 * 16)
            p.drawArc(rect, -start, 110 * 16)
        elif self.state in ("login", "unknown"):
            pass  # нет данных о таймере — только фоновая дорожка, без дуги прогресса
        else:
            frac = max(0.0, min(1.0, self.left / self.total if self.total else 0.0))
            if frac > 0.0006:
                span = int(frac * 360 * 16)
                # мягкое свечение под дугой
                glow = QPen(_with_alpha(BLOB1, 52), stroke + 10.0)
                glow.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(glow)
                p.drawArc(rect, 90 * 16, -span)
                grad = conic(-self._pulse * 360.0 * 0.6, [
                    (0.0, RING_1), (0.18, RING_2), (0.36, RING_3),
                    (0.52, RING_4), (0.70, RING_5), (0.86, RING_6), (1.0, RING_1),
                ])
                pen = QPen(QBrush(grad), stroke)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawArc(rect, 90 * 16, -span)
                # светящаяся точка на конце дуги
                pt = self._point(rect, 90.0 - frac * 360.0)
                rg = QRadialGradient(pt, stroke * 1.7)
                rg.setColorAt(0.0, QColor(245, 236, 255, 220))
                rg.setColorAt(0.4, _with_alpha(RING_2, 120))
                rg.setColorAt(1.0, _with_alpha(RING_2, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(rg))
                p.drawEllipse(pt, stroke * 1.7, stroke * 1.7)
                p.setBrush(QColor("#ffffff"))
                p.drawEllipse(pt, 3.4, 3.4)

        # центральный текст
        if self.state == "ready":
            big, cap, cap_color = "Готово!", "КАРТОЧКА ДОСТУПНА", GREEN
        elif self.state == "claiming":
            big, cap, cap_color = "Забираю…", "ПОДОЖДИ СЕКУНДУ", MUTED
        elif self.state == "done":
            big, cap, cap_color = "0:00:00", "МОЖНО ЗАБИРАТЬ", GREEN
        elif self.state == "login":
            big, cap, cap_color = "Вход", "НУЖЕН ВХОД", ROSE
        elif self.state == "unknown":
            big, cap, cap_color = "…", "ЖДУ ДАННЫЕ", MUTED
        else:
            big, cap, cap_color = fmt_hms(self.left), "СЛЕДУЮЩАЯ КАРТОЧКА", MUTED

        f = QFont(DIGITS if self.state in ("wait", "done") else FONT)
        f.setPixelSize(33 if len(big) <= 8 else 24)
        f.setWeight(QFont.Weight.Bold)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 0.4 if self.state in ("wait", "done") else 0.0)
        tpath = QPainterPath()
        tpath.addText(0, 0, f, big)
        br = tpath.boundingRect()
        target = QRectF(0, cy - 29, w, 40)
        tpath.translate(target.center().x() - br.center().x(), target.center().y() - br.center().y())

        # тень под цифрами
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(5, 3, 14, 140))
        p.save()
        p.translate(0, 3)
        p.drawPath(tpath)
        p.restore()

        # мягкое свечение-ореол за текстом
        halo = QRadialGradient(QPointF(cx, target.center().y()), 100, QPointF(cx, target.center().y()))
        hc = QColor(74, 222, 128) if self.state in ("ready", "done") else QColor(BLOB1)
        halo.setColorAt(0.0, QColor(hc.red(), hc.green(), hc.blue(), 46))
        halo.setColorAt(1.0, QColor(hc.red(), hc.green(), hc.blue(), 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(halo))
        p.drawEllipse(QPointF(cx, target.center().y()), 100, 62)

        # градиентная заливка
        tg = QLinearGradient(0, target.top(), 0, target.bottom())
        if self.state in ("ready", "done"):
            tg.setColorAt(0.0, QColor("#f2fff7"))
            tg.setColorAt(0.5, QColor("#a8f5c6"))
            tg.setColorAt(1.0, QColor("#3fd679"))
        else:
            tg.setColorAt(0.0, QColor("#ffffff"))
            tg.setColorAt(0.5, QColor(RING_TXT_B))
            tg.setColorAt(1.0, QColor(RING_TXT_C))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(tg))
        p.drawPath(tpath)

        cap_font = QFont(FONT)
        cap_font.setPixelSize(8)
        cap_font.setWeight(QFont.Weight.DemiBold)
        cap_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.1)
        p.setFont(cap_font)
        p.setPen(QColor(cap_color))
        p.drawText(QRectF(0, cy + 15, w, 20), Qt.AlignmentFlag.AlignCenter, cap)


class Switch(QAbstractButton):
    """Современный тумблер."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setCheckable(True)
        self.setFixedSize(46, 26)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._pos = 0.0
        self._anim = QPropertyAnimation(self, b"knob", self)
        self._anim.setDuration(150)
        self._anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.toggled.connect(self._animate)

    def _get_knob(self) -> float:
        return self._pos

    def _set_knob(self, value: float) -> None:
        self._pos = float(value)
        self.update()

    knob = Property(float, _get_knob, _set_knob)

    def _animate(self, checked: bool) -> None:
        self._anim.stop()
        self._anim.setStartValue(self._pos)
        self._anim.setEndValue(1.0 if checked else 0.0)
        self._anim.start()

    def set_silent(self, value: bool) -> None:
        self.blockSignals(True)
        self.setChecked(bool(value))
        self.blockSignals(False)
        self._anim.stop()
        self._pos = 1.0 if value else 0.0
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        t = self._pos
        off = QColor(_mix(BG, ACCENT, 0.22))
        on = QColor(ACCENT)
        col = QColor(
            int(off.red() + (on.red() - off.red()) * t),
            int(off.green() + (on.green() - off.green()) * t),
            int(off.blue() + (on.blue() - off.blue()) * t),
        )
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        p.drawRoundedRect(QRectF(0, 0, w, h), h / 2, h / 2)
        if not self.isEnabled():
            p.setOpacity(0.45)
        knob_x = 3.0 + t * (w - 26.0)
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QRectF(knob_x, 3, 20, 20))


class ToggleRow(QWidget):
    toggled = Signal(bool)

    def __init__(self, title: str, subtitle: str = "", icon: str = "✦", tint: str | None = None,
                 parent=None) -> None:
        super().__init__(parent)
        self._last = False
        self.setFixedHeight(38)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(10)
        tile = QLabel(icon)
        tile.setFixedSize(26, 26)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setStyleSheet(
            f"background: {_rgba_css(BLOB1, 0.12)}; border: 1px solid {_rgba_css(DECOR, 0.22)};"
            f" border-radius: 9px; color: {tint or ACCENT_2}; font: 600 13px 'Segoe UI Symbol';"
        )
        lay.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        self.lbl = QLabel(title)
        self.lbl.setStyleSheet(f"color: {TEXT}; font: 600 12px '{FONT}'; background: transparent;")
        texts.addWidget(self.lbl)
        self.sub = QLabel(subtitle)
        self.sub.setStyleSheet(f"color: {MUTED}; font: 10px '{FONT}'; background: transparent;")
        self.sub.setVisible(bool(subtitle))
        texts.addWidget(self.sub)
        lay.addLayout(texts, 1)
        self.switch = Switch()
        self.switch.toggled.connect(self.toggled.emit)
        lay.addWidget(self.switch, 0, Qt.AlignmentFlag.AlignVCenter)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not self._last:
            p = QPainter(self)
            p.setPen(QPen(QColor(BORDER_SOFT), 1))
            y = self.height() - 0.5
            p.drawLine(QPointF(2, y), QPointF(self.width() - 2, y))

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if self.isEnabled() and self.rect().contains(event.position().toPoint()):
            self.switch.toggle()

    def set_value(self, value: bool) -> None:
        self.switch.set_silent(value)


class SwatchButton(QPushButton):
    """Круглый образец цветовой темы."""

    def __init__(self, key: str, parent=None) -> None:
        super().__init__(parent)
        self.key = key
        self._hover = False
        self.setFixedSize(32, 32)
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setToolTip(THEME_SEEDS[key]["title"])
        self.setStyleSheet("background: transparent; border: none;")

    def enterEvent(self, event) -> None:  # noqa: N802
        self._hover = True
        self.update()
        super().enterEvent(event)

    def leaveEvent(self, event) -> None:  # noqa: N802
        self._hover = False
        self.update()
        super().leaveEvent(event)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        s = THEME_SEEDS.get(self.key) or THEME_SEEDS["violet"]
        w = self.width()
        c = QRectF(5.5, 5.5, w - 11, w - 11)
        # кольцо выбора / наведения
        if self.isChecked():
            p.setPen(QPen(QColor(ACCENT_2 if self._hover else ACCENT), 2.0))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(1.5, 1.5, w - 3, w - 3))
        elif self._hover:
            p.setPen(QPen(QColor(ACCENT), 1.6))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(QRectF(1.5, 1.5, w - 3, w - 3))
        # сам образец: переход от тёмного акцента к светлому
        g = QLinearGradient(c.topLeft(), c.bottomRight())
        g.setColorAt(0.0, QColor(s["deep"]))
        g.setColorAt(0.55, QColor(s["tint"]))
        g.setColorAt(1.0, QColor(s["tint2"]))
        p.setPen(QPen(QColor(255, 255, 255, 70), 1.0))
        p.setBrush(QBrush(g))
        p.drawEllipse(c)
        if self.isChecked():
            pen = QPen(QColor(s["bg"]), 2.2)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            cx, cy = w / 2.0, w / 2.0
            path.moveTo(cx - 4.6, cy + 0.2)
            path.lineTo(cx - 1.4, cy + 3.4)
            path.lineTo(cx + 4.8, cy - 3.2)
            p.drawPath(path)


class ThemeRow(QWidget):
    """Строка выбора темы оформления в настройках."""

    picked = Signal(str)

    def __init__(self, current: str, parent=None) -> None:
        super().__init__(parent)
        if current not in THEME_SEEDS:
            current = "violet"
        self.setFixedHeight(56)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(2, 5, 2, 3)
        lay.setSpacing(4)
        cap = QLabel("ТЕМА ОФОРМЛЕНИЯ")
        cap.setStyleSheet(f"color: {MUTED}; font: 600 8px '{FONT}'; background: transparent;")
        lay.addWidget(cap)
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.buttons: dict[str, SwatchButton] = {}
        for key in THEME_ORDER:
            b = SwatchButton(key)
            b.setChecked(key == current)
            b.clicked.connect(lambda _=False, k=key: self._pick(k))
            self.buttons[key] = b
            row.addWidget(b)
        row.addStretch(1)
        self.name = QLabel(THEME_SEEDS[current]["title"])
        self.name.setStyleSheet(f"color: {TEXT_DIM}; font: 600 11px '{FONT}'; background: transparent;")
        row.addWidget(self.name)
        row.addSpacing(2)
        lay.addLayout(row)

    def _pick(self, key: str) -> None:
        if key == THEME:
            self.set_current(key)
            return
        self.picked.emit(key)

    def set_current(self, key: str) -> None:
        for k, b in self.buttons.items():
            b.setChecked(k == key)
        self.name.setText((THEME_SEEDS.get(key) or THEME_SEEDS["violet"])["title"])


class Chip(QWidget):
    """Мини-карточка набора: открыта или закрыта."""

    def __init__(self, number: int, parent=None) -> None:
        super().__init__(parent)
        self.number = number
        self.opened = False
        self.setFixedSize(28, 32)

    def set_opened(self, opened: bool) -> None:
        if opened != self.opened:
            self.opened = opened
            self.update()

    @staticmethod
    def _sparkle(p: QPainter, cx: float, cy: float, size: float, color: QColor) -> None:
        sp = QPainterPath()
        sp.moveTo(cx, cy - size)
        sp.quadTo(cx + size * 0.2, cy - size * 0.2, cx + size, cy)
        sp.quadTo(cx + size * 0.2, cy + size * 0.2, cx, cy + size)
        sp.quadTo(cx - size * 0.2, cy + size * 0.2, cx - size, cy)
        sp.quadTo(cx - size * 0.2, cy - size * 0.2, cx, cy - size)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(color)
        p.drawPath(sp)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, 27, 35)
        if self.opened:
            # мягкое свечение позади
            glow = QRadialGradient(QPointF(14, 18), 24)
            glow.setColorAt(0.0, _with_alpha(BLOB1, 120))
            glow.setColorAt(1.0, _with_alpha(BLOB1, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(glow))
            p.drawEllipse(QPointF(14, 18), 24, 24)
            grad = QLinearGradient(r.topLeft(), r.bottomRight())
            grad.setColorAt(0.0, QColor(CHIP_ON_A))
            grad.setColorAt(0.55, QColor(CHIP_ON_B))
            grad.setColorAt(1.0, QColor(CHIP_ON_C))
            p.setPen(QPen(QColor(CHIP_ON_BORDER), 1.0))
            p.setBrush(QBrush(grad))
            p.drawRoundedRect(r, 7, 7)
            # верхний блик
            hl = QLinearGradient(0, 0, 0, 18)
            hl.setColorAt(0.0, QColor(255, 255, 255, 70))
            hl.setColorAt(1.0, QColor(255, 255, 255, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(hl))
            p.drawRoundedRect(QRectF(3, 3, 22, 14), 5, 5)
            # галочка
            pen = QPen(QColor("#ffffff"), 2.3)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.BrushStyle.NoBrush)
            path = QPainterPath()
            path.moveTo(8.2, 18.4)
            path.lineTo(12.4, 22.6)
            path.lineTo(20.2, 13.6)
            p.drawPath(path)
        else:
            p.setPen(QPen(QColor(CHIP_OFF_BORDER), 1.2))
            grad = QLinearGradient(r.topLeft(), r.bottomRight())
            grad.setColorAt(0.0, QColor(CHIP_OFF_A))
            grad.setColorAt(1.0, QColor(CHIP_OFF_B))
            p.setBrush(QBrush(grad))
            p.drawRoundedRect(r, 7, 7)
            self._sparkle(p, 14, 15, 5.5, _with_alpha(MUTED, 150))
            f = QFont(FONT)
            f.setPixelSize(9)
            f.setWeight(QFont.Weight.DemiBold)
            p.setFont(f)
            p.setPen(QColor(FAINT))
            p.drawText(QRectF(0, 23, 28, 10), Qt.AlignmentFlag.AlignCenter, str(self.number))


class WeekStrip(QWidget):
    """Полоска недели Пн–Вс: заработанные дни подсвечены, сегодняшний обведён кольцом."""

    NAMES = ("Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс")

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(30)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self._days: set = set()
        self._today_got = False
        self.setToolTip("Дни недели, в которые бонус уже получен")

    def set_history(self, history: list, today_got: bool = False) -> None:
        days = set()
        for item in history or []:
            ts = item.get("ts")
            if not ts:
                continue
            try:
                days.add(datetime.fromtimestamp(float(ts)).date())
            except Exception:
                pass
        if today_got:
            days.add(datetime.now().date())
        if days != self._days or today_got != self._today_got:
            self._days = days
            self._today_got = today_got
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        if w < 60:
            return
        today = datetime.now().date()
        monday = today - timedelta(days=today.weekday())
        step = w / 7.0
        cy = 8.0
        x0 = step * 0.5
        x1 = step * 6.5
        # базовая линия недели
        p.setPen(QPen(QColor(BORDER), 1.4))
        p.drawLine(QPointF(x0, cy), QPointF(x1, cy))
        # отрезки между полученными днями
        for i in range(6):
            d1 = monday + timedelta(days=i)
            d2 = monday + timedelta(days=i + 1)
            if d1 in self._days and d2 in self._days:
                pen = QPen(_with_alpha(ACCENT_2, 170), 2.0)
                pen.setCapStyle(Qt.PenCapStyle.RoundCap)
                p.setPen(pen)
                p.drawLine(QPointF(step * (i + 0.5), cy), QPointF(step * (i + 1.5), cy))
        font = QFont(FONT, 7)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        for i in range(7):
            day = monday + timedelta(days=i)
            cx = step * (i + 0.5)
            got = day in self._days
            future = day > today
            r = 5.0
            if got:
                rg = QRadialGradient(QPointF(cx, cy), 11.0)
                rg.setColorAt(0.0, _with_alpha(ACCENT_2, 120))
                rg.setColorAt(1.0, _with_alpha(ACCENT_2, 0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QBrush(rg))
                p.drawEllipse(QPointF(cx, cy), 11.0, 11.0)
                p.setBrush(QColor(ACCENT_2))
                p.drawEllipse(QPointF(cx, cy), r, r)
                p.setBrush(QColor("#ffffff"))
                p.drawEllipse(QPointF(cx, cy), 1.8, 1.8)
            elif future:
                p.setPen(QPen(_with_alpha(MUTED, 120), 1.3))
                p.setBrush(_with_alpha(MUTED, 22))
                p.drawEllipse(QPointF(cx, cy), r, r)
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(_with_alpha(MUTED, 95))
                p.drawEllipse(QPointF(cx, cy), r, r)
            if day == today:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(QColor(ACCENT_3 if got else ACCENT), 1.5))
                p.drawEllipse(QPointF(cx, cy), r + 3.0, r + 3.0)
            label = self.NAMES[i]
            if got:
                color = TEXT
            elif day == today:
                color = ACCENT_3
            elif future:
                color = FAINT
            else:
                color = MUTED
            p.setPen(QColor(color))
            p.drawText(QRectF(cx - step * 0.5, h - 12.0, step, 11.0), int(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter), label)


class HistoryRow(QWidget):
    """Строка истории внутри общей карточки; разделитель рисуется снизу."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedHeight(40)
        self.setStyleSheet("background: transparent;")
        self._last = False
        self._hot = False
        lay = QHBoxLayout(self)
        lay.setContentsMargins(12, 0, 14, 0)
        lay.setSpacing(10)
        self.tile = QLabel("₽")
        self.tile.setFixedSize(26, 26)
        self.tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # текст награды приходит с сервера — только как обычный текст, без rich text/HTML
        self.text = QLabel("")
        self.text.setTextFormat(Qt.TextFormat.PlainText)
        self.text.setStyleSheet(f"color: {TEXT}; font: 600 12px '{FONT}'; background: transparent;")
        self.badge = QLabel("")
        self.badge.setTextFormat(Qt.TextFormat.PlainText)
        self.badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.badge.setFixedHeight(18)
        self.badge.setStyleSheet("background: transparent;")
        self.when = QLabel("")
        self.when.setTextFormat(Qt.TextFormat.PlainText)
        self.when.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.when.setStyleSheet(f"color: {MUTED}; font: 11px '{FONT}'; background: transparent;")
        lay.addWidget(self.tile)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.badge)
        lay.addWidget(self.when)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        if self._hot:
            # подсветка самой свежей награды: мягкий градиент и цветная полоска слева
            g = QLinearGradient(0, 0, self.width(), 0)
            g.setColorAt(0.0, _with_alpha(BLOB1, 40))
            g.setColorAt(0.55, _with_alpha(BLOB1, 10))
            g.setColorAt(1.0, _with_alpha(BLOB1, 0))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QBrush(g))
            p.drawRoundedRect(QRectF(4, 3, self.width() - 8, self.height() - 6), 10, 10)
            bar = QLinearGradient(0, 6, 0, self.height() - 6)
            bar.setColorAt(0.0, QColor(HOT_A))
            bar.setColorAt(1.0, QColor(HOT_B))
            p.setBrush(QBrush(bar))
            p.drawRoundedRect(QRectF(0, 12, 3, self.height() - 24), 1.5, 1.5)
        if not self._last:
            p.setPen(QPen(QColor(BORDER_SOFT), 1))
            y = self.height() - 0.5
            p.drawLine(QPointF(14, y), QPointF(self.width() - 14, y))
        p.end()
        super().paintEvent(event)

    def set_data(self, when: str, text: str, rarity: str, last: bool = False,
                 hot: bool = False) -> None:
        self._last = last
        self._hot = hot
        self.when.setText(when)
        self.text.setText(text)
        dot = RARITY_COLORS.get(rarity, "#a8a4bd")
        if rarity == "common":
            dot = ACCENT_2
        glyph = "₽" if "Баланс" in text else "✦"
        self.tile.setText(glyph)
        self.tile.setStyleSheet(
            f"background: rgba(255,255,255,0.05); border: 1px solid rgba(255,255,255,0.10);"
            f" border-radius: 9px; color: {dot}; font: 700 12px 'Segoe UI Symbol';"
        )
        label = RARITY_RU.get(rarity, "")
        if rarity and rarity != "common":
            self.badge.setText(label.upper())
            self.badge.setStyleSheet(
                f"color: {dot}; background: {CARD_2}; border-radius: 6px;"
                f" padding: 0 7px; font: 700 8px '{FONT}';"
            )
            self.badge.setVisible(True)
        else:
            self.badge.setVisible(False)
        self.update()


class TitleBar(QFrame):
    def __init__(self, window: "MainWindow") -> None:
        super().__init__(window)
        self.win = window
        self._drag_offset: QPoint | None = None
        self.setFixedHeight(42)
        self.setStyleSheet("background: transparent;")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 0, 0)
        lay.setSpacing(8)

        logo = QLabel()
        logo.setPixmap(QPixmap(ICON_PNG).scaled(24, 24, Qt.AspectRatioMode.KeepAspectRatio,
                                                 Qt.TransformationMode.SmoothTransformation))
        logo.setStyleSheet("background: transparent;")
        lay.addWidget(logo)
        name = QLabel("Pulse")
        name.setStyleSheet(f"color: {TEXT}; font: 700 14px '{FONT}'; background: transparent;")
        lay.addWidget(name)
        sep = QLabel("·")
        sep.setStyleSheet(f"color: {FAINT}; font: 14px '{FONT}'; background: transparent;")
        lay.addWidget(sep)
        sub = QLabel("Ежедневный бонус")
        sub.setStyleSheet(f"color: {MUTED}; font: 11px '{FONT}'; background: transparent;")
        lay.addWidget(sub)
        if is_holiday_season():
            snow = QLabel("❄")
            snow.setToolTip("С Новым годом!")
            snow.setStyleSheet("color: #cfe0ff; font: 13px 'Segoe UI Symbol'; background: transparent;")
            lay.addWidget(snow)
        lay.addStretch(1)

        self.btn_compact = self._btn("⤡", "titlebtn", "Компактный режим (Ctrl+M)", "Segoe UI Symbol", 13)
        self.btn_gear = self._btn("⚙", "titlebtn", "Настройки", "Segoe UI Symbol", 14)
        self.btn_min = self._btn("—", "titlebtn", "Свернуть", FONT, 16)
        self.btn_close = self._btn("✕", "closebtn", "Свернуть в трей", FONT, 11)
        for b in (self.btn_compact, self.btn_gear, self.btn_min, self.btn_close):
            lay.addWidget(b)
        self.btn_gear.setCheckable(True)

    def _btn(self, text: str, kind: str, tip: str, family: str, size: int) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName(kind)
        b.setFixedSize(30, 30)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hover = "background: #3a1c2a; color: #ffb3c0;" if kind == "closebtn" else f"background: {MENU_HOVER}; color: #ffffff;"
        b.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 9px; color: {MUTED};"
            f" font: {size}px '{family}'; padding: 0; }}"
            f"QPushButton:hover {{ {hover} }}"
            + (f"QPushButton:checked {{ background: {_mix(BG, ACCENT, 0.28)}; color: #ffffff; }}" if kind == "titlebtn" else "")
        )
        return b

    # перетаскивание окна
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.win.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.win.move(event.globalPosition().toPoint() - self._drag_offset)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._drag_offset = None


class StatusPill(QFrame):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("pill")
        self._kind = "wait"
        self._pulse = 0.0
        lay = QHBoxLayout(self)
        lay.setContentsMargins(13, 6, 14, 6)
        lay.setSpacing(8)
        self.dot = QLabel()
        self.dot.setFixedSize(7, 7)
        self.dot.setStyleSheet(f"background: {MUTED}; border-radius: 3px;")
        self.label = QLabel("Загрузка…")
        self.label.setTextFormat(Qt.TextFormat.PlainText)  # сюда попадает claim_error с сайта
        self.label.setStyleSheet(f"color: {TEXT_DIM}; font: 11px '{FONT}'; background: transparent;")
        lay.addWidget(self.dot)
        lay.addWidget(self.label)
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(60)
        self.set_kind("wait")

    def _tick(self) -> None:
        if self._kind not in ("ready", "claim", "ok") or not self.isVisible():
            return
        self._pulse = (self._pulse + 0.045) % 1.0
        self._paint_dot()

    def _paint_dot(self) -> None:
        colors = {"ok": GREEN, "ready": GREEN, "accent": ACCENT_2, "claim": ACCENT_2,
                  "err": ROSE, "warn": AMBER, "wait": MUTED}
        col = QColor(colors.get(self._kind, MUTED))
        if self._kind in ("ready", "claim", "ok"):
            # пульсация: точка разгорается и гаснет
            k = 0.5 + 0.5 * math.sin(self._pulse * 2 * math.pi)
            col.setAlpha(int(150 + 105 * k))
        self.dot.setStyleSheet(f"background: rgba({col.red()},{col.green()},{col.blue()},{col.alpha()}); border-radius: 3px;")

    def set_kind(self, kind: str) -> None:
        colors = {"ok": GREEN, "ready": GREEN, "accent": ACCENT_2, "claim": ACCENT_2,
                  "err": ROSE, "warn": AMBER, "wait": MUTED}
        self._kind = kind
        self._paint_dot()
        border = {"ok": "#1f4a35", "ready": "#245a3d", "accent": PILL_ACCENT_BORDER, "claim": PILL_ACCENT_BORDER,
                  "err": "#5a2230", "warn": "#5a4a1a", "wait": PILL_WAIT_BORDER}.get(kind, PILL_WAIT_BORDER)
        bg = {"ok": "#12261f", "ready": "#132a20", "accent": PILL_ACCENT_BG, "claim": PILL_ACCENT_BG,
              "err": "#2a1620", "warn": "#2a2312", "wait": PILL_WAIT_BG}.get(kind, PILL_WAIT_BG)
        text = {"ok": "#c9f5da", "ready": "#c9f5da", "accent": PILL_ACCENT_TEXT, "claim": PILL_ACCENT_TEXT,
                "err": "#ffd4da", "warn": "#ffe9b0", "wait": TEXT_DIM}.get(kind, TEXT_DIM)
        self.setStyleSheet(
            f"QFrame#pill {{ background: {bg}; border: 1px solid {border}; border-radius: 14px; }}"
        )
        self.label.setStyleSheet(f"color: {text}; font: 11px '{FONT}'; background: transparent;")

    def set_text(self, text: str, kind: str) -> None:
        self.label.setText(text)
        self.set_kind(kind)


class ShimmerButton(QPushButton):
    """Главная кнопка с бегущим бликом, пока она активна."""

    def __init__(self, text: str = "", parent=None) -> None:
        super().__init__(text, parent)
        self._phase = 0.0
        self._shimmer = False
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._tick)
        self._timer.start(40)

    def set_shimmer(self, on: bool) -> None:
        if on != self._shimmer:
            self._shimmer = on
            self.update()

    def _tick(self) -> None:
        if self._shimmer and self.isEnabled() and self.isVisible():
            self._phase = (self._phase + 0.014) % 1.0
            self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        super().paintEvent(event)
        if not (self._shimmer and self.isEnabled()) or self.width() < 40:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        path = QPainterPath()
        r = QRectF(1, 1, self.width() - 2, self.height() - 2)
        path.addRoundedRect(r, 13, 13)
        p.setClipPath(path)
        # узкая диагональная полоса света, пробегающая по кнопке
        band = self.width() * 0.32
        x = -band + (self.width() + band * 2) * self._phase
        g = QLinearGradient(x, 0, x + band, 0)
        g.setColorAt(0.0, QColor(255, 255, 255, 0))
        g.setColorAt(0.5, QColor(255, 255, 255, 64))
        g.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QBrush(g))
        skew = self.height() * 0.6
        poly = QPainterPath()
        poly.moveTo(x + skew, 0)
        poly.lineTo(x + band + skew, 0)
        poly.lineTo(x + band, self.height())
        poly.lineTo(x, self.height())
        poly.closeSubpath()
        p.setClipPath(path.intersected(poly))
        p.drawRect(self.rect())


class PlanTile(QWidget):
    """Плитка тарифа: название, цена, примечание."""

    def __init__(self, title: str, price: str, note: str, featured: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.title = title
        self.price = price
        self.note = note
        self.featured = featured
        self.setFixedHeight(52)
        self.setMinimumWidth(104)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        r = QRectF(0.6, 0.6, w - 1.2, h - 1.2)
        g = QLinearGradient(0, 0, w, h)
        if self.featured:
            g.setColorAt(0.0, QColor(FEAT_A))
            g.setColorAt(0.55, QColor(FEAT_B))
            g.setColorAt(1.0, QColor(FEAT_C))
            border = QColor(FEAT_BORDER)
            title_col = QColor(RING_TXT_B)
            price_col = QColor("#ffffff")
            note_col = QColor(255, 255, 255, 200)
        else:
            g.setColorAt(0.0, QColor(CARD_A))
            g.setColorAt(1.0, QColor(CARD_C))
            border = QColor(CARD_BORDER_B)
            title_col = QColor(MUTED)
            price_col = QColor(TEXT)
            note_col = QColor(MUTED)
        p.setPen(QPen(border, 1.0))
        p.setBrush(QBrush(g))
        p.drawRoundedRect(r, 12, 12)

        x = 11.0
        f = QFont(FONT)
        f.setPixelSize(7)
        f.setWeight(QFont.Weight.DemiBold)
        f.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.1)
        p.setFont(f)
        p.setPen(title_col)
        p.drawText(QRectF(x, 5, w - x * 2, 11), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self.title.upper())

        f2 = QFont(DIGITS)
        f2.setPixelSize(16)
        f2.setWeight(QFont.Weight.Bold)
        p.setFont(f2)
        p.setPen(price_col)
        p.drawText(QRectF(x, 15, w - x * 2, 20), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self.price)

        f3 = QFont(FONT)
        f3.setPixelSize(8)
        p.setFont(f3)
        p.setPen(note_col)
        p.drawText(QRectF(x, 35, w - x * 2, 12), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                   self.note)


class GlassCard(QFrame):
    """Карточка со «стеклянной» заливкой: градиент, верхний блик, градиентная рамка."""

    def __init__(self, radius: int = 14, glow: str | None = None, parent=None) -> None:
        super().__init__(parent)
        self._radius = radius
        self._glow = glow
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        w, h = self.width(), self.height()
        r = QRectF(0.75, 0.75, w - 1.5, h - 1.5)
        path = QPainterPath()
        path.addRoundedRect(r, self._radius, self._radius)
        p.setClipPath(path)
        g = QLinearGradient(0, 0, w, h)
        g.setColorAt(0.0, QColor(CARD_A))
        g.setColorAt(0.5, QColor(CARD_B))
        g.setColorAt(1.0, QColor(CARD_C))
        p.fillRect(self.rect(), g)
        hl = QLinearGradient(0, 0, 0, 40)
        hl.setColorAt(0.0, QColor(255, 255, 255, 22))
        hl.setColorAt(1.0, QColor(255, 255, 255, 0))
        p.fillRect(QRectF(0, 0, w, 40), hl)
        if self._glow:
            col = QColor(self._glow)
            rg = QRadialGradient(QPointF(w * 0.12, h * 0.15), w * 0.9)
            rg.setColorAt(0.0, QColor(col.red(), col.green(), col.blue(), 54))
            rg.setColorAt(1.0, QColor(col.red(), col.green(), col.blue(), 0))
            p.fillRect(self.rect(), rg)
        p.setClipping(False)
        border = QLinearGradient(0, 0, w, h)
        border.setColorAt(0.0, QColor(CARD_BORDER_A))
        border.setColorAt(0.5, QColor(CARD_BORDER_B))
        border.setColorAt(1.0, QColor(CARD_BORDER_C))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(border), 1.1))
        p.drawRoundedRect(r, self._radius, self._radius)


MINI_W = 204
MINI_RING_SIZE = 150


class MiniPanel(Backdrop):
    """Компактный режим: только кольцо с отсчётом, строка статуса и кнопка получения.

    Клик по панели (кроме кнопок) разворачивает окно, перетаскивание — двигает его.
    """

    expand_requested = Signal()
    hide_requested = Signal()

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setFixedWidth(MINI_W)
        self._press_global: QPoint | None = None
        self._press_win: QPoint | None = None
        self._dragged = False

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 8, 10, 10)
        lay.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(2, 0, 0, 0)
        top.setSpacing(6)
        logo = QLabel()
        if os.path.exists(ICON_PNG):
            logo.setPixmap(QPixmap(ICON_PNG).scaled(18, 18, Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
        logo.setStyleSheet("background: transparent;")
        top.addWidget(logo)
        cap = QLabel("PULSE BONUS")
        cap.setStyleSheet(f"color: {MUTED}; font: 600 8px '{FONT}'; background: transparent;")
        top.addWidget(cap)
        top.addStretch(1)
        self.btn_expand = self._btn("⤢", "Развернуть окно (Ctrl+M)", "Segoe UI Symbol", 12, "titlebtn")
        self.btn_expand.clicked.connect(self.expand_requested.emit)
        self.btn_hide = self._btn("✕", "Свернуть в трей", FONT, 10, "closebtn")
        self.btn_hide.clicked.connect(self.hide_requested.emit)
        top.addWidget(self.btn_expand)
        top.addWidget(self.btn_hide)
        lay.addLayout(top)

        lay.addSpacing(4)
        self.ring = Ring(size=MINI_RING_SIZE)
        lay.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignHCenter)
        lay.addSpacing(4)

        self.status = QLabel("…")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setStyleSheet(f"color: {TEXT_DIM}; font: 10px '{FONT}'; background: transparent;")
        lay.addWidget(self.status)
        lay.addSpacing(8)

        self.btn_claim = QPushButton("Забрать бонус")
        self.btn_claim.setObjectName("primary")
        self.btn_claim.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_claim.setMinimumHeight(34)
        self.btn_claim.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_claim.hide()
        lay.addWidget(self.btn_claim)

        self.setToolTip("Клик — развернуть окно · перетаскивание — переместить")

    def _btn(self, text: str, tip: str, family: str, size: int, kind: str) -> QPushButton:
        b = QPushButton(text)
        b.setObjectName(kind)
        b.setFixedSize(24, 24)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hover = "background: #3a1c2a; color: #ffb3c0;" if kind == "closebtn" else f"background: {MENU_HOVER}; color: #ffffff;"
        b.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 7px; color: {MUTED};"
            f" font: {size}px '{family}'; padding: 0; }}"
            f"QPushButton:hover {{ {hover} }}"
        )
        return b

    # клик — развернуть, перетаскивание — переместить (считаем по глобальным координатам,
    # чтобы не зависеть от того, какой дочерний виджет принял нажатие)
    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            win = self.window()
            self._press_global = event.globalPosition().toPoint()
            self._press_win = win.pos()
            self._dragged = False
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._press_global is not None and event.buttons() & Qt.MouseButton.LeftButton:
            delta = event.globalPosition().toPoint() - self._press_global
            if not self._dragged and abs(delta.x()) + abs(delta.y()) > 4:
                self._dragged = True
            if self._dragged and self._press_win is not None:
                self.window().move(self._press_win + delta)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self._press_global is not None:
            dragged = self._dragged
            self._press_global = None
            self._press_win = None
            self._dragged = False
            if not dragged:
                self.expand_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)


class DragFrame(QFrame):
    """Панель, за которую можно тащить безрамочное окно."""

    def __init__(self, window: QWidget, parent=None) -> None:
        super().__init__(parent)
        self._win = window
        self._off: QPoint | None = None

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self._off = event.globalPosition().toPoint() - self._win.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event) -> None:  # noqa: N802
        if self._off is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self._win.move(event.globalPosition().toPoint() - self._off)
            event.accept()

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        self._off = None


WEB_SCHEMES = ("http", "https")

# Домен приложения и его поддомены: только их пускаем в основное окно и во внешний браузер.
ALLOWED_DOMAIN = "pulsevisuals.pro"


def _host_allowed(url) -> bool:
    """True, если хост URL — pulsevisuals.pro или его поддомен (*.pulsevisuals.pro)."""
    try:
        qurl = url if isinstance(url, QUrl) else QUrl(str(url or ""))
        host = (qurl.host() or "").strip().lower().rstrip(".")
    except Exception:
        return False
    if not host:
        return False
    return host == ALLOWED_DOMAIN or host.endswith("." + ALLOWED_DOMAIN)


class WebRequestGuard(QWebEngineUrlRequestInterceptor):
    """Пропускает только http(s) и безопасные встроенные схемы.

    Режет file:, qrc:, ftp:, chrome:, devtools: и прочее, чем чужой сайт мог бы
    попытаться прочитать локальные файлы приложения/диска.
    """

    ALLOWED = {"http", "https", "ws", "wss", "data", "blob", "about"}

    def interceptRequest(self, info) -> None:  # noqa: N802
        try:
            scheme = (info.requestUrl().scheme() or "").lower()
            if scheme not in self.ALLOWED:
                info.block(True)
        except Exception:
            try:
                info.block(True)
            except Exception:
                pass


def harden_web_settings(settings: QWebEngineSettings) -> None:
    """Выключает всё, что сайту во встроенном браузере не нужно и бывает опасным."""
    wa = QWebEngineSettings.WebAttribute
    for attr in (
        wa.JavascriptCanOpenWindows,          # всплывающие окна
        wa.JavascriptCanAccessClipboard,      # чтение буфера обмена
        wa.JavascriptCanPaste,                # вставка в поле без спроса
        wa.LocalContentCanAccessRemoteUrls,   # локальный контент → интернет
        wa.LocalContentCanAccessFileUrls,     # локальный контент → файлы
        wa.AllowRunningInsecureContent,       # http внутри https
        wa.AllowGeolocationOnInsecureOrigins,
        wa.HyperlinkAuditingEnabled,          # «звонки» по ссылкам
        wa.PluginsEnabled,
        wa.PdfViewerEnabled,
        wa.ScreenCaptureEnabled,
        wa.AllowWindowActivationFromJavaScript,
        wa.NavigateOnDropEnabled,
        wa.FullScreenSupportEnabled,          # сайт не развернётся на весь экран
    ):
        try:
            settings.setAttribute(attr, False)
        except Exception:
            pass
    # автозаполнение/сохранение паролей: в разных сборках Qt атрибут называется по-разному или отсутствует
    for name in ("AutofillEnabled",):
        attr = getattr(wa, name, None)
        if attr is not None:
            try:
                settings.setAttribute(attr, False)
            except Exception:
                pass
    # WebRTC не должен раскрывать локальные IP-адреса
    try:
        settings.setAttribute(wa.WebRTCPublicInterfacesOnly, True)
    except Exception:
        pass


class WebPage(QWebEnginePage):
    """Страница с ограничениями: только http(s), без попапов и опасных разрешений."""

    def __init__(self, profile: QWebEngineProfile, parent=None) -> None:
        super().__init__(profile, parent)
        # камера, микрофон, геолокация, уведомления, захват экрана, буфер, шрифты — всегда отказ
        self.featurePermissionRequested.connect(self._deny_feature)
        try:
            self.permissionRequested.connect(self._deny_permission)
        except Exception:
            pass

    def _deny_feature(self, origin: QUrl, feature) -> None:  # noqa: N802
        try:
            self.setFeaturePermission(
                origin, feature, QWebEnginePage.PermissionPolicy.PermissionDeniedByUser
            )
        except Exception:
            pass

    def _deny_permission(self, permission) -> None:  # noqa: N802
        try:
            permission.deny()
        except Exception:
            pass

    def createWindow(self, _type):  # noqa: N802
        # target=_blank и вкладки открываем в этом же виде; отдельные окна и JS-попапы — нет
        if _type in (
            QWebEnginePage.WebWindowType.WebBrowserTab,
            QWebEnginePage.WebWindowType.WebBrowserBackgroundTab,
        ):
            return self
        return None

    def acceptNavigationRequest(self, url: QUrl, navigation_type, is_main_frame: bool) -> bool:  # noqa: N802
        try:
            scheme = (url.scheme() or "").lower()
            if is_main_frame:
                # основное окно — только https на pulsevisuals.pro (и поддоменах)
                # либо about:blank для пустой страницы; http и чужие хосты блокируем
                if scheme == "about":
                    return url.toString() == "about:blank"
                return scheme == "https" and _host_allowed(url)
            # подкадры: только https и безопасные встроенные data/blob/about, без http/file:/qrc:
            return scheme == "https" or scheme in ("data", "blob", "about")
        except Exception:
            return False


class BrowserPage(QFrame):
    """Встроенный браузер: панель навигации, адрес и веб-страница pulsevisuals.pro."""

    closed = Signal()

    def __init__(self, window: QWidget, parent=None) -> None:
        super().__init__(parent)
        self._win = window
        self._url = ""
        self._loading = False
        self.view: QWebEngineView | None = None
        self.profile: QWebEngineProfile | None = None
        self._guard: WebRequestGuard | None = None
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(1, 1, 1, 1)
        self._lay.setSpacing(0)

        self.bar = DragFrame(window)
        self.bar.setObjectName("webbar")
        self.bar.setFixedHeight(46)
        self.bar.setStyleSheet(f"QFrame#webbar {{ background: {PANEL}; border: none; }}")
        bl = QHBoxLayout(self.bar)
        bl.setContentsMargins(10, 6, 8, 6)
        bl.setSpacing(6)

        self.btn_back = self._btn("‹", "Назад (Alt+←)")
        self.btn_fwd = self._btn("›", "Вперёд (Alt+→)")
        self.btn_reload = self._btn("↻", "Обновить (F5)")
        self.btn_home = self._btn("⌂", "На главную: pulsevisuals.pro/cases")
        bl.addWidget(self.btn_back)
        bl.addWidget(self.btn_fwd)
        bl.addWidget(self.btn_reload)
        bl.addWidget(self.btn_home)

        addr = QFrame()
        addr.setObjectName("addr")
        addr.setFixedHeight(30)
        addr.setStyleSheet(
            f"QFrame#addr {{ background: {ADDR_BG}; border: 1px solid {BORDER}; border-radius: 10px; }}"
        )
        al = QHBoxLayout(addr)
        al.setContentsMargins(10, 0, 10, 0)
        al.setSpacing(6)
        self.dot = QLabel("●")
        self.dot.setStyleSheet(f"color: {GREEN}; font: 8px '{FONT}'; background: transparent;")
        self.addr_label = QLabel("pulsevisuals.pro")
        self.addr_label.setTextFormat(Qt.TextFormat.PlainText)  # URL/заголовок страницы — не разметка
        self.addr_label.setStyleSheet(f"color: {TEXT_DIM}; font: 11px '{FONT}'; background: transparent;")
        al.addWidget(self.dot)
        al.addWidget(self.addr_label, 1)
        bl.addWidget(addr, 1)

        self.btn_ext = self._btn("↗", "Открыть в системном браузере")
        self.btn_close = self._btn("✕", "Закрыть встроенный браузер", close=True)
        bl.addWidget(self.btn_ext)
        bl.addWidget(self.btn_close)
        self._lay.addWidget(self.bar)

        # тонкая полоска загрузки
        self.progress = QWidget()
        self.progress.setFixedHeight(2)
        self.progress.paintEvent = self._paint_progress  # type: ignore[method-assign]
        self.progress.hide()
        self._lay.addWidget(self.progress)
        self._progress = 0

        self.btn_back.clicked.connect(lambda: self.view and self.view.back())
        self.btn_fwd.clicked.connect(lambda: self.view and self.view.forward())
        self.btn_reload.clicked.connect(self._reload)
        self.btn_home.clicked.connect(lambda: self.open(URL))
        self.btn_ext.clicked.connect(self._open_external)
        self.btn_close.clicked.connect(self.closed.emit)
        self._zoom = 1.0
        self._error_box: QFrame | None = None
        self._install_shortcuts()

    def _install_shortcuts(self) -> None:
        """Горячие клавиши браузера: работают, пока фокус внутри встроенной страницы."""
        ctx = Qt.ShortcutContext.WidgetWithChildrenShortcut
        for seq, slot in (
            ("F5", self._reload),
            ("Ctrl+R", self._reload),
            ("Alt+Left", lambda: self.view and self.view.back()),
            ("Alt+Right", lambda: self.view and self.view.forward()),
            ("Ctrl+=", lambda: self._zoom_by(1)),
            ("Ctrl++", lambda: self._zoom_by(1)),
            ("Ctrl+-", lambda: self._zoom_by(-1)),
            ("Ctrl+0", lambda: self._zoom_by(0, reset=True)),
        ):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(ctx)
            sc.activated.connect(slot)

    def _zoom_by(self, step: int, reset: bool = False) -> None:
        if self.view is None:
            return
        self._zoom = 1.0 if reset else max(0.5, min(2.0, round(self._zoom + step * 0.1, 2)))
        self.view.setZoomFactor(self._zoom)

    def _btn(self, text: str, tip: str, close: bool = False) -> QPushButton:
        b = QPushButton(text)
        b.setFixedSize(30, 30)
        b.setCursor(Qt.CursorShape.PointingHandCursor)
        b.setToolTip(tip)
        b.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        hover = "background: #3a1c2a; color: #ffb3c0;" if close else f"background: {MENU_HOVER}; color: #ffffff;"
        b.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; border-radius: 9px; color: {MUTED};"
            f" font: 15px '{FONT}'; padding: 0; }}"
            f"QPushButton:hover {{ {hover} }}"
            f"QPushButton:disabled {{ color: {FAINT}; }}"
        )
        return b

    # ---------------------------------------------------------- создание вида
    def _create_view(self) -> None:
        os.makedirs(WEB_DIR, exist_ok=True)
        profile = QWebEngineProfile("PulseBonus", self)
        profile.setPersistentStoragePath(os.path.join(WEB_DIR, "storage"))
        profile.setCachePath(os.path.join(WEB_DIR, "cache"))
        profile.setPersistentCookiesPolicy(
            QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies
        )
        harden_web_settings(profile.settings())
        # скачивание файлов из встроенного браузера запрещено полностью
        try:
            profile.downloadRequested.connect(self._deny_download)
        except Exception:
            pass
        self._guard = WebRequestGuard(profile)
        profile.setUrlRequestInterceptor(self._guard)
        self.profile = profile
        page = WebPage(profile, self)
        view = QWebEngineView(self)
        view.setPage(page)
        harden_web_settings(view.settings())
        view.setStyleSheet(f"background: {WEBVIEW_BG};")
        view.urlChanged.connect(self._on_url)
        view.loadProgress.connect(self._on_progress)
        view.loadFinished.connect(self._on_finished)
        page.titleChanged.connect(self._on_title)
        self.view = view
        self._lay.addWidget(view, 1)

        # заглушка на случай, если страница не загрузилась (нет интернета и т.п.)
        box = QFrame()
        box.setStyleSheet(f"background: {WEBVIEW_BG};")
        bl2 = QVBoxLayout(box)
        bl2.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bl2.setSpacing(12)
        label = QLabel("Не удалось загрузить страницу.\nПроверь подключение к интернету и попробуй ещё раз.")
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.setStyleSheet(f"color: {TEXT_DIM}; font: 13px '{FONT}'; background: transparent;")
        bl2.addWidget(label)
        retry = QPushButton("Повторить")
        retry.setObjectName("primary")
        retry.setCursor(Qt.CursorShape.PointingHandCursor)
        retry.setFixedSize(150, 38)
        retry.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        retry.clicked.connect(self._retry)
        bl2.addWidget(retry, 0, Qt.AlignmentFlag.AlignHCenter)
        box.hide()
        self._lay.addWidget(box, 1)
        self._error_box = box
        self._error_btn = retry

    @staticmethod
    def _deny_download(download) -> None:
        """Любая попытка скачать файл из WebEngine отменяется: accept() не вызываем."""
        try:
            download.cancel()
        except Exception:
            pass

    def open(self, url: str) -> None:
        if self.view is None:
            self._create_view()
        self._hide_error()
        self.view.setFocus()
        self.view.load(QUrl(url))

    def refresh_view(self) -> None:
        """Перезагружает страницу (например, после получения бонуса, чтобы обновился баланс)."""
        if self.view is not None and self._url and not self._url.startswith("about:"):
            self.view.reload()

    def _retry(self) -> None:
        self._hide_error()
        if self.view is not None:
            self.view.load(QUrl(self._url or URL))

    def _show_error(self) -> None:
        if self._error_box is None or self.view is None:
            return
        self.view.hide()
        self._error_box.show()

    def _hide_error(self) -> None:
        if self._error_box is None or self.view is None:
            return
        if self._error_box.isVisible():
            self._error_box.hide()
            self.view.show()

    def shutdown(self) -> None:
        """Аккуратно закрывает вкладку и профиль, чтобы куки и вход сохранились на диск."""
        self.hide()
        if self.view is not None:
            page = self.view.page()
            self.view.stop()
            self.view.setParent(None)
            self.view.deleteLater()
            self.view = None
            if page is not None:
                page.deleteLater()
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QApplication.processEvents()
        if self._error_box is not None:
            self._error_box.setParent(None)
            self._error_box.deleteLater()
            self._error_box = None
            self._error_btn = None
        self._guard = None
        if self.profile is not None:
            self.profile.deleteLater()
            self.profile = None
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            QApplication.processEvents()

    # ---------------------------------------------------------- события вида
    def _reload(self) -> None:
        if self.view is None:
            return
        if self._loading:
            self.view.stop()
        else:
            self.view.reload()

    def _open_external(self) -> None:
        # во внешний браузер отдаём только https на pulsevisuals.pro (и поддомены):
        # никаких file:/javascript:/data: и чужих сайтов
        u = self.view.url() if self.view is not None else QUrl()
        if not (u.isValid() and (u.scheme() or "").lower() == "https" and _host_allowed(u)):
            u = QUrl(URL)
        if u.isValid() and (u.scheme() or "").lower() == "https" and _host_allowed(u):
            QDesktopServices.openUrl(u)

    def _on_url(self, url: QUrl) -> None:
        self._url = url.toString()
        s = self._url.replace("https://", "").replace("http://", "")
        if s.endswith("/") and s.count("/") == 1:
            s = s[:-1]
        self.addr_label.setText(s if len(s) <= 54 else "…" + s[-53:])
        hist = self.view.history() if self.view is not None else None
        self.btn_back.setEnabled(bool(hist and hist.canGoBack()))
        self.btn_fwd.setEnabled(bool(hist and hist.canGoForward()))

    def _on_title(self, title: str) -> None:
        # заголовок задаёт сайт: экранируем, иначе setToolTip воспримет его как rich text
        t = (title or "").strip()[:200]
        self.addr_label.setToolTip(html.escape(t, quote=False) if t else "")

    def _on_progress(self, value: int) -> None:
        self._progress = value
        self._loading = value < 100
        if self._loading and value > 0:
            self.progress.show()
            self.progress.update()
        self.btn_reload.setToolTip("Остановить загрузку" if self._loading else "Обновить")

    def _on_finished(self, ok: bool) -> None:
        self._loading = False
        self.progress.hide()
        self.btn_reload.setToolTip("Обновить")
        if self.view is None:
            return
        if ok:
            self._hide_error()
        else:
            # loadFinished(False) бывает и при прерванной загрузке (переход по ссылке, редирект),
            # поэтому заглушку показываем только для настоящей ошибки сети
            cur = self.view.url().toString()
            if "chrome-error" in cur or not cur or cur.startswith("about:"):
                self._show_error()

    def _paint_progress(self, event) -> None:  # noqa: N802
        p = QPainter(self.progress)
        w = self.progress.width()
        k = max(0.0, min(1.0, self._progress / 100.0))
        g = QLinearGradient(0, 0, w, 0)
        g.setColorAt(0.0, QColor(BTN_A))
        g.setColorAt(1.0, QColor(ACCENT_3))
        p.fillRect(self.progress.rect(), QColor(PANEL))
        p.fillRect(QRectF(0, 0, w * k, self.progress.height()), QBrush(g))

    # ---------------------------------------------------------- отрисовка
    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        r = QRectF(0.5, 0.5, self.width() - 1, self.height() - 1)
        path = QPainterPath()
        path.addRoundedRect(r, 18, 18)
        p.setClipPath(path)
        p.fillRect(self.rect(), QColor(PANEL))
        p.setClipping(False)
        border = QLinearGradient(0, 0, 0, self.height())
        border.setColorAt(0.0, QColor(WIN_BORDER_A))
        border.setColorAt(0.5, QColor(WIN_BORDER_B))
        border.setColorAt(1.0, QColor(WIN_BORDER_C))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QBrush(border), 1.1))
        p.drawRoundedRect(r, 18, 18)

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        # скругляем нижние углы веб-страницы, чтобы она не вылезала за рамку
        if self.view is None:
            return
        w, h = self.view.width(), self.view.height()
        if w <= 2 or h <= 2:
            return
        rad = 17.0
        full = QPainterPath()
        full.addRoundedRect(QRectF(0, -rad, w, h + rad), rad, rad)
        clip = QPainterPath()
        clip.addRect(QRectF(0, 0, w, h))
        poly = full.intersected(clip).toFillPolygon().toPolygon()
        self.view.setMask(QRegion(poly))


class PlansCard(GlassCard):
    """Карточка тарифов подписки Pulse; клик открывает раздел тарифов на сайте."""

    def __init__(self, open_url: str, on_open=None, parent=None) -> None:
        super().__init__(radius=14, glow=GLOW_CARD, parent=parent)
        self._open_url = open_url
        self._on_open = on_open
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setToolTip("Открыть тарифы на pulsevisuals.pro")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 7, 12, 8)
        lay.setSpacing(5)

        head = QHBoxLayout()
        head.setContentsMargins(2, 0, 2, 0)
        cap = QLabel("ПОДПИСКИ PULSE")
        cap.setStyleSheet(f"color: {MUTED}; font: 600 8px '{FONT}'; background: transparent;")
        more = QLabel("тарифы ↗")
        more.setStyleSheet(f"color: {ACCENT_2}; font: 600 9px '{FONT}'; background: transparent;")
        head.addWidget(cap)
        head.addStretch(1)
        head.addWidget(more)
        lay.addLayout(head)

        tiles = QHBoxLayout()
        tiles.setSpacing(8)
        # цены с сайта pulsevisuals.pro (раздел «Тарифы»)
        self.tiles = [
            PlanTile("30 дней", "199 ₽", "разовый платёж"),
            PlanTile("Сезон · 90 дн.", "349 ₽", "≈116 ₽/мес · выгода 42%", featured=True),
            PlanTile("Навсегда", "949 ₽", "пожизненная лицензия"),
        ]
        for t in self.tiles:
            tiles.addWidget(t, 1)
        lay.addLayout(tiles)

    def mouseReleaseEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            if self._on_open is not None:
                self._on_open(self._open_url)
            else:
                QDesktopServices.openUrl(QUrl(self._open_url))


class StatBox(GlassCard):
    def __init__(self, caption: str, icon: str, glow: str, glyph_color: str, parent=None) -> None:
        super().__init__(radius=14, glow=glow, parent=parent)
        self.setObjectName("stat")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 8, 12, 8)
        lay.setSpacing(10)
        tile = QLabel(icon)
        tile.setFixedSize(36, 36)
        tile.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tile.setStyleSheet(
            f"background: qlineargradient(x1:0, y1:0, x2:1, y2:1, stop:0 {glow}, stop:1 {CARD_A});"
            f" border: 1px solid rgba(255,255,255,0.20); border-radius: 12px;"
            f" color: {glyph_color}; font: 700 16px 'Segoe UI Symbol';"
        )
        lay.addWidget(tile, 0, Qt.AlignmentFlag.AlignVCenter)
        texts = QVBoxLayout()
        texts.setSpacing(0)
        cap = QLabel(caption.upper())
        cap.setStyleSheet(f"color: {MUTED}; font: 600 8px '{FONT}'; background: transparent;")
        self.value = QLabel("—")
        self.value.setTextFormat(Qt.TextFormat.PlainText)  # баланс/награда приходят с сервера
        self.value.setStyleSheet(f"color: {TEXT}; font: 700 19px '{DIGITS}'; background: transparent;")
        self.sub = QLabel("")
        self.sub.setTextFormat(Qt.TextFormat.PlainText)
        self.sub.setStyleSheet(f"color: {MUTED}; font: 10px '{FONT}'; background: transparent;")
        texts.addWidget(cap)
        texts.addWidget(self.value)
        texts.addWidget(self.sub)
        lay.addLayout(texts, 1)

    def set_data(self, value: str, sub: str = "") -> None:
        self.value.setText(value)
        self.sub.setText(sub)
        self.sub.setVisible(bool(sub))


# ====================================================================== главное окно
class MainWindow(QWidget):
    def __init__(self, engine: BonusEngine, worker: Worker) -> None:
        super().__init__()
        self.engine = engine
        self.worker = worker
        self.snapshot: dict = engine.snapshot()
        self._synced_once = engine.last_status_at > 0
        self._claiming_ui = False
        self._tray_hint_shown = False
        self._need_login_notified = False
        self._history_sig = None
        self._force_quit = False
        self._drag_pos: QPoint | None = None
        self._footer_flash = ""
        self._footer_flash_until = 0.0
        self._shown_once = False
        self._fade_anim: QPropertyAnimation | None = None
        self.browser: BrowserPage | None = None
        self._browser_mode = False
        self._compact_pos: QPoint | None = None
        self._mini_mode = False
        self._last_mini_status = ""
        self.mini: MiniPanel | None = None
        # корректный выход: ждём завершения фонового потока, не убивая его
        self._quitting = False
        self._quit_timer: QTimer | None = None
        self._quit_ticks = 0
        self._drained = False
        self._server: QLocalServer | None = None
        self._pending_burst: int | None = None
        self._hist_expanded = False
        self._last_footer = ""
        self._last_tray_status = ""
        self._login_note: QLabel | None = None
        # автообновление: idle → checking → available → downloading → installing
        self._update_state = "idle"
        self._update_info: dict | None = None
        self._update_error = ""
        self._update_progress: tuple[int, int] = (0, 0)
        self._update_notified = ""
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setWindowTitle("Pulse · Ежедневный бонус")
        if os.path.exists(ICON_PATH):
            self.setWindowIcon(QIcon(ICON_PATH))
        self.setFixedWidth(444)

        # тему из настроек применяем до сборки интерфейса: виджеты берут цвета при создании
        apply_theme(str((self.snapshot.get("settings") or {}).get("theme") or "violet"))
        self._build_ui()
        self._build_tray()
        self._apply_snapshot(self.snapshot, initial=True)

        self._tick = QTimer(self)
        self._tick.timeout.connect(self._refresh_countdown)
        self._tick.start(250)

        self.worker.result.connect(self._on_worker_result)

    # ------------------------------------------------------------ построение
    @staticmethod
    def _add_shadow(widget: QWidget, color: QColor, blur: int, dy: int) -> None:
        eff = QGraphicsDropShadowEffect(widget)
        eff.setBlurRadius(blur)
        eff.setOffset(0, dy)
        eff.setColor(color)
        widget.setGraphicsEffect(eff)

    def _build_ui(self) -> None:
        outer = getattr(self, "_outer", None)
        if outer is None:
            outer = QVBoxLayout(self)
            outer.setContentsMargins(0, 0, 0, 0)
            self._outer = outer
        self.content_layout = outer
        self.container = Backdrop()
        self.container.setObjectName("container")
        outer.addWidget(self.container)

        root = QVBoxLayout(self.container)
        root.setContentsMargins(22, 8, 22, 12)
        root.setSpacing(0)

        self.titlebar = TitleBar(self)
        root.addWidget(self.titlebar)
        self.titlebar.btn_gear.toggled.connect(self._toggle_settings)
        self.titlebar.btn_compact.clicked.connect(self._enter_mini)
        self.titlebar.btn_min.clicked.connect(self.showMinimized)
        self.titlebar.btn_close.clicked.connect(self._hide_to_tray)

        # — герой-карточка: кольцо, статус, набор
        hero = HeroCard()
        hero.setObjectName("hero")
        hl = QVBoxLayout(hero)
        hl.setContentsMargins(16, 10, 16, 12)
        hl.setSpacing(0)

        top = QHBoxLayout()
        top.setContentsMargins(2, 0, 2, 0)
        top_title = QLabel("PULSE BONUS")
        top_title.setStyleSheet(f"color: {MUTED}; font: 600 8px '{FONT}'; background: transparent;")
        top.addWidget(top_title)
        top.addStretch(1)
        self.streak = QLabel("")
        self.streak.setTextFormat(Qt.TextFormat.PlainText)
        self.streak.setStyleSheet(
            f"background: {STREAK_BG}; border: 1px solid {STREAK_BORDER};"
            f" border-radius: 10px; color: {STREAK_TEXT}; padding: 3px 9px;"
            f" font: 600 9px '{FONT}';"
        )
        self.streak.hide()
        top.addWidget(self.streak)
        hl.addLayout(top)
        hl.addSpacing(2)

        self.ring = Ring()
        hl.addWidget(self.ring, 0, Qt.AlignmentFlag.AlignHCenter)

        self.pill = StatusPill()
        hl.addSpacing(6)
        hl.addWidget(self.pill, 0, Qt.AlignmentFlag.AlignHCenter)

        # — блок «Нужен вход»: заменяет набор карточек, пока сессия не найдена
        self.login_box = QWidget()
        self.login_box.setStyleSheet("background: transparent;")
        lb = QVBoxLayout(self.login_box)
        lb.setContentsMargins(4, 2, 4, 0)
        lb.setSpacing(8)
        login_hint = _mix(MUTED, TEXT_DIM, 0.45)  # вторая строка читаема на градиенте, но тише первой
        self.login_text = QLabel(
            f"Войди в аккаунт на pulsevisuals.pro в Chrome."
            f"<br><span style='color:{login_hint}; font-size:10px;'>Программа сама подхватит сессию — токены вводить не нужно.</span>"
        )
        self.login_text.setTextFormat(Qt.TextFormat.RichText)
        self.login_text.setWordWrap(True)
        self.login_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.login_text.setStyleSheet(f"color: {TEXT_DIM}; font: 11px '{FONT}'; background: transparent;")
        lb.addWidget(self.login_text)
        lrow = QHBoxLayout()
        lrow.setContentsMargins(0, 0, 0, 0)
        lrow.setSpacing(8)
        # первый шаг — войти в Chrome (акцентная кнопка), проверка сессии — спокойная вторая
        self.btn_login_site = QPushButton("Открыть в Chrome ↗")
        self.btn_login_site.setObjectName("primary")
        self.btn_login_site.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_login_site.setMinimumHeight(36)
        self.btn_login_site.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_login_site.setToolTip(
            "Откроет pulsevisuals.pro в Chrome: войди в аккаунт,\n"
            "и программа сама подхватит сессию"
        )
        self.btn_login_site.clicked.connect(lambda: self._open_external(URL))
        self.btn_relogin = QPushButton("Проверить снова")
        self.btn_relogin.setObjectName("ghost")
        self.btn_relogin.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_relogin.setMinimumHeight(36)
        self.btn_relogin.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_relogin.setToolTip("Проверить сессию ещё раз (F5)")
        self.btn_relogin.clicked.connect(self._check_login)
        lrow.addWidget(self.btn_login_site, 1)
        lrow.addWidget(self.btn_relogin, 1)
        lb.addLayout(lrow)
        self.login_box.hide()
        hl.addSpacing(4)
        hl.addWidget(self.login_box)

        self.cards_wrap = QWidget()
        self.cards_wrap.setStyleSheet("background: transparent;")
        cards_row = QHBoxLayout(self.cards_wrap)
        cards_row.setContentsMargins(0, 0, 0, 0)
        cards_row.setSpacing(8)
        cards_row.addStretch(1)
        cap = QLabel("НАБОР")
        cap.setStyleSheet(f"color: {MUTED}; font: 600 8px '{FONT}'; background: transparent;")
        cards_row.addWidget(cap)
        cards_row.addSpacing(8)
        self.chips = [Chip(i + 1) for i in range(3)]
        for chip in self.chips:
            cards_row.addWidget(chip)
        cards_row.addStretch(1)
        hl.addSpacing(8)
        hl.addWidget(self.cards_wrap)

        # — полоска недели: в какие дни бонус уже получен
        self.week = WeekStrip()
        hl.addSpacing(6)
        hl.addWidget(self.week)
        root.addSpacing(8)
        root.addWidget(hero)
        self._add_shadow(hero, QColor(0, 0, 0, 110), 28, 8)

        # — статистика
        stats = QHBoxLayout()
        stats.setSpacing(10)
        self.stat_balance = StatBox("Баланс", "₽", GLOW_CARD, STAT1_GLYPH)
        self.stat_reward = StatBox("Награда", "✦", GLOW_PINK, STAT2_GLYPH)
        stats.addWidget(self.stat_balance, 1)
        stats.addWidget(self.stat_reward, 1)
        self._add_shadow(self.stat_balance, QColor(0, 0, 0, 70), 16, 4)
        self._add_shadow(self.stat_reward, QColor(0, 0, 0, 70), 16, 4)
        root.addSpacing(8)
        root.addLayout(stats)

        # — кнопки
        btns = QHBoxLayout()
        btns.setSpacing(10)
        self.btn_claim = ShimmerButton("Забрать бонус")
        self.btn_claim.setObjectName("primary")
        self.btn_claim.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_claim.setMinimumHeight(46)
        self.btn_claim.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_claim.clicked.connect(self._claim_now)
        self.btn_site = QPushButton("Сайт ↗")
        self.btn_site.setObjectName("ghost")
        self.btn_site.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_site.setMinimumHeight(46)
        self.btn_site.setFixedWidth(104)
        self.btn_site.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_site.setToolTip("Открыть pulsevisuals.pro/cases в приложении")
        self.btn_site.clicked.connect(self._site_clicked)
        btns.addWidget(self.btn_claim, 1)
        btns.addWidget(self.btn_site)
        root.addSpacing(8)
        root.addLayout(btns)
        self._btn_shadow = QGraphicsDropShadowEffect(self.btn_claim)
        self._btn_shadow.setBlurRadius(24)
        self._btn_shadow.setOffset(0, 6)
        self._btn_shadow.setColor(_with_alpha(BTN_GLOW, 150))
        self.btn_claim.setGraphicsEffect(self._btn_shadow)

        # — подписки Pulse (реальные цены с pulsevisuals.pro)
        self.plans_card = PlansCard(PRICING_URL, on_open=self._open_browser)
        root.addSpacing(8)
        root.addWidget(self.plans_card)
        self._add_shadow(self.plans_card, QColor(0, 0, 0, 70), 16, 4)

        # — история
        self.hist_head = QWidget()
        self.hist_head.setStyleSheet("background: transparent;")
        hist_head = QHBoxLayout(self.hist_head)
        hist_head.setContentsMargins(2, 0, 2, 0)
        hist_head.setSpacing(8)
        hcap = QLabel("ПОСЛЕДНИЕ НАГРАДЫ")
        hcap.setStyleSheet(f"color: {MUTED}; font: 600 8px '{FONT}'; background: transparent;")
        hist_head.addWidget(hcap)
        self.hist_summary = QLabel("")
        self.hist_summary.setTextFormat(Qt.TextFormat.PlainText)
        self.hist_summary.setStyleSheet(f"color: {FAINT}; font: 600 8px '{FONT}'; background: transparent;")
        self.hist_summary.hide()
        hist_head.addWidget(self.hist_summary)
        hist_head.addStretch(1)
        self.hist_toggle = QPushButton("")
        self.hist_toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        self.hist_toggle.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.hist_toggle.setFlat(True)
        self.hist_toggle.setStyleSheet(
            f"QPushButton {{ background: transparent; border: none; color: {TEXT_DIM};"
            f" font: 600 9px '{FONT}'; padding: 2px 2px; }}"
            f"QPushButton:hover {{ color: {ACCENT_3}; }}"
        )
        self.hist_toggle.clicked.connect(self._toggle_history)
        self.hist_toggle.hide()
        hist_head.addWidget(self.hist_toggle)
        root.addSpacing(10)
        root.addWidget(self.hist_head)
        root.addSpacing(6)

        self.hist_card = GlassCard(radius=14)
        self.hist_card.setObjectName("histcard")
        hc = QVBoxLayout(self.hist_card)
        hc.setContentsMargins(0, 3, 0, 3)
        hc.setSpacing(0)
        self.hist_box = QVBoxLayout()
        self.hist_box.setContentsMargins(0, 0, 0, 0)
        self.hist_box.setSpacing(0)
        self.hist_rows = [HistoryRow() for _ in range(3)]
        for row in self.hist_rows:
            row.hide()
            self.hist_box.addWidget(row)
        self.hist_empty = QLabel("Пока нет наград — первая появится после получения.")
        self.hist_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.hist_empty.setStyleSheet(
            f"color: {MUTED}; font: 11px '{FONT}'; background: transparent; padding: 14px;"
        )
        self.hist_box.addWidget(self.hist_empty)
        hc.addLayout(self.hist_box)
        # «Показать все»: остальные награды в прокручиваемой области под первыми тремя строками
        self.hist_scroll = QScrollArea()
        self.hist_scroll.setWidgetResizable(True)
        self.hist_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.hist_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.hist_scroll.setFixedHeight(160)
        sb_handle = _mix(BORDER, TEXT_DIM, 0.40)
        self.hist_scroll.setStyleSheet(
            "QScrollArea { background: transparent; border: none; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { background: transparent; width: 8px; margin: 2px 1px 2px 0; }"
            f"QScrollBar::handle:vertical {{ background: {sb_handle}; border-radius: 3px; min-height: 28px; }}"
            f"QScrollBar::handle:vertical:hover {{ background: {MUTED}; }}"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
            "QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical { background: transparent; }"
        )
        hist_inner = QWidget()
        hist_inner.setStyleSheet("background: transparent;")
        self.hist_all_box = QVBoxLayout(hist_inner)
        self.hist_all_box.setContentsMargins(0, 0, 0, 0)
        self.hist_all_box.setSpacing(0)
        self.hist_all_rows = [HistoryRow() for _ in range(max(0, HISTORY_LIMIT - 3))]
        for row in self.hist_all_rows:
            row.hide()
            self.hist_all_box.addWidget(row)
        self.hist_all_box.addStretch(1)
        self.hist_scroll.setWidget(hist_inner)
        self.hist_scroll.hide()
        hc.addWidget(self.hist_scroll)
        root.addWidget(self.hist_card)

        # — настройки (раскрывающаяся панель)
        self.settings_panel = GlassCard(radius=14)
        self.settings_panel.setObjectName("settings")
        sp = QVBoxLayout(self.settings_panel)
        sp.setContentsMargins(10, 4, 12, 4)
        sp.setSpacing(0)
        self.row_auto = ToggleRow("Забирать автоматически", "без нажатий, как только карточка доступна",
                                  "⚡", ICON1)
        self.row_notify = ToggleRow("Уведомления Windows", "всплывающее сообщение о бонусе", "✦", ICON2)
        self.row_sound = ToggleRow("Звук", "сигнал при получении", "♪", ICON3)
        self.row_min = ToggleRow("Запускать свёрнутым в трей", "при автозапуске с Windows", "▢", ICON4)
        self.row_autostart = ToggleRow("Автозапуск с Windows", "стартует при входе в систему", "↻", ICON5)
        self.row_upd = ToggleRow("Автообновление", "проверять новые версии на GitHub", "⬇", ICON2)
        self._toggle_rows = [self.row_auto, self.row_notify, self.row_sound, self.row_min, self.row_autostart,
                             self.row_upd]
        for row in self._toggle_rows:
            sp.addWidget(row)
        self.row_auto.toggled.connect(lambda v: self.worker.command("setting", "auto_claim", v))
        self.row_notify.toggled.connect(lambda v: self.worker.command("setting", "notify", v))
        self.row_sound.toggled.connect(lambda v: self.worker.command("setting", "sound", v))
        self.row_min.toggled.connect(lambda v: self.worker.command("setting", "start_minimized", v))
        self.row_autostart.toggled.connect(self._toggle_autostart)
        self.row_upd.toggled.connect(self._toggle_auto_update)
        # выбор темы оформления
        self.theme_row = ThemeRow(THEME)
        self.theme_row.picked.connect(self._set_theme)
        sp.addWidget(self.theme_row)
        # строка обновлений: версия, статус и кнопка «Проверить» / «Установить»
        self.update_box = QWidget()
        ub = QHBoxLayout(self.update_box)
        ub.setContentsMargins(2, 4, 2, 4)
        ub.setSpacing(8)
        self.update_label = QLabel("")
        self.update_label.setTextFormat(Qt.TextFormat.PlainText)
        self.update_label.setWordWrap(True)
        self.update_label.setStyleSheet(f"color: {TEXT_DIM}; font: 10px '{FONT}'; background: transparent;")
        ub.addWidget(self.update_label, 1)
        self.btn_update = QPushButton("Проверить")
        self.btn_update.setObjectName("ghost")
        self.btn_update.setFixedSize(104, 30)
        self.btn_update.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.btn_update.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_update.clicked.connect(self._update_clicked)
        ub.addWidget(self.btn_update, 0, Qt.AlignmentFlag.AlignVCenter)
        sp.addWidget(self.update_box)
        self.settings_panel.hide()
        root.addSpacing(8)
        root.addWidget(self.settings_panel)

        # — подвал
        self.footer = QLabel("")
        self.footer.setTextFormat(Qt.TextFormat.PlainText)
        self.footer.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.footer.setStyleSheet(f"color: {FAINT}; font: 10px '{FONT}'; background: transparent;")
        root.addSpacing(8)
        root.addWidget(self.footer)

        # — новогодний снег поверх всего окна (клики проходят сквозь него)
        self.snow: SnowOverlay | None = None
        if is_holiday_season():
            self.snow = SnowOverlay(self.container)
            self.snow.setGeometry(self.container.rect())
            self.snow.raise_()
        # — салют за награду поверх карточки с кольцом (клики проходят сквозь него)
        self.burst = BurstOverlay(self.container)
        self.burst.setGeometry(self.container.rect())

        # общие стили
        self.setStyleSheet(
            f"""
            QPushButton#primary {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {BTN_A}, stop:1 {BTN_B});
                color: #ffffff; border: 1px solid {BTN_BORDER}; border-radius: 14px; padding: 0 16px;
                font: 600 13px '{FONT}';
            }}
            QPushButton#primary:hover {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {BTN_HOVER_A}, stop:1 {BTN_HOVER_B});
                border-color: {BTN_BORDER};
            }}
            QPushButton#primary:pressed {{ background: {BTN_PRESS}; }}
            QPushButton#primary:disabled {{
                background: {GHOST_BG}; color: {GHOST_DISABLED_TEXT}; border: 1px solid {GHOST_BORDER};
            }}
            QPushButton#ghost {{
                background: {GHOST_BG}; color: {TEXT_DIM}; border: 1px solid {GHOST_BORDER}; border-radius: 14px;
                padding: 0 12px; font: 600 12px '{FONT}';
            }}
            QPushButton#ghost:hover {{ background: {GHOST_HOVER}; border-color: {GHOST_HOVER_BORDER}; color: #ffffff; }}
            QPushButton#ghost:pressed {{ background: {GHOST_PRESS}; }}
            QToolTip {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; padding: 5px;
                        border-radius: 0px; }}
            """
        )
        self._build_mini()
        self._refresh_update_ui()

    def _build_mini(self) -> None:
        """Создаёт (или пересоздаёт после смены темы) компактную панель."""
        old = getattr(self, "mini", None)
        if old is not None:
            self.content_layout.removeWidget(old)
            old.setParent(None)
            old.deleteLater()
        self.mini = MiniPanel()
        self.mini.expand_requested.connect(self._exit_mini)
        self.mini.hide_requested.connect(self._hide_to_tray)
        self.mini.btn_claim.clicked.connect(self._mini_claim)
        self.content_layout.addWidget(self.mini)
        self.mini.setVisible(self._mini_mode)
        self._last_mini_status = ""
        self._sync_mini_action()

    def _build_tray(self) -> None:
        self.tray = None
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        icon = QIcon(ICON_PATH if os.path.exists(ICON_PATH) else ICON_PNG)
        self.tray = QSystemTrayIcon(icon, self)
        self.tray.setToolTip("Pulse · ежедневный бонус")
        menu = QMenu(self)
        menu.setStyleSheet(
            f"QMenu {{ background: {PANEL}; color: {TEXT}; border: 1px solid {BORDER}; border-radius: 10px;"
            f" padding: 6px; font: 12px '{FONT}'; }}"
            f"QMenu::item {{ padding: 7px 18px 7px 12px; border-radius: 6px; }}"
            f"QMenu::item:selected {{ background: {MENU_HOVER}; }}"
            f"QMenu::item:disabled {{ color: {FAINT}; }}"
            f"QMenu::separator {{ height: 1px; background: {BORDER}; margin: 5px 4px; }}"
        )
        self.act_status = QAction("Pulse · ежедневный бонус", menu)
        self.act_status.setEnabled(False)
        self.act_open = QAction("Открыть", menu)
        self.act_open.triggered.connect(self._show_from_tray)
        self.act_mini = QAction("Компактный режим", menu)
        self.act_mini.triggered.connect(self._toggle_mini)
        self.act_claim = QAction("Забрать бонус сейчас", menu)
        self.act_claim.triggered.connect(self._claim_now)
        self.act_claim.setEnabled(False)
        self.act_poll = QAction("Проверить сейчас", menu)
        self.act_poll.triggered.connect(self._poll_now)
        self.act_site = QAction("Открыть сайт", menu)
        self.act_site.triggered.connect(self._site_clicked)
        self.act_update = QAction("Проверить обновления", menu)
        self.act_update.triggered.connect(self._update_clicked)
        self.act_quit = QAction("Выход", menu)
        self.act_quit.triggered.connect(self._quit)
        menu.addAction(self.act_status)
        menu.addSeparator()
        menu.addAction(self.act_open)
        menu.addAction(self.act_mini)
        menu.addAction(self.act_claim)
        menu.addAction(self.act_poll)
        menu.addAction(self.act_site)
        menu.addAction(self.act_update)
        menu.addSeparator()
        menu.addAction(self.act_quit)
        self._tray_menu = menu
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()
        self._refresh_update_ui()

    # ------------------------------------------------------------ окно/трей
    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._shown_once:
            self._shown_once = True
            # плавное появление окна
            self.setWindowOpacity(0.0)
            anim = QPropertyAnimation(self, b"windowOpacity", self)
            anim.setDuration(280)
            anim.setStartValue(0.0)
            anim.setEndValue(1.0)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
            anim.start()
            self._fade_anim = anim

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        if getattr(self, "snow", None) is not None:
            self.snow.setGeometry(self.container.rect())
            self.snow.raise_()
        if getattr(self, "burst", None) is not None and self.burst.isVisible():
            self.burst.setGeometry(self.container.rect())
            self.burst.raise_()

    def _show_window(self) -> None:
        if self._mini_mode:
            self._exit_mini()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    # ------------------------------------------------------------ компактный режим
    def _sync_mini_action(self) -> None:
        act = getattr(self, "act_mini", None)
        if act is not None:
            act.setText("Развернуть окно" if self._mini_mode else "Компактный режим")

    def _toggle_mini(self) -> None:
        if self._mini_mode:
            self._exit_mini()
        else:
            self._enter_mini()

    def _enter_mini(self) -> None:
        """Сворачивает окно в компактную панель с кольцом и кнопкой получения."""
        if self._mini_mode or self._browser_mode or self._quitting or self.mini is None:
            return
        if self.titlebar.btn_gear.isChecked():
            self.titlebar.btn_gear.setChecked(False)
        self._mini_mode = True
        self.container.hide()
        self.mini.show()
        self._sync_mini_action()
        self._refresh_countdown()
        QTimer.singleShot(0, self._fit)

    def _exit_mini(self) -> None:
        """Возвращает полное окно; остаётся там же, где стояла компактная панель."""
        if not self._mini_mode:
            return
        self._mini_mode = False
        self.mini.hide()
        self.container.show()
        self._sync_mini_action()
        QTimer.singleShot(0, self._fit)
        if self.isVisible():
            self.raise_()
            self.activateWindow()

    def _mini_claim(self) -> None:
        if self.snapshot.get("need_login"):
            self._open_external(URL)
        elif self.snapshot.get("can_claim"):
            self._claim_now()

    def _mini_status_text(self) -> str:
        snap = self.snapshot
        if snap.get("need_login"):
            return "Нужен вход на pulsevisuals.pro"
        if self._claiming_ui or snap.get("claiming"):
            return "Забираю бонус…"
        if snap.get("claim_error"):
            return "Не получен · повторю сам"
        if snap.get("error"):
            return "Нет связи · повторю сам"
        if snap.get("can_claim"):
            return "Бонус готов к получению"
        if snap.get("claimed_today") and not snap.get("next_at"):
            return "Сегодняшний бонус получен"
        if not snap.get("next_at"):
            return "Жду данные о таймере"
        auto = (snap.get("settings") or {}).get("auto_claim", True)
        return "Автополучение включено" if auto else "Автополучение выключено"

    def _apply_mini(self, snap: dict) -> None:
        """Кнопка компактной панели: «Забрать бонус» / «Войти в Chrome» / «Забираю…»."""
        mini = self.mini
        if mini is None:
            return
        need_login = bool(snap.get("need_login"))
        claiming = self._claiming_ui or bool(snap.get("claiming"))
        can_claim = bool(snap.get("can_claim")) and not claiming
        if need_login:
            text, enabled, show = "Войти в Chrome", True, True
        elif claiming:
            text, enabled, show = "Забираю бонус…", False, True
        elif can_claim:
            text, enabled, show = "Забрать бонус", True, True
        else:
            text, enabled, show = "Забрать бонус", False, False
        changed = mini.btn_claim.isHidden() == show or mini.btn_claim.text() != text
        mini.btn_claim.setText(text)
        mini.btn_claim.setEnabled(enabled)
        mini.btn_claim.setVisible(show)
        if changed and self._mini_mode:
            QTimer.singleShot(0, self._fit)

    # ------------------------------------------------------------ встроенный браузер
    def _open_browser(self, url: str) -> None:
        """Открывает страницу во встроенном браузере и разворачивает окно под неё."""
        if self._quitting:
            return
        qu = QUrl(url)
        if not qu.isValid() or (qu.scheme() or "").lower() != "https" or not _host_allowed(qu):
            return  # только https на pulsevisuals.pro: http/file:/javascript:/data:/чужие хосты не открываем
        url = qu.toString()
        if self._mini_mode:
            self._exit_mini()
        if self.burst is not None:
            self.burst.stop()
        try:
            if self.browser is None:
                self.browser = BrowserPage(self)
                self.layout().addWidget(self.browser)
                self.browser.closed.connect(self._close_browser)
            if not self._browser_mode:
                self._compact_pos = self.pos()
                self._browser_mode = True
                if self.titlebar.btn_gear.isChecked():
                    self.titlebar.btn_gear.setChecked(False)
                self.container.hide()
                self.browser.show()
                scr = self.screen() or QApplication.primaryScreen()
                geo = scr.availableGeometry() if scr is not None else None
                w = min(1240, geo.width() - 48) if geo is not None else 1240
                h = min(820, geo.height() - 48) if geo is not None else 820
                self.setFixedSize(w, h)
                if geo is not None:
                    self.move(geo.x() + (geo.width() - w) // 2, geo.y() + (geo.height() - h) // 2)
            self.browser.open(url)
            self.browser.view and self.browser.view.setFocus()
        except Exception as exc:  # движок недоступен — открываем в системном браузере
            print("webengine error:", exc, file=sys.stderr)
            if self._browser_mode:
                self._close_browser()
            QDesktopServices.openUrl(QUrl(url))

    def _close_browser(self) -> None:
        """Возвращает компактное окно с бонусом."""
        if not self._browser_mode:
            return
        self._browser_mode = False
        if self.browser is not None:
            self.browser.hide()
        self.container.show()
        if self._compact_pos is not None:
            self.move(self._compact_pos)
            self._compact_pos = None
        QTimer.singleShot(0, self._fit)

    def _show_from_tray(self) -> None:
        self._show_window()

    def _tray_activated(self, reason) -> None:
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger):
            if self.isVisible() and not self.isMinimized():
                pass
            else:
                self._show_window()

    def _hide_to_tray(self) -> None:
        if self.tray is None:
            self.showMinimized()
            return
        self.hide()
        if not self._tray_hint_shown:
            self._tray_hint_shown = True
            self.tray.showMessage("Pulse · ежедневный бонус", "Программа свёрнута в трей и продолжает работать.",
                                  QSystemTrayIcon.MessageIcon.Information, 5000)

    def _quit(self) -> None:
        """Мягкий выход: окно и трей скрываются сразу, фоновый поток дожидается в фоне.

        Поток не убиваем: если он в этот момент забирает бонус, даём запросу завершиться
        (обычно это доли секунды; максимум ждём ~20 с, потом процесс завершается принудительно).
        """
        if self._quitting:
            return
        self._quitting = True
        self._force_quit = True
        self._tick.stop()
        if self.burst is not None:
            self.burst.stop()
        # снимаем «одноэкземплярный» сервер сразу: запуск ярлыка во время выхода не должен
        # поднимать заново уже закрывающееся окно
        if self._server is not None:
            try:
                self._server.close()
            except Exception:
                pass
        self.hide()
        if self.tray is not None:
            self.tray.hide()
        self.worker.stop()
        self._quit_timer = QTimer(self)
        self._quit_timer.timeout.connect(self._finish_quit)
        self._quit_timer.start(80)
        self._finish_quit()

    def _finish_quit(self) -> None:
        if self._drained:
            return
        self._quit_ticks += 1
        if self.worker.isRunning():
            # 250 тиков × 80 мс ≈ 20 с: дольше держать процесс нельзя, выходим без хвостов
            if self._quit_ticks >= 250:
                # перед принудительным выходом всё же дописываем профиль браузера (куки/сессия) и закрываем сервер
                if self.browser is not None:
                    try:
                        self.browser.shutdown()
                    except Exception:
                        pass
                if self._server is not None:
                    try:
                        self._server.close()
                    except Exception:
                        pass
                os._exit(0)
            return
        self._drained = True
        if self._quit_timer is not None:
            self._quit_timer.stop()
            self._quit_timer = None
        if self.browser is not None:
            try:
                self.browser.shutdown()
            except Exception:
                pass
        QApplication.quit()

    def changeEvent(self, event) -> None:  # noqa: N802
        # Alt+F4 / закрытие окна — уходим в трей, а не выходим
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized() and self.tray is not None:
            QTimer.singleShot(0, self._hide_to_tray)
        super().changeEvent(event)

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._quitting:
            event.accept()
            return
        if self._browser_mode:
            # закрытие развёрнутого окна с сайтом — возвращаем компактное окно с бонусом
            self._close_browser()
        if self._force_quit or self.tray is None:
            self._quit()
            event.accept()
            return
        event.ignore()
        self._hide_to_tray()

    def _set_theme(self, key: str) -> None:
        """Мгновенно переключает тему и запоминает выбор в настройках."""
        if key not in THEME_SEEDS or key == THEME:
            return
        keep_settings = self.titlebar.btn_gear.isChecked()
        apply_theme(key)
        self.worker.command("setting", "theme", key)
        settings = dict(self.snapshot.get("settings") or {})
        settings["theme"] = key
        self.snapshot = {**self.snapshot, "settings": settings, "theme": key}
        self._rebuild_ui(keep_settings)

    def _rebuild_ui(self, keep_settings: bool = False) -> None:
        """Пересобирает интерфейс под новую палитру: цвета зашиты в виджеты при создании."""
        old = self.container
        self.content_layout.removeWidget(old)
        old.setParent(None)
        old.deleteLater()
        self.snow = None
        self._history_sig = None
        self._build_ui()
        if self._mini_mode:
            # тема сменилась в компактном режиме — остаёмся в нём, полное окно скрыто
            self.container.hide()
            self.mini.show()
        self._apply_snapshot(self.snapshot, initial=True)
        self.titlebar.btn_gear.blockSignals(True)
        self.titlebar.btn_gear.setChecked(keep_settings and not self._mini_mode)
        self.titlebar.btn_gear.blockSignals(False)
        self._toggle_settings(keep_settings and not self._mini_mode)

    def _toggle_settings(self, checked: bool) -> None:
        self.settings_panel.setVisible(checked)
        # пока открыты настройки, прячем тарифы и историю, чтобы окно влезло в экран
        self.plans_card.setVisible(not checked)
        self.hist_head.setVisible(not checked)
        self.hist_card.setVisible(not checked)
        QTimer.singleShot(0, self._fit)

    def _fit(self) -> None:
        # компактный режим: узкая панель по высоте содержимого (кольцо + статус + кнопка)
        if self._mini_mode and self.mini is not None:
            self.setMinimumHeight(0)
            self.setMaximumHeight(16777215)
            self.setFixedWidth(MINI_W)
            self.resize(MINI_W, self.mini.sizeHint().height())
            QTimer.singleShot(0, self._clamp_to_screen)
            return
        # adjustSize() у окон режет высоту до 2/3 экрана, поэтому берём sizeHint напрямую
        scr = self.screen() or QApplication.primaryScreen()
        max_h = scr.availableGeometry().height() - 16 if scr is not None else 10 ** 6
        # развёрнутая история не должна выталкивать окно за экран: при нехватке места
        # уменьшаем высоту её прокручиваемой области, а не прячем нижние строки
        if self.hist_scroll.isVisible():
            self.hist_scroll.setFixedHeight(160)
            hint_h = self.container.sizeHint().height()
            over = hint_h - max_h
            if over > 0:
                new_scroll_h = max(60, 160 - over)
                self.hist_scroll.setFixedHeight(new_scroll_h)
                # sizeHint пересчитается только на следующем цикле событий, поэтому вычитаем разницу сами
                target_h = hint_h - (160 - new_scroll_h)
            else:
                target_h = hint_h
        else:
            self.hist_scroll.setFixedHeight(160)
            target_h = self.container.sizeHint().height()
        self.setMinimumHeight(0)
        self.setMaximumHeight(16777215)
        self.setFixedWidth(444)
        self.resize(444, target_h)
        QTimer.singleShot(0, self._clamp_to_screen)

    def _clamp_to_screen(self) -> None:
        """Не даёт окну уехать за край экрана при изменении высоты."""
        scr = self.screen() or QApplication.primaryScreen()
        if scr is None:
            return
        geo = scr.availableGeometry()
        g = self.frameGeometry()
        if g.width() + 16 >= geo.width():
            x = geo.left()
        else:
            x = min(max(g.x(), geo.left() + 8), geo.right() - g.width() - 8)
        if g.height() + 16 >= geo.height():
            y = geo.top() + 8
        else:
            y = min(max(g.y(), geo.top() + 8), geo.bottom() - g.height() - 8)
        if (x, y) != (g.x(), g.y()):
            self.move(x, y)

    # ------------------------------------------------------------ настройки
    def _toggle_autostart(self, enabled: bool) -> None:
        ok = set_autostart(enabled)
        if not ok:
            self.row_autostart.set_value(not enabled)
            self._flash_footer("Не удалось изменить автозапуск")
            return
        # служебный флаг пишем через фоновый поток — так нет гонки за state.json с движком
        self.worker.command("state", "autostart_touched", True)
        self._flash_footer("Автозапуск включён" if enabled else "Автозапуск выключен")

    def _flash_footer(self, text: str) -> None:
        self._footer_flash = text
        self._footer_flash_until = time.time() + 4.0
        self.footer.setText(text)

    # ------------------------------------------------------------ автообновление
    def _toggle_auto_update(self, enabled: bool) -> None:
        self.worker.command("setting", "auto_update", enabled)
        if enabled and self._update_state in ("idle", "latest", "error"):
            # включили автообновление — проверяем сразу, не дожидаясь планового часа
            self._check_updates_now(False)

    def _update_clicked(self) -> None:
        """Кнопка «Проверить»/«Установить» в настройках и пункт трея."""
        info = self._update_info or {}
        if self._update_state == "available" and info.get("newer") is True:
            self._install_update()
        else:
            self._check_updates_now(True)

    def _check_updates_now(self, manual: bool = True) -> None:
        if self._update_state in ("checking", "downloading", "installing"):
            return
        if manual:
            self._update_state = "checking"
            self._update_error = ""
            self._refresh_update_ui()
        self.worker.command("update_check", bool(manual))

    def _install_update(self) -> None:
        info = self._update_info
        if not isinstance(info, dict) or info.get("newer") is not True:
            return
        if not FROZEN:
            self._update_error = "Обновление доступно только для exe-сборки"
            self._refresh_update_ui()
            self._flash_footer(self._update_error)
            return
        if self._update_state in ("checking", "downloading", "installing"):
            return
        latest = str(info.get("latest") or "")
        ans = QMessageBox.question(
            self, "Pulse Bonus",
            f"Установить обновление {latest}?\n\n"
            "Программа скачает сборку с GitHub, проверит контрольную сумму, закроется, "
            "обновит файлы и запустится заново. Настройки, история и вход сохранятся.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        size = info.get("size") if isinstance(info.get("size"), int) else 0
        self._update_state = "downloading"
        self._update_error = ""
        self._update_progress = (0, int(size or 0))
        self._refresh_update_ui()
        self.worker.command("update_install", dict(info))

    def _refresh_update_ui(self) -> None:
        label = getattr(self, "update_label", None)
        btn = getattr(self, "btn_update", None)
        if label is None or btn is None:
            return
        act = getattr(self, "act_update", None)
        state = self._update_state
        ver = pulse_update.APP_VERSION
        info = self._update_info or {}
        latest = str(info.get("latest") or "")
        can_install = bool(FROZEN and latest and info.get("newer") is True
                           and info.get("zip_url") and info.get("sha_url"))
        err = self._update_error
        color, tip = TEXT_DIM, ""
        if state == "checking":
            text, btn_text, btn_on = "Проверяю обновления…", "Проверка…", False
            act_text, act_on = "Проверяю обновления…", False
        elif state == "downloading":
            done, total = self._update_progress
            if total > 0:
                pct = max(0, min(100, int(done * 100 / total)))
                text = f"Скачиваю обновление… {pct}%"
            else:
                text = f"Скачано {done // 1024} КБ…"
            btn_text, btn_on = "Загрузка…", False
            act_text, act_on = "Загрузка обновления…", False
        elif state == "installing":
            text, btn_text, btn_on = "Устанавливаю обновление…", "Устанавливаю…", False
            act_text, act_on = "Устанавливаю обновление…", False
        elif state == "available" and latest:
            text = f"Доступна версия {latest}"
            btn_text, act_text = "Установить", f"Установить обновление {latest}"
            btn_on = act_on = can_install
            if err:
                text, color, tip = f"Ошибка обновления: {err}", ROSE, err
            elif not can_install:
                tip = "Обновление доступно только для exe-сборки" if not FROZEN \
                    else "В релизе нет подходящих файлов обновления"
        elif state == "latest":
            text = f"Версия {ver} · последняя"
            btn_text, btn_on = "Проверить", True
            act_text, act_on = "Проверить обновления", True
        elif state == "error":
            text = f"Обновление: {err}" if err else "Не удалось проверить обновления"
            color, tip = ROSE, err
            btn_text, btn_on = "Проверить", True
            act_text, act_on = "Проверить обновления", True
        else:
            text = f"Версия {ver} · обновления ещё не проверялись"
            btn_text, btn_on = "Проверить", True
            act_text, act_on = "Проверить обновления", True
            if err:
                text, color, tip = f"Обновление: {err}", ROSE, err
        if label.text() != text:
            label.setText(text)
            # текст стал длиннее/короче — пересчитываем высоту окна, если настройки открыты
            if self.titlebar.btn_gear.isChecked() and not self._mini_mode:
                QTimer.singleShot(0, self._fit)
        label.setStyleSheet(f"color: {color}; font: 10px '{FONT}'; background: transparent;")
        label.setToolTip(tip)
        btn.setText(btn_text)
        btn.setEnabled(btn_on)
        btn.setToolTip(tip)
        btn.setCursor(Qt.CursorShape.PointingHandCursor if btn_on else Qt.CursorShape.ArrowCursor)
        if act is not None:
            act.setText(act_text)
            act.setEnabled(act_on)

    # ------------------------------------------------------------ действия
    def _claim_now(self) -> None:
        if self._claiming_ui:
            return
        if self.snapshot.get("can_claim"):
            self._claiming_ui = True
            self._render_claim_button()
            self.worker.command("claim")
        else:
            self._poll_now()

    def _poll_now(self) -> None:
        """«Проверить сейчас» / «Проверить снова»: ручная синхронизация с сайтом."""
        self.worker.command("poll")
        self._flash_footer("Проверяю статус на сайте…")

    def _check_login(self) -> None:
        """Кнопка «Проверить снова» в блоке «Нужен вход»."""
        self._need_login_notified = False
        self._poll_now()

    def _site_clicked(self) -> None:
        """«Сайт ↗»: пока нужен вход — во внешний Chrome (встроенный браузер сессию не отдаёт),
        иначе — во встроенный браузер приложения."""
        if self.snapshot.get("need_login"):
            self._open_external(URL)
        else:
            self._open_browser(URL)

    def _open_external(self, url: str) -> None:
        u = QUrl(url)
        # во внешний браузер — только https на pulsevisuals.pro (и поддомены)
        if u.isValid() and (u.scheme() or "").lower() == "https" and _host_allowed(u):
            QDesktopServices.openUrl(u)

    def _toggle_history(self) -> None:
        if self._browser_mode or self._mini_mode:
            return
        self._hist_expanded = not self._hist_expanded
        self._history_sig = None
        self._apply_snapshot(self.snapshot)
        QTimer.singleShot(0, self._fit)

    def _refresh_history_view(self) -> None:
        """Текст ссылки «Показать все / Свернуть» и видимость прокручиваемой части истории."""
        history = self.snapshot.get("history") or []
        extra = max(0, len(history) - len(self.hist_rows))
        if extra <= 0:
            self._hist_expanded = False
        self.hist_scroll.setVisible(self._hist_expanded and extra > 0)
        if extra <= 0:
            self.hist_toggle.hide()
        else:
            # «ещё 9», а не «все (12)»: не спорит с «всего 57» в сводке и прямо говорит, что откроется
            self.hist_toggle.setText("Свернуть ▴" if self._hist_expanded else f"Показать ещё {extra} ▾")
            self.hist_toggle.show()

    def _play_burst(self, power: int) -> None:
        """Салют над кольцом при получении награды; не играет, если окно свёрнуто/скрыто."""
        if self._quitting or self._browser_mode or self._mini_mode or not self.isVisible() or self.isMinimized():
            return
        if getattr(self, "burst", None) is None or getattr(self, "ring", None) is None:
            return
        center = self.ring.mapTo(self.container, self.ring.rect().center())
        self.burst.setGeometry(self.container.rect())
        # частицы рождаются на краю кольца (радиус дуги ~0.40 ширины кольца) и летят наружу
        self.burst.start(QPointF(center), power, start_radius=self.ring.width() * 0.46)

    # ------------------------------------------------------------ обновление UI
    def _on_worker_result(self, payload: dict) -> None:
        events = payload.get("events") or []
        snap = payload.get("snapshot") or {}
        self._synced_once = True
        burst_power: int | None = None
        for ev in events:
            kind = ev.get("type")
            if kind == "claimed":
                self._claiming_ui = False
                self._need_login_notified = False
                self._notify("Pulse · бонус получен", ev.get("text") or "Карточка открыта", "claimed")
                rarity = str(ev.get("rarity") or "")
                if not rarity:
                    hist = snap.get("history") or []
                    rarity = str((hist[0].get("rarity") if hist else "") or "")
                burst_power = burst_power_for_rarity(rarity)
                if self._browser_mode and self.browser is not None:
                    self.browser.refresh_view()
            elif kind == "ready":
                self._claiming_ui = False
                self._need_login_notified = False
                if self.snapshot.get("settings", {}).get("auto_claim", True):
                    self._notify("Pulse · бонус готов", "Открываю карточку автоматически…", "ready")
                else:
                    self._notify("Pulse · бонус готов", "Карточка доступна — нажми «Забрать бонус».", "ready")
            elif kind == "claim_failed":
                self._claiming_ui = False
                self._notify("Pulse · бонус не получен", ev.get("message") or "Сайт отклонил запрос", "error")
            elif kind == "claim_retry":
                self._claiming_ui = False
                self._flash_footer("Карточка пока недоступна — повторю автоматически")
            elif kind == "need_login":
                self._claiming_ui = False
                if not self._need_login_notified:
                    self._need_login_notified = True
                    self._notify("Pulse · нужен вход",
                                 "Войди на pulsevisuals.pro в Chrome — программа сама подхватит сессию.", "error")
            elif kind == "error":
                self._claiming_ui = False
            elif kind == "update_check":
                self._on_update_check(ev)
            elif kind == "update_progress":
                self._update_progress = (int(ev.get("done") or 0), int(ev.get("total") or 0))
                self._update_state = "downloading"
                self._refresh_update_ui()
            elif kind == "update_ready":
                self._on_update_ready(ev)
            elif kind == "update_error":
                msg = str(ev.get("message") or "Не удалось обновить")
                self._update_error = msg
                info = self._update_info or {}
                # при ошибке установки предложение обновиться остаётся, если данные релиза ещё годны
                self._update_state = "available" if info.get("newer") is True and info.get("zip_url") else "error"
                self._flash_footer(msg)
                self._refresh_update_ui()
        # любой пришедший снапшот означает, что цикл опроса завершился: «Забираю…» больше не актуально
        if not snap.get("claiming"):
            self._claiming_ui = False
        # успешная синхронизация без need_login — разрешаем следующее уведомление о входе
        if not snap.get("need_login") and not any(e.get("type") == "need_login" for e in events):
            self._need_login_notified = False
        self.snapshot = snap
        self._apply_snapshot(snap)
        if burst_power is not None:
            self._play_burst(burst_power)

    def _on_update_check(self, ev: dict) -> None:
        manual = bool(ev.get("manual"))
        if ev.get("ok"):
            self._update_error = ""
            if ev.get("newer") is True:
                self._update_info = {
                    "latest": ev.get("latest"), "tag": ev.get("tag") or "", "newer": True,
                    "zip_url": ev.get("zip_url") or "", "sha_url": ev.get("sha_url") or "",
                    "size": ev.get("size") if isinstance(ev.get("size"), int) else 0,
                }
                self._update_state = "available"
                latest = str(ev.get("latest") or "")
                if latest and self._update_notified != latest:
                    # уведомляем один раз на версию: фоновые проверки каждые 6 часов не должны спамить
                    self._update_notified = latest
                    self._notify("Pulse · обновление",
                                 f"Доступна версия {latest}. Меню трея → «Установить обновление».", "ready")
                if manual:
                    self._flash_footer(f"Доступна версия {latest}")
            else:
                self._update_info = None
                self._update_state = "latest"
                if manual:
                    self._flash_footer("Установлена последняя версия")
        else:
            msg = str(ev.get("message") or "Не удалось проверить обновления")
            if manual:
                self._update_error = msg
                self._update_state = "error"
                self._flash_footer(msg)
            elif self._update_state != "available":
                # фоновая ошибка не должна перебивать уже найденное обновление
                self._update_error = msg
                self._update_state = "error"
        self._refresh_update_ui()

    def _on_update_ready(self, ev: dict) -> None:
        apply_cmd = str(ev.get("apply_cmd") or "")
        try:
            pulse_update.launch_updater(apply_cmd, os.getpid())
        except Exception as exc:  # noqa: BLE001
            msg = str(exc) if isinstance(exc, pulse_update.UpdateError) else "Не удалось запустить обновление"
            info = self._update_info or {}
            self._update_error = msg
            self._update_state = "available" if info.get("newer") is True else "error"
            self._flash_footer(msg)
            self._refresh_update_ui()
            return
        self._update_state = "installing"
        self._update_error = ""
        self._refresh_update_ui()
        self._flash_footer("Обновление готово — перезапускаюсь…")
        # даём интерфейсу показать статус и мягко выходим; apply.cmd дождётся выхода процесса
        QTimer.singleShot(700, self._quit)

    def _notify(self, title: str, text: str, kind: str) -> None:
        settings = self.snapshot.get("settings") or {}
        if settings.get("notify", True) and self.tray is not None:
            icon = QSystemTrayIcon.MessageIcon.Information if kind in ("claimed", "ready") \
                else QSystemTrayIcon.MessageIcon.Warning
            self.tray.showMessage(title, text, icon, 9000)
        if settings.get("sound", True):
            play_sound(kind)

    @staticmethod
    def _calc_streak(history: list) -> int:
        """Сколько дней подряд (включая сегодня/вчера) идут получения по истории."""
        days = set()
        for item in history or []:
            ts = item.get("ts")
            if not ts:
                continue
            try:
                days.add(datetime.fromtimestamp(float(ts)).date())
            except Exception:
                pass
        if not days:
            return 0
        today = datetime.now().date()
        if today in days:
            cur = today
        elif (today - timedelta(days=1)) in days:
            cur = today - timedelta(days=1)
        else:
            return 0
        n = 0
        while cur in days:
            n += 1
            cur -= timedelta(days=1)
        return n

    def _apply_snapshot(self, snap: dict, initial: bool = False) -> None:
        settings = snap.get("settings") or {}
        self.row_auto.set_value(bool(settings.get("auto_claim", True)))
        self.row_notify.set_value(bool(settings.get("notify", True)))
        self.row_sound.set_value(bool(settings.get("sound", True)))
        self.row_min.set_value(bool(settings.get("start_minimized", True)))
        self.row_autostart.set_value(autostart_enabled())
        self.row_upd.set_value(bool(settings.get("auto_update", True)))

        # «Нужен вход»: вместо набора карточек — инструкция и кнопки действий
        need_login = bool(snap.get("need_login"))
        login_changed = need_login != (not self.login_box.isHidden())
        self.login_box.setVisible(need_login)
        self.cards_wrap.setVisible(not need_login)
        # пока нужен вход, «Сайт ↗» скрыт: «Открыть в Chrome ↗» в блоке выше делает то же самое,
        # а вход во встроенном браузере всё равно не подхватится
        if login_changed:
            self.btn_site.setVisible(not need_login)

        for chip, opened in zip(self.chips, snap.get("cards") or [False, False, False]):
            chip.set_opened(bool(opened))

        balance = snap.get("balance_text") or "—"
        self.stat_balance.set_data(balance, "аккаунт Pulse")
        last_claim_at = snap.get("last_claim_at")
        last_reward = snap.get("last_reward") or ""
        if last_reward:
            from pulse_engine import human_time
            self.stat_reward.set_data(last_reward, human_time(last_claim_at))
        else:
            self.stat_reward.set_data("—", "ещё не получал")

        # история
        history = snap.get("history") or []
        streak = self._calc_streak(history)
        if streak >= 1:
            if streak % 10 == 1 and streak % 100 != 11:
                word = "день"
            elif 2 <= streak % 10 <= 4 and not 12 <= streak % 100 <= 14:
                word = "дня"
            else:
                word = "дней"
            self.streak.setText(f"✦  {streak} {word} подряд")
            self.streak.show()
        else:
            self.streak.hide()
        self.week.set_history(history, bool(snap.get("claimed_today")))
        sig = repr(history) + "|" + str(snap.get("history_total"))
        history_changed = sig != self._history_sig
        if history_changed:
            self._history_sig = sig
            extra_items = history[len(self.hist_rows):] if len(history) > len(self.hist_rows) else []
            expanded = bool(self._hist_expanded and extra_items)
            shown = min(len(history), len(self.hist_rows))
            for i, row in enumerate(self.hist_rows):
                if i < shown:
                    item = history[i]
                    row.set_data(item.get("when") or "—", item.get("text") or "",
                                 item.get("rarity") or "", last=(i == shown - 1 and not expanded), hot=(i == 0))
                    row.show()
                else:
                    row.hide()
            # остальные награды — в прокручиваемой области (видны после «Показать все»)
            extra_shown = len(extra_items) if self._hist_expanded else 0
            for i, row in enumerate(self.hist_all_rows):
                if i < extra_shown:
                    item = extra_items[i]
                    row.set_data(item.get("when") or "—", item.get("text") or "",
                                 item.get("rarity") or "", last=(i == extra_shown - 1), hot=False)
                    row.show()
                else:
                    row.hide()
            self.hist_empty.setVisible(not history)
            total = max(int(snap.get("history_total") or 0), len(history))
            best = ""
            for item in history:
                r = str(item.get("rarity") or "")
                if _RARITY_ORDER.get(r, 0) > _RARITY_ORDER.get(best, 0):
                    best = r
            if total and history:
                if best:
                    best_txt = RARITY_RU.get(best, "—")
                    # «лучшая» считается только по загруженным наградам — если на сайте их больше, говорим честно
                    if total > len(history):
                        summary = f"всего {total} · лучшая из {len(history)}: {best_txt}"
                    else:
                        summary = f"всего {total} · лучшая: {best_txt}"
                else:
                    summary = f"всего {total}"
                self.hist_summary.setText(summary)
                self.hist_summary.setToolTip(
                    "Лучшая редкость среди загруженных наград" if total > len(history) else ""
                )
                self.hist_summary.show()
            else:
                self.hist_summary.hide()
            self._refresh_history_view()

        # статус-пилюля
        if snap.get("need_login"):
            self.pill.set_text("Вход не выполнен", "err")
        elif snap.get("claiming") or self._claiming_ui:
            self.pill.set_text("Забираю бонус…", "claim")
        elif snap.get("claim_error"):
            # ошибка попытки получения важнее «готов»: иначе после сбоя казалось бы, что всё хорошо
            self.pill.set_text(snap["claim_error"], "err")
        elif snap.get("error"):
            self.pill.set_text("Нет связи с сайтом · повторю автоматически", "warn")
        elif snap.get("can_claim"):
            self.pill.set_text("Бонус готов к получению", "ready")
        elif snap.get("claimed_today"):
            text = snap.get("claimed_today_text") or ""
            self.pill.set_text(f"Сегодня получено: {text}" if text else "Сегодняшний бонус получен", "ok")
        elif not self._synced_once and initial:
            self.pill.set_text("Проверяю статус бонуса…", "wait")
        elif not snap.get("next_at"):
            # таймера ещё нет — не обещаем «жду таймер», кольцо в это время показывает «ЖДУ ДАННЫЕ»
            self.pill.set_text("Жду данные о таймере", "wait")
        else:
            auto = settings.get("auto_claim", True)
            self.pill.set_text("Автополучение включено · жду таймер" if auto
                               else "Автополучение выключено", "wait")

        self._render_claim_button()
        self._refresh_countdown()
        self._update_tray()
        if initial or login_changed or history_changed:
            QTimer.singleShot(0, self._fit)

    def _tray_status_text(self) -> str:
        """Короткий честный статус для подсказки трея и первой строки его меню."""
        snap = self.snapshot
        if snap.get("need_login"):
            return "нужен вход на pulsevisuals.pro"
        if self._claiming_ui or snap.get("claiming"):
            return "забираю бонус…"
        if snap.get("claim_error"):
            return "бонус не получен · повторю автоматически"
        # ошибка связи важнее устаревшего «готов»: иначе трей обещал бы недоступный бонус
        if snap.get("error"):
            return "нет связи с сайтом · повторю автоматически"
        if snap.get("can_claim"):
            return "бонус готов к получению"
        left = self._left_now()
        if left > 0:
            return f"следующая через {fmt_hms(left)}"
        return "ожидаю синхронизацию"

    def _update_tray(self) -> None:
        snap = self.snapshot
        if self.tray is None:
            return
        self.act_claim.setEnabled(bool(snap.get("can_claim")) and not self._claiming_ui and not snap.get("claiming"))
        self._last_tray_status = ""
        self._refresh_tray_text()

    def _refresh_tray_text(self) -> None:
        if self.tray is None:
            return
        status = self._tray_status_text()
        if status != self._last_tray_status:
            self._last_tray_status = status
            self.act_status.setText(f"Pulse · {status}")
            self.tray.setToolTip(f"Pulse · {status}")

    def _left_now(self) -> float:
        next_at = self.snapshot.get("next_at")
        if not next_at:
            return 0.0
        return max(0.0, float(next_at) - time.time())

    def _footer_text(self) -> str:
        """Подвал: автозапуск, время последней удачной синхронизации с сайтом и праздничная подпись."""
        parts = ["Автозапуск с Windows: " + ("вкл" if autostart_enabled() else "выкл")]
        last_sync = self.snapshot.get("last_sync") or 0
        try:
            ts = float(last_sync) if last_sync else 0.0
        except (TypeError, ValueError):
            ts = 0.0
        if ts > 0:
            hm = datetime.fromtimestamp(ts).strftime("%H:%M")
            stale = time.time() - ts > 300
            parts.append(f"синхронизировано {hm}" + (" · устарело" if stale else ""))
        else:
            parts.append("синхронизации ещё не было")
        if is_holiday_season():
            parts.append("❄ с Новым годом!")
        return "   ·   ".join(parts)

    def _refresh_countdown(self) -> None:
        snap = self.snapshot
        left = self._left_now()
        claiming = self._claiming_ui or bool(snap.get("claiming"))
        if claiming:
            state = "claiming"
        elif snap.get("need_login"):
            state = "login"
        elif snap.get("can_claim"):
            state = "ready"
        elif not snap.get("next_at"):
            # таймера ещё нет: «0:00:00» путал бы с готовым бонусом
            state = "done" if snap.get("claimed_today") else "unknown"
        else:
            state = "wait"
        self.ring.set_values(left, state)
        if self.mini is not None:
            self.mini.ring.set_values(left, state)
            mtext = self._mini_status_text()
            if mtext != self._last_mini_status:
                self._last_mini_status = mtext
                self.mini.status.setText(mtext)
        self._render_claim_button(left)
        if time.time() < self._footer_flash_until and self._footer_flash:
            text = self._footer_flash
        else:
            text = self._footer_text()
        if text != self._last_footer:
            self._last_footer = text
            self.footer.setText(text)
        # живой трей: отсчёт в подсказке и первой строке меню (меняем только при смене строки)
        self._refresh_tray_text()

    def _render_claim_button(self, left: float | None = None) -> None:
        snap = self.snapshot
        claiming = self._claiming_ui or bool(snap.get("claiming"))
        if claiming:
            self.btn_claim.setText("Забираю бонус…")
            self.btn_claim.setEnabled(False)
            self._btn_shadow.setEnabled(False)
            self.btn_claim.set_shimmer(False)
        elif snap.get("can_claim"):
            self.btn_claim.setText("Забрать бонус сейчас")
            self.btn_claim.setEnabled(True)
            self._btn_shadow.setEnabled(True)
            self.btn_claim.set_shimmer(True)
        else:
            left = self._left_now() if left is None else left
            can_show = bool(snap.get("next_at")) and left > 0
            self.btn_claim.setText(f"Следующая через {fmt_hms(left)}" if can_show else "Забрать бонус")
            self.btn_claim.setEnabled(False)
            self._btn_shadow.setEnabled(False)
            self.btn_claim.set_shimmer(False)
        if self.tray is not None and not claiming:
            self.act_claim.setEnabled(bool(snap.get("can_claim")))
        self._apply_mini(snap)

    # ------------------------------------------------------------ горячие клавиши (когда фокус не во встроенном браузере)
    def keyPressEvent(self, event) -> None:  # noqa: N802
        key = event.key()
        ctrl = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        if key == Qt.Key.Key_Escape:
            if self._browser_mode:
                self._close_browser()
            elif self._mini_mode:
                self._exit_mini()
            elif self.titlebar.btn_gear.isChecked():
                self.titlebar.btn_gear.setChecked(False)
            event.accept()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if not ctrl and self.snapshot.get("can_claim") and not self._claiming_ui:
                self._claim_now()
            event.accept()
            return
        if key == Qt.Key.Key_F5:
            self._poll_now()
            event.accept()
            return
        if ctrl and key == Qt.Key.Key_Comma:
            self.titlebar.btn_gear.setChecked(not self.titlebar.btn_gear.isChecked())
            event.accept()
            return
        if ctrl and key == Qt.Key.Key_M:
            if not self._browser_mode:
                self._toggle_mini()
            event.accept()
            return
        if ctrl and int(Qt.Key.Key_1) <= key <= int(Qt.Key.Key_9):
            idx = key - int(Qt.Key.Key_1)
            if 0 <= idx < len(THEME_ORDER):
                self._set_theme(THEME_ORDER[idx])
                event.accept()
                return
        super().keyPressEvent(event)

    # ------------------------------------------------------------ перетаскивание (за пределами заголовка не нужно)
    def mousePressEvent(self, event) -> None:  # noqa: N802
        super().mousePressEvent(event)


# ====================================================================== запуск
# Переменные, которыми извне можно отключить песочницу или включить удалённую отладку WebEngine.
_UNSAFE_QT_ENV = (
    "QTWEBENGINE_REMOTE_DEBUGGING",
    "QTWEBENGINE_REMOTE_DEBUGGING_PORT",
    "QTWEBENGINE_DISABLE_SANDBOX",
)


def _harden_qt_env() -> None:
    """Убирает включённую извне удалённую отладку/отключение песочницы WebEngine до старта Qt."""
    for name in _UNSAFE_QT_ENV:
        os.environ.pop(name, None)
    # приложение само QTWEBENGINE_CHROMIUM_FLAGS не выставляет, поэтому любые внешние флаги
    # (--no-sandbox, --disable-web-security, --remote-debugging-port, --user-data-dir и т.п.)
    # просто удаляем целиком — вместе с любыми их вариантами и регистром
    os.environ.pop("QTWEBENGINE_CHROMIUM_FLAGS", None)


def _instance_dir() -> str:
    """Per-user каталог для лок-файла: %LOCALAPPDATA%\\PulseBonus (а не общий TEMP)."""
    base = os.environ.get("LOCALAPPDATA") or os.path.join(
        os.path.expanduser("~"), "AppData", "Local"
    )
    path = os.path.join(base, "PulseBonus")
    try:
        os.makedirs(path, exist_ok=True)
    except Exception:
        return BASE_DIR
    return path


def ensure_single_instance(app: QApplication) -> tuple[QLockFile | None, QLocalServer | None, bool]:
    """Возвращает (lock, server, shown_existing). Если лок не взят, просит первый экземпляр показать окно."""
    lock = QLockFile(os.path.join(_instance_dir(), "PulseBonus.lock"))
    # зависший лок (битый PID/чужой хост) считается устаревшим через 30 секунд, а не вечно;
    # живой процесс-владелец при этом распознаётся по PID и лок не отбирается
    lock.setStaleLockTime(30000)
    if not lock.tryLock(100):
        # уже запущено — просим показать окно и выходим
        sock = QLocalSocket()
        sock.connectToServer("PulseBonusShow")
        shown = False
        if sock.waitForConnected(700):
            sock.write(b"show")
            sock.flush()
            sock.waitForBytesWritten(500)
            sock.disconnectFromServer()
            shown = True
        return None, None, shown
    QLocalServer.removeServer("PulseBonusShow")
    server = QLocalServer()
    # канал доступен только текущему пользователю Windows, а не всем на машине
    server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
    server.listen("PulseBonusShow")
    return lock, server, False


def main() -> int:
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("PulseBonus.Freecode.1")
    except Exception:
        pass

    _harden_qt_env()
    app = QApplication(sys.argv)
    app.setApplicationName("PulseBonus")
    app.setQuitOnLastWindowClosed(False)
    if os.path.exists(ICON_PATH):
        app.setWindowIcon(QIcon(ICON_PATH))

    lock, server, shown_existing = ensure_single_instance(app)
    if lock is None:
        # второй экземпляр: если первый не ответил (например, ещё завершается) — говорим об этом,
        # а не выходим молча; при автозапуске в трей сообщение не показываем
        if not shown_existing and "--minimized" not in sys.argv and "--autostart" not in sys.argv:
            QMessageBox.information(
                None, "Pulse Bonus",
                "Pulse Bonus уже запущен.\n\nНайди его значок в трее возле часов или нажми «Проверить сейчас» в меню значка.",
            )
        return 0

    # остатки прошлых обновлений (update\<версия>) больше не нужны
    try:
        pulse_update.cleanup_staging(BASE_DIR)
    except Exception:
        pass

    engine = BonusEngine(BASE_DIR)

    # первый запуск: включаем автозапуск с Windows сами
    if not engine.state.get("autostart_touched"):
        if not autostart_enabled():
            set_autostart(True)
        engine.state["autostart_touched"] = True
        engine.save()

    worker = Worker(engine)
    window = MainWindow(engine, worker)

    window._server = server
    if server is not None:
        def on_conn() -> None:
            want_show = False
            # не больше 8 соединений за вызов: защита UI-потока от флуда локальными сокетами;
            # остальные в очереди обработаем следующим тиком цикла событий
            for _ in range(8):
                if not server.hasPendingConnections():
                    break
                conn = server.nextPendingConnection()
                if conn is None:
                    continue
                got = b""
                # ждём коротко: второй экземпляр пишет "show" сразу, а молчащий сокет не должен вешать UI
                for _ in range(2):
                    if conn.waitForReadyRead(80):
                        chunk = bytes(conn.read(64))
                        got += chunk
                        if b"show" in got or len(got) >= 64 or not chunk:
                            break
                    elif conn.state() != QLocalSocket.LocalSocketState.ConnectedState:
                        break
                # реагируем только на родную команду «show», прочий мусор игнорируем
                if got.strip() == b"show":
                    want_show = True
                try:
                    conn.disconnectFromServer()
                except Exception:
                    pass
                conn.deleteLater()
            if want_show and not window._quitting:
                window._show_window()
            if server.hasPendingConnections():
                QTimer.singleShot(0, on_conn)
        server.newConnection.connect(on_conn)

    worker.start()
    minimized = "--minimized" in sys.argv or "--autostart" in sys.argv
    if "--updated" in sys.argv:
        # процесс перезапущен скриптом обновления после замены файлов
        QTimer.singleShot(600, lambda: window._flash_footer(
            f"Обновление установлено · версия {pulse_update.APP_VERSION}"))
    if not minimized:
        window.show()
    # если запущено свёрнутым, но пользователь отключил «Запускать свёрнутым» — всё равно в трее
    app.aboutToQuit.connect(worker.stop)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
