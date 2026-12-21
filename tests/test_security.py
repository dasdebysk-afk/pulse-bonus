# -*- coding: utf-8 -*-
"""Защитные тесты Pulse Bonus (без сети): токены, пути, redirect, DPAPI, санитизация state."""
import json
import os
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import requests

import pulse_engine
from pulse_api import (
    ApiError, PulseApi, REFRESH_NONE, REFRESH_OK, REFRESH_REJECTED,
    is_safe_token, validate_path,
)
from pulse_engine import (
    BonusEngine, DEFAULT_SETTINGS, SecretsError, dpapi_protect, dpapi_unprotect,
)

ENTROPY = b"pulse-bonus-freecode-v1"


def _expect_raises(exc_type, fn, *args, **kwargs):
    """Возвращает исключение exc_type; если его нет или тип другой — падает."""
    try:
        fn(*args, **kwargs)
    except exc_type as exc:
        return exc
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"ожидалось {exc_type.__name__}, получено {type(exc).__name__}: {exc}"
        ) from exc
    raise AssertionError(f"ожидалось исключение {exc_type.__name__}")


class _Resp:
    """Минимальная заглушка ответа requests."""

    def __init__(self, status, payload=None, headers=None):
        self.status_code = status
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        if isinstance(self._payload, Exception):
            raise self._payload
        return self._payload


class _RecordingSession:
    """Сессия-заглушка: записывает аргументы request/post и отдаёт заданный ответ/исключение."""

    headers = {}

    def __init__(self, request_outcome=None, post_outcome=None):
        self.request_outcome = request_outcome
        self.post_outcome = post_outcome
        self.request_calls = []
        self.post_calls = []

    def request(self, method, url, **kw):
        self.request_calls.append({"method": method, "url": url, **kw})
        out = self.request_outcome
        if isinstance(out, Exception):
            raise out
        return out

    def post(self, url, **kw):
        self.post_calls.append({"url": url, **kw})
        out = self.post_outcome
        if isinstance(out, Exception):
            raise out
        return out

    def close(self):
        pass


# ======================================================================
# 1. is_safe_token: только допустимые символы, длина 1..8192, только str
# ======================================================================
for good in ("old-access", "fresh", "r", "eyJhbGciOi.eyJzdWI.sig", "a_b-c.d=e+/~", "x" * 8192):
    assert is_safe_token(good) is True, good
for bad in ("", None, "a\r\nX: y", "a b", "токен", 123, "a" * 9000, "a\nb", 'a"b', "a'b", "a;b", "a\tb"):
    assert is_safe_token(bad) is False, bad

# ======================================================================
# 2. validate_path: только относительные пути API
# ======================================================================
for good_path in ("/daily-bonus/status", "/balance", "/daily-bonus/history", "/a_b-c.d/1"):
    assert validate_path(good_path) == good_path, good_path

for bad_path in ("daily-bonus", "//evil", "https://evil.example/x", "/a/../b", "/a b", "", None,
                 "/a\\b", "/x\r\nX: y", "/путь", "../secret", "/a?x=1"):
    _expect_raises(ValueError, validate_path, bad_path)

# ======================================================================
# 3. PulseApi: санитизация токенов, валидация пути, redirect, Authorization
# ======================================================================
# небезопасные токены при создании заменяются на пустые строки
api_bad = PulseApi("a\r\nX: y", "bad token", timeout=1)
assert api_bad.access == "" and api_bad.refresh == "", (api_bad.access, api_bad.refresh)
api_bad2 = PulseApi(123, None, timeout=1)
assert api_bad2.access == "" and api_bad2.refresh == ""
# валидные токены сохраняются как есть
api_ok = PulseApi("old-access", "r", timeout=1)
assert api_ok.access == "old-access" and api_ok.refresh == "r"

# _request с невалидным путём → ValueError, сессия не вызывается
api_p = PulseApi("old-access", "r", timeout=1)
sess_p = _RecordingSession(request_outcome=_Resp(200, {"data": {}}))
api_p.session = sess_p
_expect_raises(ValueError, api_p._request, "GET", "https://evil.example/x")
_expect_raises(ValueError, api_p._request, "GET", "//evil")
_expect_raises(ValueError, api_p._request, "GET", "/a/../b")
assert sess_p.request_calls == [], sess_p.request_calls

# _request на 200: allow_redirects=False всегда, Authorization уходит для валидного токена
sess_ok = _RecordingSession(request_outcome=_Resp(200, {"data": {"ok": True}}))
api_p.session = sess_ok
assert api_p._request("GET", "/balance") == {"data": {"ok": True}}
assert len(sess_ok.request_calls) == 1
call_ok = sess_ok.request_calls[0]
assert call_ok.get("allow_redirects") is False, call_ok
assert (call_ok.get("headers") or {}).get("Authorization") == "Bearer old-access", call_ok

# небезопасный access (выставлен в обход __init__) не отправляется в заголовке
sess_noauth = _RecordingSession(request_outcome=_Resp(200, {"data": {}}))
api_p.session = sess_noauth
api_p.access = "a\r\nX-Evil: 1"
api_p._request("GET", "/balance")
assert len(sess_noauth.request_calls) == 1
assert "Authorization" not in (sess_noauth.request_calls[0].get("headers") or {}), sess_noauth.request_calls[0]

# _request на 3xx → ApiError(status=код, data=тело), is_network=False
sess_redir = _RecordingSession(request_outcome=_Resp(302, {"message": "redirect"}))
api_p.access = "old-access"
api_p.session = sess_redir
exc_redir = _expect_raises(ApiError, api_p._request, "GET", "/daily-bonus/status")
assert exc_redir.status == 302, exc_redir.status
assert exc_redir.is_network is False
# тело редиректа можно не парсить (data=None) либо приложить как есть — главное, не принять за успех
assert exc_redir.data in (None, {"message": "redirect"}), exc_redir.data
assert sess_redir.request_calls[0].get("allow_redirects") is False
# 301/307 тоже считаются redirect-ошибкой, а не успехом
for code in (301, 303, 307, 399):
    api_p.session = _RecordingSession(request_outcome=_Resp(code, {"message": "r"}))
    exc_code = _expect_raises(ApiError, api_p._request, "GET", "/balance")
    assert exc_code.status == code and exc_code.is_network is False

# ======================================================================
# 4. try_refresh: небезопасный refresh, небезопасный токен в ответе, redirect
# ======================================================================
# небезопасный refresh → REFRESH_NONE, post не вызывается
api_r = PulseApi("old-access", "old-refresh", timeout=1)
api_r.refresh = "bad refresh\r\n"
sess_none = _RecordingSession()
api_r.session = sess_none
assert api_r.try_refresh() == REFRESH_NONE
assert sess_none.post_calls == [], sess_none.post_calls
assert (api_r.access, api_r.refresh) == ("old-access", "bad refresh\r\n")

# ответ с небезопасным токеном → REFRESH_REJECTED, старые токены не меняются
api_r = PulseApi("old-access", "old-refresh", timeout=1)
sess_rej = _RecordingSession(
    post_outcome=_Resp(200, {"token": "bad token\r\n", "refreshToken": "new-refresh"},
                       {"content-type": "application/json"}))
api_r.session = sess_rej
assert api_r.try_refresh() == REFRESH_REJECTED
assert (api_r.access, api_r.refresh) == ("old-access", "old-refresh"), (api_r.access, api_r.refresh)
# в вызове post есть allow_redirects=False
assert len(sess_rej.post_calls) == 1
assert sess_rej.post_calls[0].get("allow_redirects") is False, sess_rej.post_calls[0]

# валидный ответ → REFRESH_OK, токены обновились
api_r = PulseApi("old-access", "old-refresh", timeout=1)
sess_good = _RecordingSession(
    post_outcome=_Resp(200, {"token": "new-access", "refreshToken": "new-refresh"},
                       {"content-type": "application/json"}))
api_r.session = sess_good
assert api_r.try_refresh() == REFRESH_OK
assert api_r.access == "new-access" and api_r.refresh == "new-refresh"
assert sess_good.post_calls[0].get("allow_redirects") is False, sess_good.post_calls[0]

# небезопасный refreshToken в ответе игнорируется: access обновляется, refresh остаётся прежним
api_r = PulseApi("old-access", "old-refresh", timeout=1)
api_r.session = _RecordingSession(
    post_outcome=_Resp(200, {"token": "new-access", "refreshToken": "bad token\r\n"},
                       {"content-type": "application/json"}))
assert api_r.try_refresh() == REFRESH_OK
assert api_r.access == "new-access" and api_r.refresh == "old-refresh", (api_r.access, api_r.refresh)

# ======================================================================
# 5. SecretsError и DPAPI
# ======================================================================
assert issubclass(SecretsError, RuntimeError)
payload = b'{"access":"a","refresh":"b"}'
blob = dpapi_protect(payload, ENTROPY)
if os.name == "nt":
    # на Windows DPAPI реально шифрует, открытых данных в blob нет
    assert blob != payload and b'"access"' not in blob
assert dpapi_unprotect(blob, ENTROPY) == payload
# мусор не бросает исключение и даёт b""
assert dpapi_unprotect(b"garbage", ENTROPY) == b""
assert dpapi_unprotect(b"", ENTROPY) == b""

# ======================================================================
# 6. _save_tokens: сбой dpapi_protect ничего не портит; успех — шифрует
# ======================================================================
work = tempfile.mkdtemp(prefix="pulse-sec-")
try:
    # 6a) сбой при отсутствии файла: secrets.dat и .tmp не создаются, _saved_tokens не меняется
    dir_new = os.path.join(work, "new")
    os.makedirs(dir_new)
    eng_new = BonusEngine(dir_new)
    eng_new.api.access = "eyJhbGciOi.eyJzdWI.sig"
    eng_new.api.refresh = "eyJrefresh.eyJzdWI.sig"
    orig_protect = pulse_engine.dpapi_protect

    def _boom(data, entropy):
        raise SecretsError("dpapi сломан")

    pulse_engine.dpapi_protect = _boom
    try:
        eng_new._save_tokens()  # исключение не должно выйти наружу
    finally:
        pulse_engine.dpapi_protect = orig_protect
    assert not os.path.exists(eng_new.secrets_path), "secrets.dat не должен создаваться при сбое"
    assert not os.path.exists(eng_new.secrets_path + ".tmp"), ".tmp не должен оставаться"
    assert eng_new._saved_tokens == ("", ""), eng_new._saved_tokens

    # 6b) сбой при существующем файле: старый secrets.dat не перезаписывается
    dir_old = os.path.join(work, "old")
    os.makedirs(dir_old)
    eng_old = BonusEngine(dir_old)
    eng_old.api.access = "eyJold.eyJzdWI.sig"
    eng_old.api.refresh = "eyJoldrefresh.eyJzdWI.sig"
    orig_protect = pulse_engine.dpapi_protect
    eng_old._save_tokens()
    old_blob = open(eng_old.secrets_path, "rb").read()
    assert old_blob and b"eyJ" not in old_blob
    saved_before = eng_old._saved_tokens
    assert saved_before == ("eyJold.eyJzdWI.sig", "eyJoldrefresh.eyJzdWI.sig")
    # меняем токены в памяти и снова роняем dpapi_protect
    eng_old.api.access = "eyJnew.eyJzdWI.sig"
    eng_old.api.refresh = "eyJnewrefresh.eyJzdWI.sig"
    pulse_engine.dpapi_protect = _boom
    try:
        eng_old._save_tokens()
    finally:
        pulse_engine.dpapi_protect = orig_protect
    assert open(eng_old.secrets_path, "rb").read() == old_blob, "старый secrets.dat изменён"
    assert not os.path.exists(eng_old.secrets_path + ".tmp")
    assert eng_old._saved_tokens == saved_before, eng_old._saved_tokens

    # 6c) успешное сохранение: файл зашифрован (нет b"eyJ", не JSON), .tmp нет
    dir_ok = os.path.join(work, "ok")
    os.makedirs(dir_ok)
    eng_ok = BonusEngine(dir_ok)
    tok_access = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c"
    tok_refresh = "eyJhbGciOiJIUzI1NiJ9.eyJyZWYiOiIxIn0.abcdefghijklmnopqrstuv"
    eng_ok.api.access = tok_access
    eng_ok.api.refresh = tok_refresh
    eng_ok._save_tokens()
    assert os.path.exists(eng_ok.secrets_path)
    raw_secret = open(eng_ok.secrets_path, "rb").read()
    assert raw_secret
    assert b"eyJ" not in raw_secret, "в secrets.dat найден открытый JWT"
    assert tok_access.encode() not in raw_secret and tok_refresh.encode() not in raw_secret
    json_failed = False
    try:
        json.loads(raw_secret.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        json_failed = True
    assert json_failed, "secrets.dat не должен быть открытым JSON"
    assert not os.path.exists(eng_ok.secrets_path + ".tmp"), ".tmp должен быть удалён после replace"
    assert eng_ok._saved_tokens == (tok_access, tok_refresh)
    # новый экземпляр на том же каталоге восстанавливает токены через _load_tokens
    eng_restore = BonusEngine(eng_ok.base_dir)
    assert eng_restore.api.access == "" and eng_restore.api.refresh == ""
    eng_restore._load_tokens()
    assert eng_restore.api.access == tok_access, eng_restore.api.access
    assert eng_restore.api.refresh == tok_refresh, eng_restore.api.refresh
    assert eng_restore._saved_tokens == (tok_access, tok_refresh)

    # ================================================================
    # 7. Санитизация state.json
    # ================================================================
    # 7a) «ядовитый» state: все поля неверных типов → безопасные значения по умолчанию
    dir_poison = os.path.join(work, "poison")
    os.makedirs(dir_poison)
    poison = {
        "settings": {"auto_claim": "yes", "theme": "<script>", "evil": 1, "notify": 0,
                     "sound": "true", "start_minimized": 1},
        "history": "x",
        "cards": [1, 2],
        "next_at": "abc",
        "last_claim_at": True,
        "claimed_today_at": "123",
        "last_reward": 123,
        "claimed_today_text": {"x": 1},
        "balance": True,
        "autostart_touched": "yes",
        "hack": True,
    }
    with open(os.path.join(dir_poison, "state.json"), "w", encoding="utf-8") as fh:
        json.dump(poison, fh, ensure_ascii=False)
    eng_p = BonusEngine(dir_poison)
    st_p = eng_p.state
    settings_p = st_p["settings"]
    assert "evil" not in settings_p, settings_p
    assert set(settings_p) == set(DEFAULT_SETTINGS), settings_p
    assert settings_p["auto_claim"] is True, settings_p["auto_claim"]      # "yes" отклонён → default
    assert settings_p["notify"] is True, settings_p["notify"]              # 0 (int) отклонён → default
    assert settings_p["sound"] is True and settings_p["start_minimized"] is True
    assert type(settings_p["sound"]) is bool and type(settings_p["start_minimized"]) is bool
    assert settings_p["theme"] == DEFAULT_SETTINGS["theme"], settings_p["theme"]
    assert st_p["history"] == [], st_p["history"]
    assert st_p["cards"] == [False, False, False], st_p["cards"]
    assert st_p["next_at"] is None, st_p["next_at"]
    assert st_p["last_claim_at"] is None, st_p["last_claim_at"]            # True (bool) отклонён
    assert st_p["claimed_today_at"] is None, st_p["claimed_today_at"]
    assert st_p["last_reward"] == "", st_p["last_reward"]
    assert st_p["claimed_today_text"] == "", st_p["claimed_today_text"]
    assert st_p["balance"] is None, st_p["balance"]                        # True (bool) отклонён
    assert not st_p.get("autostart_touched", False), st_p.get("autostart_touched")
    assert "autostart_touched" not in st_p or isinstance(st_p["autostart_touched"], bool)
    assert "hack" not in st_p, list(st_p)

    # 7b) дополнительные ловушки: карточки с int вместо bool, неверная длина, тема с недопустимыми символами
    dir_traps = os.path.join(work, "traps")
    os.makedirs(dir_traps)
    traps = {
        "settings": {"theme": "My Theme!"},
        "cards": [1, 0, 0],
        "history": [{"ts": 1, "text": "ok", "rarity": "common"}, "not-a-dict", 42] + [{"ts": i} for i in range(60)],
        "balance": 0,
        "autostart_touched": 1,
    }
    with open(os.path.join(dir_traps, "state.json"), "w", encoding="utf-8") as fh:
        json.dump(traps, fh, ensure_ascii=False)
    eng_t = BonusEngine(dir_traps)
    assert eng_t.state["settings"]["theme"] == DEFAULT_SETTINGS["theme"], eng_t.state["settings"]["theme"]
    assert eng_t.state["cards"] == [False, False, False], eng_t.state["cards"]  # 1/0 — не bool
    hist_t = eng_t.state["history"]
    assert isinstance(hist_t, list) and len(hist_t) <= 50, len(hist_t) if isinstance(hist_t, list) else hist_t
    assert all(isinstance(item, dict) for item in hist_t)
    assert eng_t.state["balance"] == 0, eng_t.state["balance"]             # 0 — валидное число
    assert not eng_t.state.get("autostart_touched", False)

    # неверная длина cards → [False, False, False]
    dir_cards = os.path.join(work, "cards")
    os.makedirs(dir_cards)
    with open(os.path.join(dir_cards, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({"cards": [True, False]}, fh)
    assert BonusEngine(dir_cards).state["cards"] == [False, False, False]
    with open(os.path.join(dir_cards, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({"cards": "nope"}, fh)
    assert BonusEngine(dir_cards).state["cards"] == [False, False, False]

    # 7c) валидные значения должны сохраниться
    dir_valid = os.path.join(work, "valid")
    os.makedirs(dir_valid)
    valid = {
        "settings": {"auto_claim": False, "notify": False, "sound": False,
                     "start_minimized": False, "theme": "midnight_2-x", "evil": 1},
        "history": [{"ts": 1700000000.0, "text": "Баланс +7 ₽", "rarity": "common"}],
        "cards": [True, False, True],
        "next_at": 1800000000.5,
        "last_claim_at": 1700000000,
        "claimed_today_at": 1700000001.25,
        "last_reward": "Баланс +12 ₽",
        "claimed_today_text": "Баланс +12 ₽",
        "balance": 214.8,
        "autostart_touched": True,
        "hack": True,
    }
    with open(os.path.join(dir_valid, "state.json"), "w", encoding="utf-8") as fh:
        json.dump(valid, fh, ensure_ascii=False)
    eng_v = BonusEngine(dir_valid)
    st_v = eng_v.state
    assert st_v["settings"]["auto_claim"] is False and st_v["settings"]["notify"] is False
    assert st_v["settings"]["sound"] is False and st_v["settings"]["start_minimized"] is False
    assert st_v["settings"]["theme"] == "midnight_2-x", st_v["settings"]["theme"]
    assert "evil" not in st_v["settings"]
    assert st_v["history"] == valid["history"], st_v["history"]
    assert st_v["cards"] == [True, False, True], st_v["cards"]
    assert st_v["next_at"] == 1800000000.5 and st_v["last_claim_at"] == 1700000000
    assert st_v["claimed_today_at"] == 1700000001.25
    assert st_v["last_reward"] == "Баланс +12 ₽" and st_v["claimed_today_text"] == "Баланс +12 ₽"
    assert st_v["balance"] == 214.8
    assert st_v.get("autostart_touched") is True, st_v.get("autostart_touched")
    assert "hack" not in st_v, list(st_v)
    # целое число в balance тоже допустимо
    dir_int = os.path.join(work, "int-balance")
    os.makedirs(dir_int)
    with open(os.path.join(dir_int, "state.json"), "w", encoding="utf-8") as fh:
        json.dump({"balance": 7, "next_at": 123}, fh)
    eng_i = BonusEngine(dir_int)
    assert eng_i.state["balance"] == 7 and eng_i.state["next_at"] == 123

    # 7d) битый JSON и не-dict → дефолтное состояние, без исключений
    for idx, text in enumerate(("{not json", "[1, 2, 3]", '"строка"', "null", "", '{"settings": "oops"}')):
        dir_bad = os.path.join(work, f"bad{idx}")
        os.makedirs(dir_bad)
        with open(os.path.join(dir_bad, "state.json"), "w", encoding="utf-8") as fh:
            fh.write(text)
        eng_b = BonusEngine(dir_bad)  # не должно бросать
        st_b = eng_b.state
        assert st_b["settings"] == DEFAULT_SETTINGS, (text, st_b["settings"])
        assert st_b["history"] == [] and st_b["cards"] == [False, False, False]
        assert st_b["next_at"] is None and st_b["balance"] is None and st_b["last_reward"] == ""

    # ================================================================
    # 8. save(): атомарная запись через os.replace, без .tmp, валидный JSON
    # ================================================================
    dir_save = os.path.join(work, "save")
    os.makedirs(dir_save)
    eng_s = BonusEngine(dir_save)
    eng_s.state["last_reward"] = "Первый"
    eng_s.state["balance"] = 1.5
    eng_s.save()
    state_file = os.path.join(dir_save, "state.json")
    assert os.path.exists(state_file)
    assert not os.path.exists(state_file + ".tmp"), ".tmp остался после save"
    with open(state_file, "r", encoding="utf-8") as fh:
        saved1 = json.load(fh)
    assert saved1["last_reward"] == "Первый" and saved1["balance"] == 1.5

    # второе сохранение заменяет старый файл новым содержимым; ловим вызов os.replace
    orig_replace = pulse_engine.os.replace
    replace_calls = []

    def _spy_replace(src, dst):
        replace_calls.append((src, dst))
        return orig_replace(src, dst)

    eng_s.state["last_reward"] = "Второй"
    eng_s.state["balance"] = 214.8
    pulse_engine.os.replace = _spy_replace
    try:
        eng_s.save()
    finally:
        pulse_engine.os.replace = orig_replace
    assert replace_calls == [(state_file + ".tmp", state_file)], replace_calls
    assert not os.path.exists(state_file + ".tmp"), ".tmp остался после второго save"
    with open(state_file, "r", encoding="utf-8") as fh:
        saved2 = json.load(fh)
    assert saved2["last_reward"] == "Второй" and saved2["balance"] == 214.8
    # новый экземпляр видит именно обновлённые данные
    assert BonusEngine(dir_save).state["last_reward"] == "Второй"
    assert sorted(os.listdir(dir_save)) == ["state.json"], os.listdir(dir_save)

    # ================================================================
    # 9. Smoke: конструктор BonusEngine работает в tempdir и не ходит в сеть
    # ================================================================
    dir_smoke = os.path.join(work, "smoke")
    os.makedirs(dir_smoke)
    orig_request = requests.Session.request
    orig_post = requests.Session.post

    def _net_boom(*args, **kwargs):
        raise AssertionError("конструктор BonusEngine не должен делать сетевых вызовов")

    requests.Session.request = _net_boom
    requests.Session.post = _net_boom
    try:
        eng_sm = BonusEngine(dir_smoke)
    finally:
        requests.Session.request = orig_request
        requests.Session.post = orig_post
    assert eng_sm.state["settings"] == DEFAULT_SETTINGS
    assert eng_sm.state["cards"] == [False, False, False] and eng_sm.state["history"] == []
    assert eng_sm.snapshot()["need_login"] is False
finally:
    import shutil
    shutil.rmtree(work, ignore_errors=True)

print("security tests OK")
