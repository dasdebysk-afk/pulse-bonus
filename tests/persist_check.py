# -*- coding: utf-8 -*-
"""Проверка, что вход/данные сайта сохраняются между запусками встроенного браузера.

Запуск: python tests/persist_check.py write   — открывает сайт, ставит метки, выходит
        python tests/persist_check.py read    — новый процесс: проверяет, что метки на месте
"""
import importlib.machinery
import importlib.util
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)
os.chdir(ROOT)
MODE = sys.argv[1] if len(sys.argv) > 1 else "read"

loader = importlib.machinery.SourceFileLoader("pulsebonus_app", os.path.join(ROOT, "PulseBonus.pyw"))
spec = importlib.util.spec_from_loader("pulsebonus_app", loader)
appmod = importlib.util.module_from_spec(spec)
loader.exec_module(appmod)

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402
from pulse_engine import BonusEngine  # noqa: E402

app = QApplication(sys.argv)
app.setQuitOnLastWindowClosed(False)
engine = BonusEngine(ROOT)
worker = appmod.Worker(engine)
window = appmod.MainWindow(engine, worker)
window.show()
window.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

JS_READ = r"""
(() => {
  const names = document.cookie.split(';').map(s => s.trim().split('=')[0]).filter(Boolean);
  const ls = [];
  try { for (let i = 0; i < localStorage.length; i++) ls.push(localStorage.key(i)); } catch (e) {}
  const items = [...document.querySelectorAll('a,button')].map(e => (e.textContent || '').trim());
  return JSON.stringify({
    cookie_names: names,
    ls_keys: ls,
    has_token: !!localStorage.getItem('token'),
    has_refresh: !!localStorage.getItem('refreshToken'),
    login_link: items.some(t => /^(авторизация|войти)$/i.test(t)),
    logout_link: items.some(t => /^(выйти|выход)$/i.test(t)),
  });
})()
"""
JS_CLEAR = r"""
(() => {
  localStorage.removeItem('pb_persist_test');
  document.cookie = 'pb_persist_cookie=; max-age=0; path=/';
  return 'cleared';
})()
"""
JS_WRITE = r"""
(() => {
  localStorage.setItem('pb_persist_test', 'saved-by-pulse-bonus');
  document.cookie = 'pb_persist_cookie=1; max-age=31536000; path=/; SameSite=Lax';
  return 'ok';
})()
"""


def start():
    window._open_browser("https://pulsevisuals.pro/")
    view = window.browser.view
    view.loadFinished.connect(lambda ok: QTimer.singleShot(2500, lambda: run_js(ok)))


def run_js(ok):
    view = window.browser.view
    if MODE == "write":
        view.page().runJavaScript(JS_WRITE, lambda _r: read_back())
    elif MODE == "clear":
        view.page().runJavaScript(JS_CLEAR, lambda _r: read_back())
    else:
        read_back()


def read_back():
    view = window.browser.view
    view.page().runJavaScript(JS_READ, report)


OUT = {}


def report(res):
    data = json.loads(res) if res else {}
    OUT.update({
        "mode": MODE,
        "cookie_names": data.get("cookie_names"),
        "ls_keys": data.get("ls_keys"),
        "has_token": data.get("has_token"),
        "has_refresh": data.get("has_refresh"),
        "login_link": data.get("login_link"),
        "logout_link": data.get("logout_link"),
    })
    # даём браузеру время записать данные, затем выходим штатно, как по кнопке «Выход»
    QTimer.singleShot(2500 if MODE in ("write", "clear") else 200, finish)


def finish():
    window._quit()


QTimer.singleShot(2000, start)
status = app.exec()
print("RESULT " + json.dumps(OUT, ensure_ascii=False))
