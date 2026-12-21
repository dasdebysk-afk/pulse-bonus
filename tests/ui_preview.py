# -*- coding: utf-8 -*-
"""Снимает скриншоты окна PulseBonus для проверки дизайна."""
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT))

os.chdir(ROOT)
import importlib.machinery
import importlib.util

loader = importlib.machinery.SourceFileLoader("pulsebonus_app", os.path.join(ROOT, "PulseBonus.pyw"))
spec = importlib.util.spec_from_loader("pulsebonus_app", loader)
appmod = importlib.util.module_from_spec(spec)
loader.exec_module(appmod)

from PySide6.QtCore import Qt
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
# окно для скриншотов не должно ловить случайные клики мыши
window.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
for _w in window.findChildren(QWidget):
    _w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
worker.start()

STATE = {}


def shot_main():
    pix = window.grab()
    pix.save(os.path.join(OUT, "ui-main.png"))
    STATE["size_main"] = (window.width(), window.height())
    window.titlebar.btn_gear.setChecked(True)
    QTimer.singleShot(500, shot_settings)


def shot_settings():
    pix = window.grab()
    pix.save(os.path.join(OUT, "ui-settings.png"))
    STATE["size_settings"] = (window.width(), window.height())
    STATE["pill"] = window.pill.label.text()
    STATE["btn"] = window.btn_claim.text()
    STATE["footer"] = window.footer.text()
    STATE["history_rows"] = sum(1 for r in window.hist_rows if r.isVisible())
    window.titlebar.btn_gear.setChecked(False)
    # остановить фоновый поток и показать состояние «бонус готов»
    worker.stop()
    worker.wait(3000)
    snap = dict(window.snapshot)
    snap["can_claim"] = True
    snap["next_at"] = time.time()
    snap["claimed_today"] = False
    window.snapshot = snap
    window._apply_snapshot(snap)
    QTimer.singleShot(400, shot_ready)


def shot_ready():
    pix = window.grab()
    pix.save(os.path.join(OUT, "ui-ready.png"))
    STATE["ready_pill"] = window.pill.label.text()
    STATE["ready_btn"] = window.btn_claim.text()
    window._force_quit = True
    if window.tray is not None:
        window.tray.hide()
    window.close()
    app.quit()


from PySide6.QtCore import QTimer
QTimer.singleShot(3000, shot_main)
status = app.exec()
print("exec:", status, STATE)
