# -*- coding: utf-8 -*-
"""Проверка встроенного браузера: открывает тарифы и снимает скриншот окна с экрана."""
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

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from pulse_engine import BonusEngine  # noqa: E402

OUT = os.path.join(ROOT, "artifacts")
os.makedirs(OUT, exist_ok=True)

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)

engine = BonusEngine(ROOT)
worker = appmod.Worker(engine)
window = appmod.MainWindow(engine, worker)
window.show()
window.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
STATE = {"theme": appmod.THEME}
# необязательный аргумент — ключ темы для проверки встроенного браузера в другой палитре
if len(sys.argv) > 1 and sys.argv[1] in appmod.THEME_SEEDS:
    window._set_theme(sys.argv[1])
    STATE["theme"] = appmod.THEME
    STATE["main_after_theme"] = (window.width(), window.height())


def start():
    window._open_browser(appmod.PRICING_URL)
    QTimer.singleShot(11000, shot)


def shot():
    view = window.browser.view
    STATE["size_browser"] = (window.width(), window.height())
    STATE["url"] = view.url().toString() if view else None
    STATE["title"] = view.title() if view else None
    STATE["can_back"] = window.browser.btn_back.isEnabled()
    STATE["addr"] = window.browser.addr_label.text()
    shot = window.grab()
    shot.save(os.path.join(OUT, "ui-browser.png"))
    STATE["shot_size"] = (shot.width(), shot.height())
    QTimer.singleShot(300, back)


def back():
    window._close_browser()
    STATE["after_close"] = (window.width(), window.height(), window.browser.isVisible())
    QTimer.singleShot(600, finish)


def finish():
    STATE["after_fit"] = (window.width(), window.height(), window.container.isVisible())
    window._force_quit = True
    if window.tray is not None:
        window.tray.hide()
    window.close()
    app.quit()


QTimer.singleShot(2500, start)
status = app.exec()
print("exec:", status, STATE)
