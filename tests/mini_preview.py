# -*- coding: utf-8 -*-
"""Проверка компактного режима: скриншоты панели и возврат к полному окну."""
import importlib.machinery
import importlib.util
import os
import sys
import time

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
window.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
for _w in window.findChildren(QWidget):
    _w.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

STATE = {}


def snap_with(**kw):
    snap = dict(window.snapshot)
    snap.update(kw)
    return snap


def shot(name):
    window.grab().save(os.path.join(OUT, name))


def step1_wait():
    STATE["full_size"] = (window.width(), window.height())
    window._enter_mini()
    QTimer.singleShot(500, step2)


def step2():
    STATE["mini_mode"] = window._mini_mode
    STATE["mini_wait_size"] = (window.width(), window.height())
    STATE["mini_wait_status"] = window.mini.status.text()
    STATE["mini_btn_hidden_wait"] = window.mini.btn_claim.isHidden()
    STATE["container_hidden"] = window.container.isHidden()
    shot("mini-wait.png")
    snap = snap_with(can_claim=True, next_at=time.time(), claimed_today=False,
                     claiming=False, claim_error="", error="")
    window.snapshot = snap
    window._apply_snapshot(snap)
    QTimer.singleShot(500, step3)


def step3():
    STATE["mini_ready_size"] = (window.width(), window.height())
    STATE["mini_ready_status"] = window.mini.status.text()
    STATE["mini_btn_ready"] = window.mini.btn_claim.text()
    STATE["mini_btn_hidden_ready"] = window.mini.btn_claim.isHidden()
    shot("mini-ready.png")
    snap = snap_with(need_login=True, can_claim=False, next_at=None, claiming=False)
    window.snapshot = snap
    window._apply_snapshot(snap)
    QTimer.singleShot(500, step4)


def step4():
    STATE["mini_login_status"] = window.mini.status.text()
    STATE["mini_btn_login"] = window.mini.btn_claim.text()
    shot("mini-login.png")
    # смена темы в компактном режиме не должна разворачивать окно
    window._set_theme("ocean")
    QTimer.singleShot(600, step5)


def step5():
    STATE["after_theme_mini_mode"] = window._mini_mode
    STATE["after_theme_container_hidden"] = window.container.isHidden()
    STATE["after_theme_mini_visible"] = window.mini.isVisible()
    STATE["after_theme_size"] = (window.width(), window.height())
    shot("mini-theme-ocean.png")
    window._set_theme("violet")
    QTimer.singleShot(500, step6)


def step6():
    window._exit_mini()
    QTimer.singleShot(700, step7)


def step7():
    STATE["after_exit_mini_mode"] = window._mini_mode
    STATE["after_exit_size"] = (window.width(), window.height())
    STATE["after_exit_container_visible"] = window.container.isVisible()
    STATE["after_exit_mini_hidden"] = window.mini.isHidden()
    shot("mini-expanded.png")
    window._force_quit = True
    if window.tray is not None:
        window.tray.hide()
    window.close()
    app.quit()


QTimer.singleShot(2500, step1_wait)
status = app.exec()
print("exec:", status)
for k, v in STATE.items():
    print(f"{k}: {v}")
