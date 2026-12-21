# -*- coding: utf-8 -*-
"""Проверка интеграции автообновления в интерфейс: статусы, кнопка, трей, события Worker."""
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

from PySide6.QtWidgets import QApplication
from pulse_engine import BonusEngine
import pulse_update

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)

engine = BonusEngine(ROOT)
worker = appmod.Worker(engine)
window = appmod.MainWindow(engine, worker)
window.show()
window.titlebar.btn_gear.setChecked(True)

ZIP_URL = f"https://github.com/{pulse_update.REPO}/releases/download/v9.9.9/{pulse_update.ASSET_ZIP}"
SHA_URL = f"https://github.com/{pulse_update.REPO}/releases/download/v9.9.9/{pulse_update.ASSET_SHA}"

NEWER = {"latest": "9.9.9", "tag": "v9.9.9", "newer": True,
         "zip_url": ZIP_URL, "sha_url": SHA_URL, "size": 1000}
SAME = {"latest": "1.4.0", "tag": "v1.4.0", "newer": False,
        "zip_url": ZIP_URL, "sha_url": SHA_URL, "size": 1000}

results = []
errors = []


def wait_until(cond, timeout=30.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def check(name, cond, extra=""):
    results.append((name, bool(cond), extra))
    if not cond:
        errors.append(f"{name}: {extra}")


def label():
    return window.update_label.text()


def btn():
    return window.btn_update


def run_flow():
    worker.start()
    # 1. ручная проверка: есть новая версия
    answer = {"value": NEWER}

    def fake_check(current=pulse_update.APP_VERSION, timeout=pulse_update.TIMEOUT):
        v = answer["value"]
        if isinstance(v, Exception):
            raise v
        return dict(v)

    orig_check = pulse_update.check_latest
    pulse_update.check_latest = fake_check
    try:
        window._check_updates_now(True)
        check("checking state", window._update_state == "checking", window._update_state)
        check("checking label", label() == "Проверяю обновления…" and not btn().isEnabled(), label())
        ok = wait_until(lambda: window._update_state == "available")
        check("available wait", ok, window._update_state + " / " + label())
        check("available label", label() == "Доступна версия 9.9.9", label())
        check("available btn text", btn().text() == "Установить", btn().text())
        check("not frozen -> disabled", not btn().isEnabled(), btn().isEnabled())
        if window.tray is not None:
            check("tray action text", window.act_update.text() == "Установить обновление 9.9.9",
                  window.act_update.text())
            check("tray action disabled (not frozen)", not window.act_update.isEnabled())
        check("notified once", window._update_notified == "9.9.9", window._update_notified)

        # 2. установка в не-frozen режиме: понятная ошибка, диалог не показывается
        window._install_update()
        check("not frozen error", "только для exe-сборки" in window._update_error, window._update_error)
        check("not frozen label", "только для exe-сборки" in label(), label())
        check("not frozen flash", "только для exe-сборки" in window._footer_flash, window._footer_flash)

        # 3. прогресс скачивания (событие из Worker)
        payload = {"events": [{"type": "update_progress", "done": 512, "total": 1024}],
                   "snapshot": dict(window.snapshot)}
        window._on_worker_result(payload)
        check("progress state", window._update_state == "downloading", window._update_state)
        check("progress label", label() == "Скачиваю обновление… 50%", label())
        check("progress btn", not btn().isEnabled() and btn().text() == "Загрузка…", btn().text())

        # 4. ошибка установки: предложение обновиться остаётся
        payload = {"events": [{"type": "update_error", "message": "Контрольная сумма не совпала — обновление отменено"}],
                   "snapshot": dict(window.snapshot)}
        window._on_worker_result(payload)
        check("install error keeps available", window._update_state == "available", window._update_state)
        check("install error label", "сумм" in label() and btn().text() == "Установить", label() + " / " + btn().text())

        # 5. проверка: обновлений нет (ручная)
        answer["value"] = SAME
        window._check_updates_now(True)
        ok = wait_until(lambda: window._update_state == "latest")
        check("latest wait", ok, window._update_state + " / " + label())
        check("latest label", label() == "Версия 1.4.0 · последняя", label())
        check("latest btn", btn().text() == "Проверить" and btn().isEnabled(), btn().text())
        if window.tray is not None:
            check("tray check text", window.act_update.text() == "Проверить обновления", window.act_update.text())
        check("latest flash", "последняя" in window._footer_flash, window._footer_flash)

        # 6. фоновая проверка без обновлений не трогает подвал
        window._footer_flash = ""
        window._footer_flash_until = 0.0
        answer["value"] = SAME
        window._check_updates_now(False)
        ok = wait_until(lambda: window._update_state == "latest" and window._footer_flash == "")
        check("auto check silent", ok, window._footer_flash)

        # 7. ошибка проверки (ручная)
        answer["value"] = pulse_update.UpdateError("Нет связи с GitHub")
        window._check_updates_now(True)
        ok = wait_until(lambda: window._update_state == "error")
        check("error wait", ok, window._update_state + " / " + label())
        check("error label", label() == "Обновление: Нет связи с GitHub", label())
        check("error btn", btn().text() == "Проверить" and btn().isEnabled(), btn().text())
        check("error flash", "Нет связи с GitHub" in window._footer_flash, window._footer_flash)

        # 8. найдено обновление, затем фоновая ошибка — обновление не теряется
        answer["value"] = NEWER
        window._check_updates_now(True)
        wait_until(lambda: window._update_state == "available")
        answer["value"] = pulse_update.UpdateError("GitHub временно ограничил запросы")
        window._check_updates_now(False)
        time.sleep(0.3)
        ok = wait_until(lambda: window._update_state == "available" and window._update_info is not None, 10.0)
        # (проверка могла ещё не дойти до Worker — ждём, пока info не изменится)
        time.sleep(1.2)
        app.processEvents()
        check("auto error keeps available", window._update_state == "available" and btn().text() == "Установить",
              window._update_state + " / " + btn().text())
        check("auto error did not set error", "ограничил" not in label(), label())

        # 9. готовность обновления: запуск скрипта и мягкий выход
        launched = []
        quit_called = []
        orig_launch = pulse_update.launch_updater
        pulse_update.launch_updater = lambda cmd, pid: launched.append((cmd, pid))
        try:
            window._quit = lambda: quit_called.append(True)
            window._update_info = dict(NEWER)
            window._update_state = "downloading"
            payload = {"events": [{"type": "update_ready", "version": "9.9.9", "apply_cmd": "X:\\update\\apply.cmd"}],
                       "snapshot": dict(window.snapshot)}
            window._on_worker_result(payload)
            check("ready launched", launched == [("X:\\update\\apply.cmd", os.getpid())], repr(launched))
            check("ready state", window._update_state == "installing", window._update_state)
            check("ready label", label() == "Устанавливаю обновление…" and not btn().isEnabled(), label())
            ok = wait_until(lambda: bool(quit_called), 3.0)
            check("ready schedules quit", ok, repr(quit_called))

            # ошибка запуска скрипта — остаёмся в программе с понятным сообщением
            def boom(cmd, pid):
                raise pulse_update.UpdateError("Не удалось запустить обновление")
            pulse_update.launch_updater = boom
            launched.clear()
            quit_called.clear()
            window._update_state = "downloading"
            window._on_worker_result(payload)
            check("launch error state", window._update_state == "available", window._update_state)
            check("launch error label", "Не удалось запустить" in label(), label())
            time.sleep(0.9)
            app.processEvents()
            check("launch error no quit", not quit_called, repr(quit_called))
        finally:
            pulse_update.launch_updater = orig_launch
    finally:
        pulse_update.check_latest = orig_check
        worker.stop()
    window._force_quit = True
    if window.tray is not None:
        window.tray.hide()
    window.close()
    app.quit()


from PySide6.QtCore import QTimer
QTimer.singleShot(1200, run_flow)
status = app.exec()
assert status == 0, status
for name, ok, extra in results:
    print(("OK   " if ok else "FAIL ") + name + ("" if ok else "  -> " + str(extra)))
if errors:
    print("FAILED:", len(errors))
    raise SystemExit(1)
print("update ui tests OK (%d checks)" % len(results))
