# -*- coding: utf-8 -*-
"""Перебирает все темы, переключает их через UI и сохраняет скриншоты."""
import importlib.machinery
import importlib.util
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.chdir(ROOT)

loader = importlib.machinery.SourceFileLoader("pulsebonus_app", os.path.join(ROOT, "PulseBonus.pyw"))
spec = importlib.util.spec_from_loader("pulsebonus_app", loader)
appmod = importlib.util.module_from_spec(spec)
loader.exec_module(appmod)

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QWidget
from pulse_engine import BonusEngine

OUT = os.path.join(ROOT, "artifacts")
os.makedirs(OUT, exist_ok=True)

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)
engine = BonusEngine(ROOT)
worker = appmod.Worker(engine)
window = appmod.MainWindow(engine, worker)
window.show()


def ghost():
    window.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    for w in window.findChildren(QWidget):
        w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)


ghost()
KEYS = list(appmod.THEME_ORDER)
STATE = {}
ORDER = []


def step_main():
    if not KEYS:
        finish()
        return
    key = KEYS.pop(0)
    ORDER.append(key)
    if key != appmod.THEME:
        window._set_theme(key)
    QTimer.singleShot(700, shot_main)


def shot_main():
    key = ORDER[-1]
    ghost()
    window.grab().save(os.path.join(OUT, "ui-theme-%s.png" % key))
    window.titlebar.btn_gear.setChecked(True)
    QTimer.singleShot(600, shot_settings)


def shot_settings():
    key = ORDER[-1]
    ghost()
    window.grab().save(os.path.join(OUT, "ui-theme-%s-settings.png" % key))
    STATE[key] = {
        "main": (window.width(), window.height()),
        "settings_size": window.width(),
        "theme_label": window.theme_row.name.text(),
        "checked": [k for k, b in window.theme_row.buttons.items() if b.isChecked()],
    }
    window.titlebar.btn_gear.setChecked(False)
    QTimer.singleShot(500, step_main)


def finish():
    STATE["_settings_height"] = window.height()
    window._force_quit = True
    if window.tray is not None:
        window.tray.hide()
    window.close()
    app.quit()


QTimer.singleShot(2500, step_main)
status = app.exec()
print("exec:", status)
for k, v in STATE.items():
    print(k, v)
print("final THEME:", appmod.THEME)
