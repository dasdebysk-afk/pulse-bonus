# -*- coding: utf-8 -*-
"""Юнит-тесты движка Pulse Bonus (без сети)."""
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import requests

from pulse_api import (
    ApiError, PulseApi, REFRESH_NETWORK, REFRESH_NONE, REFRESH_OK, REFRESH_REJECTED,
    card_is_paid, pick_card_index,
)
from pulse_engine import (
    BonusEngine, DAY, dpapi_protect, dpapi_unprotect, fmt_hms, fmt_money, human_time,
    reward_to_text, token_exp,
)

# --- форматирование ---
assert fmt_hms(0) == "00:00:00"
assert fmt_hms(59) == "00:00:59"
assert fmt_hms(3661) == "01:01:01"
assert fmt_hms(-10) == "00:00:00"
assert fmt_money(7) == "7 ₽"
assert fmt_money(214.8) == "214,80 ₽"
assert fmt_money(None) == "—"
assert reward_to_text({"type": "balance", "details": {"amount": 7}}) == "Баланс +7 ₽"
assert reward_to_text({"type": "promo", "details": {"discount": 10}}) == "Промокод на скидку 10%"
assert reward_to_text({"type": "promo", "details": {"code": "PULSE10", "discount": 10}}) == "Промокод PULSE10 (−10%)"
assert reward_to_text({"type": "subscription", "details": {"days": 3}}) == "Подписка на 3 дн."
assert reward_to_text({"type": "freeze", "details": {}}) == "Заморозка подписки"
assert reward_to_text({"type": "key", "details": {"days": 7}}) == "Ключ на 7 дн."
assert reward_to_text({"type": "cosmetic", "details": {"name": "Неон"}}) == "Косметика: Неон"
assert reward_to_text(None) == ""

# --- выбор карточки ---
assert pick_card_index({"cards": [None, None, None]}) == 0
assert pick_card_index({"cards": [{"opened": True}, {"opened": False}, {"opened": False}]}) == 1
assert pick_card_index({"cards": [{"opened": True}, {"opened": True}, {"opened": False}]}) == 2
assert pick_card_index({"cards": [{"opened": True}, {"opened": True}, {"opened": True}]}) == 0
# платные карточки («Открыть · 29 ₽») пропускаются
assert pick_card_index({"cards": [{"opened": False, "price": 29}, {"opened": False}, {"opened": False}]}) == 1
assert pick_card_index({"cards": [{"opened": True}, {"opened": False, "paid": True}, {"opened": False}]}) == 2
assert pick_card_index({"cards": [{"opened": False, "price": "29 ₽"}, {"opened": False, "label": "Открыть за 29 ₽"}]}) == 0
assert card_is_paid({"price": 0}) is False and card_is_paid({"price": "0 ₽"}) is False
assert card_is_paid({"paid": False}) is False and card_is_paid({"opened": True}) is False
assert card_is_paid({"price": "29 ₽"}) is True and card_is_paid({"paid": True}) is True
assert card_is_paid({"title": "Открыть платную карточку"}) is True
# L2: «рубли» без цены и JSON-флаги 1/0 не должны путать предохранитель
assert card_is_paid({"title": "Баланс в рублях"}) is False
assert card_is_paid({"description": "Начисление рублей на баланс"}) is False
assert card_is_paid({"label": "Открыть · 29 ₽"}) is True
assert card_is_paid({"note": "Доплата 15 руб."}) is True
assert card_is_paid({"paid": 1}) is True and card_is_paid({"paid": 0}) is False
assert card_is_paid({"isPaid": 1}) is True and card_is_paid({"isPaid": False}) is False

# --- время ---
now = time.time()
assert human_time(now).startswith("Сегодня, ")
assert human_time(now - 86400).startswith("Вчера, ")
assert len(human_time(now - 10 * 86400).split(".")) == 3
assert token_exp("not-a-token") == 0.0

# --- DPAPI ---
blob = dpapi_protect(b'{"access":"a","refresh":"b"}', b"pulse-bonus-freecode-v1")
assert blob != b'{"access":"a","refresh":"b"}'
assert dpapi_unprotect(blob, b"pulse-bonus-freecode-v1") == b'{"access":"a","refresh":"b"}'
assert dpapi_unprotect(b"garbage", b"pulse-bonus-freecode-v1") in (b"", b"garbage")


class FakeApi:
    def __init__(self):
        self.access = "a"
        self.refresh = "r"
        self.claim_error = None
        self.claim_calls = []
        self.status_calls = 0
        self.can_claim = False

    def status(self):
        self.status_calls += 1
        return {"success": True, "data": {
            "canClaim": self.can_claim, "timeUntilNext": 3600 * 1000,
            "cards": [{"opened": True, "reward": {"type": "balance", "details": {"amount": 7}, "rarity": "common"}},
                      {"opened": False, "reward": None}, {"opened": False, "reward": None}],
            "paidOpensRemaining": 0, "purchasePrice": 29,
        }}

    def claim(self, idx):
        self.claim_calls.append(idx)
        if self.claim_error is not None:
            raise self.claim_error
        return {"success": True, "data": {
            "reward": {"type": "balance", "details": {"amount": 12}, "rarity": "rare"}}}

    def balance(self):
        return {"success": True, "data": {"balance": 214.8}}

    def history(self, page=1, limit=5):
        return {"success": True, "data": [{
            "reward_rarity": "common", "reward_type": "balance", "reward_details": {"amount": 7},
            "claimed_at": "2026-12-20T06:03:20.000Z", "card_index": 0,
        }]}


with tempfile.TemporaryDirectory() as tmp:
    # 1) ожидание
    eng = BonusEngine(tmp)
    eng.api = FakeApi()
    now = time.time()
    events = []
    eng._apply_status(eng.api.status()["data"], now, events)
    assert events == [], events
    assert eng.state["can_claim"] is False
    assert abs(eng.state["next_at"] - (now + 3600)) < 1
    assert eng.state["cards"] == [True, False, False]
    snap = eng.snapshot()
    assert 3590 < snap["left"] <= 3601, snap["left"]
    assert snap["left_text"] in ("00:59:59", "01:00:00"), snap["left_text"]

    # 2) карточка доступна -> событие ready
    data = eng.api.status()["data"]
    data["canClaim"] = True
    events = []
    eng._apply_status(data, now, events)
    assert events == [{"type": "ready"}], events
    assert eng.state["can_claim"] is True
    assert eng.snapshot()["can_claim"] is True

    # 3) получение бонуса
    eng.status_data = data
    events = []
    eng._claim(events)
    assert eng.api.claim_calls == [1], eng.api.claim_calls      # первая закрытая карточка
    assert events == [{"type": "claimed", "text": "Баланс +12 ₽", "rarity": "rare"}], events
    assert eng.state["can_claim"] is False
    assert eng.state["last_reward"] == "Баланс +12 ₽"
    assert abs(eng.state["next_at"] - (time.time() + DAY)) < 3
    snap = eng.snapshot()
    assert snap["claimed_today"] is True
    assert snap["claimed_today_text"] == "Баланс +12 ₽"
    assert snap["history"] == [] or snap["history"][0]["text"] == "Баланс +7 ₽"

    # 4) баланс и история
    eng._refresh_balance([])
    eng._refresh_history([])
    snap = eng.snapshot()
    assert snap["balance_text"] == "214,80 ₽"
    assert snap["history"][0]["text"] == "Баланс +7 ₽"
    # 06:03 UTC -> 14:03 по местному времени; день зависит от текущей даты
    assert snap["history"][0]["when"].endswith("14:03"), snap["history"][0]["when"]

    # 5) настройки сохраняются
    eng.update_setting("auto_claim", False)
    eng2 = BonusEngine(tmp)
    assert eng2.settings["auto_claim"] is False
    assert eng2.state["last_reward"] == "Баланс +12 ₽"

    # 6) отказ 403 при получении
    eng3 = BonusEngine(os.path.join(tmp, "e3"))
    eng3.api = FakeApi()
    eng3.api.claim_error = ApiError("Нужна подписка на @pulsevisuals", 403)
    eng3.status_data = eng3.api.status()["data"]
    events = []
    eng3._claim(events)
    assert events and events[0]["type"] == "claim_failed" and events[0]["status"] == 403, events
    assert eng3.snapshot()["claim_error"] == "Нужна подписка на @pulsevisuals"
    assert eng3.snapshot()["can_claim"] is False

    # 7) claimed_today берётся из истории, если локальной записи нет
    eng4 = BonusEngine(os.path.join(tmp, "e4"))
    eng4.api = FakeApi()
    eng4._refresh_history([])
    snap4 = eng4.snapshot()
    assert snap4["last_reward"] == "Баланс +7 ₽"
    assert snap4["history"][0]["text"] == "Баланс +7 ₽"
    assert snap4["need_login"] is False

    # 8) предохранитель: платную карточку движок не открывает даже при canClaim
    eng5 = BonusEngine(os.path.join(tmp, "e5"))
    eng5.api = FakeApi()
    eng5.status_data = {
        "canClaim": True,
        "cards": [{"opened": False, "price": 29, "label": "Открыть за 29 ₽"},
                  {"opened": False, "price": 29}, {"opened": False, "price": 29}],
    }
    events = []
    eng5._claim(events)
    assert eng5.api.claim_calls == [], eng5.api.claim_calls
    assert events and events[0]["type"] == "claim_failed", events
    assert eng5.snapshot()["claim_error"]
    assert eng5._next_claim_try_at > time.time() + 100

    # 9) сетевая ошибка при получении: событие claim_failed, ошибка в снапшоте, backoff 5 → 15 с
    eng6 = BonusEngine(os.path.join(tmp, "e6"))
    eng6.api = FakeApi()
    eng6.api.claim_error = ApiError("нет связи с сайтом: boom", 0)
    data6 = eng6.api.status()["data"]
    data6["canClaim"] = True
    eng6.status_data = data6
    eng6._apply_status(data6, time.time(), [])
    events = []
    eng6._claim(events)
    assert events and events[0]["type"] == "claim_failed" and events[0]["status"] == 0, events
    assert "Нет связи" in events[0]["message"], events
    snap6 = eng6.snapshot()
    assert snap6["claim_error"] and snap6["claiming"] is False and snap6["can_claim"] is True
    pause1 = eng6._next_claim_try_at - time.time()
    assert 3 < pause1 <= 5.1, pause1
    assert 3 < eng6.status_valid_until - time.time() <= 5.1
    events = []
    eng6._claim(events)
    pause2 = eng6._next_claim_try_at - time.time()
    assert 13 < pause2 <= 15.1, pause2
    # успешная попытка сбрасывает предохранитель и ошибку
    eng6.api.claim_error = None
    events = []
    eng6._claim(events)
    assert events and events[0]["type"] == "claimed", events
    assert eng6._claim_fail_count == 0 and eng6._next_claim_try_at == 0.0
    assert eng6.snapshot()["claim_error"] == ""

    # 10) 409 «уже открыта»: без долбёжки API — пауза и мягкое событие claim_retry
    eng7 = BonusEngine(os.path.join(tmp, "e7"))
    eng7.api = FakeApi()
    eng7.api.claim_error = ApiError("Card already opened", 409)
    eng7.status_data = eng7.api.status()["data"]
    events = []
    eng7._claim(events)
    assert events and events[0]["type"] == "claim_retry" and events[0]["status"] == 409, events
    assert eng7._next_claim_try_at - time.time() > 3
    assert eng7.status_valid_until - time.time() <= 5.1

    # 11) классификация refresh: сеть/отказ/успех
    class _Resp:
        def __init__(self, status, payload=None, headers=None):
            self.status_code = status
            self._payload = payload
            self.headers = headers or {}

        def json(self):
            if isinstance(self._payload, Exception):
                raise self._payload
            return self._payload

    class _PostSession:
        headers = {}

        def __init__(self, outcome):
            self.outcome = outcome

        def post(self, *a, **k):
            if isinstance(self.outcome, Exception):
                raise self.outcome
            return self.outcome

        def close(self):
            pass

    api = PulseApi("", "", timeout=1)
    assert api.try_refresh() == REFRESH_NONE
    api.refresh = "r"
    api.session = _PostSession(requests.ConnectionError("no net"))
    assert api.try_refresh() == REFRESH_NETWORK
    api.session = _PostSession(_Resp(503, {}))
    assert api.try_refresh() == REFRESH_NETWORK
    # M6: rate limit / таймаут — временная пауза, а не «сессия мертва»
    for status in (408, 425, 429):
        api.session = _PostSession(_Resp(status, {"message": "slow down"}))
        assert api.try_refresh() == REFRESH_NETWORK, status
    api.session = _PostSession(_Resp(401, {"message": "bad"}))
    assert api.try_refresh() == REFRESH_REJECTED
    # 200 с HTML (заглушка провайдера) — сеть, а не отказ; битый JSON с application/json — отказ
    api.session = _PostSession(_Resp(200, ValueError("not json"), {"content-type": "text/html"}))
    assert api.try_refresh() == REFRESH_NETWORK
    api.session = _PostSession(_Resp(200, ValueError("not json"), {"Content-Type": "application/json"}))
    assert api.try_refresh() == REFRESH_REJECTED
    api.session = _PostSession(_Resp(200, {"token": "new-access", "refreshToken": "new-refresh"}))
    assert api.try_refresh() == REFRESH_OK
    assert api.access == "new-access" and api.refresh == "new-refresh"

    # 12) сетевая ошибка refresh — это не «нужен вход»: браузеры не сканируем
    class RefreshApi(FakeApi):
        def __init__(self, result):
            super().__init__()
            self.result = result
            self.access = ""
            self.calls = 0

        def try_refresh(self):
            self.calls += 1
            return self.result

    eng8 = BonusEngine(os.path.join(tmp, "e8"))
    eng8.api = RefreshApi(REFRESH_NETWORK)
    scanned = []
    eng8._adopt_browser_tokens = lambda force=False: scanned.append(1) or False
    events = eng8.poll(force=True)
    assert eng8.token_status == "error" and scanned == [], (eng8.token_status, scanned)
    assert not any(e.get("type") == "need_login" for e in events), events
    assert eng8.snapshot()["need_login"] is False

    eng9 = BonusEngine(os.path.join(tmp, "e9"))
    eng9.api = RefreshApi(REFRESH_REJECTED)
    eng9._adopt_browser_tokens = lambda force=False: False
    events = eng9.poll(force=True)
    assert any(e.get("type") == "need_login" for e in events), events
    assert eng9.snapshot()["need_login"] is True

    # 13) честное время синхронизации: last_sync меняется только после успешного ответа статуса
    eng10 = BonusEngine(os.path.join(tmp, "e10"))
    eng10.api = FakeApi()
    assert eng10.snapshot()["last_sync"] == 0
    eng10.poll(force=True)
    sync1 = eng10.snapshot()["last_sync"]
    assert sync1 > 0
    eng10.api.status = lambda: (_ for _ in ()).throw(ApiError("нет связи с сайтом: down", 0))
    eng10.status_valid_until = 0
    eng10.poll(force=True)
    assert eng10.snapshot()["last_sync"] == sync1
    assert eng10.snapshot()["error"]

    # 14) пауза после неудачной попытки: статус не опрашивается каждую секунду, ждём окончания backoff
    eng11 = BonusEngine(os.path.join(tmp, "e11"))
    eng11.api = FakeApi()
    eng11.api.can_claim = True
    eng11.api.claim_error = ApiError("нет связи с сайтом: boom", 0)
    events = eng11.poll(force=True)
    assert any(e["type"] == "claim_failed" for e in events), events
    calls_after_fail = eng11.api.status_calls
    assert len(eng11.api.claim_calls) == 1
    events = eng11.poll(force=False)
    assert events == [], events
    assert eng11.api.status_calls == calls_after_fail, "во время паузы статус дёргать нельзя"
    assert len(eng11.api.claim_calls) == 1
    # пауза вышла — снова читаем статус и пробуем получить
    eng11._next_claim_try_at = time.time() - 0.1
    eng11.status_valid_until = time.time() - 0.1
    eng11.poll(force=False)
    assert eng11.api.status_calls == calls_after_fail + 1
    assert len(eng11.api.claim_calls) == 2

    # 15) M1: ручная проверка снимает паузу после неудачной попытки и пробует снова
    assert eng11._next_claim_try_at > time.time()
    eng11.manual_poll()
    assert eng11._next_claim_try_at == 0.0 and eng11._claim_fail_count == 0
    eng11.api.claim_error = None
    events = eng11.poll(force=False)
    assert any(e["type"] == "claimed" for e in events), events
    assert len(eng11.api.claim_calls) == 3

    # 16) M2: если бесплатной закрытой карточки нет, claim не уходит даже на индекс 0
    eng12 = BonusEngine(os.path.join(tmp, "e12"))
    eng12.api = FakeApi()
    eng12.status_data = {"canClaim": True, "cards": [{"opened": True}, {"opened": False, "price": 29}]}
    events = []
    eng12._claim(events)
    assert eng12.api.claim_calls == [], eng12.api.claim_calls
    assert events and events[0]["type"] == "claim_failed", events
    assert "Нет бесплатной" in events[0]["message"]
    assert eng12._next_claim_try_at > time.time() + 100
    # булев формат карточек: [True, False, False] — индекс 1 валиден, [True, True, True] — отказ
    eng12.api = FakeApi()
    eng12.status_data = {"canClaim": True, "cards": [True, False, False]}
    events = []
    eng12._claim(events)
    assert eng12.api.claim_calls == [1], eng12.api.claim_calls
    eng12.api = FakeApi()
    eng12.status_data = {"canClaim": True, "cards": [True, True, True]}
    events = []
    eng12._claim(events)
    assert eng12.api.claim_calls == [] and events and events[0]["type"] == "claim_failed", events

    # 17) M4: 401 без возможности восстановить сессию — сразу «Нужен вход», без ложной «нет связи»
    class AuthFailApi(FakeApi):
        def status(self):
            self.status_calls += 1
            raise ApiError("Unauthorized", 401)

    eng13 = BonusEngine(os.path.join(tmp, "e13"))
    eng13.api = AuthFailApi()
    eng13._adopt_browser_tokens = lambda force=False: False
    events = eng13.poll(force=True)
    assert any(e.get("type") == "need_login" for e in events), events
    assert not any(e.get("type") == "error" for e in events), events
    snap13 = eng13.snapshot()
    assert snap13["need_login"] is True and snap13["error"] == "", snap13
    assert eng13.api.access == "" and eng13.status_valid_until > time.time() + 20
    # повторный опрос в окне 30 с не дёргает сайт
    calls13 = eng13.api.status_calls
    assert eng13.poll(force=False) == [] and eng13.api.status_calls == calls13

    # 18) M4: 401, но сессия подхвачена из браузера — без ошибки, следующий опрос сразу
    eng14 = BonusEngine(os.path.join(tmp, "e14"))
    eng14.api = AuthFailApi()

    def _adopt_ok(force=False):
        eng14.api.access = "fresh"
        eng14.last_error = ""
        return True

    eng14._adopt_browser_tokens = _adopt_ok
    events = eng14.poll(force=True)
    assert events == [], events
    assert eng14.status_valid_until == 0 and eng14.snapshot()["need_login"] is False

    # 19) M5: бонус больше не доступен — старая ошибка получения очищается
    eng15 = BonusEngine(os.path.join(tmp, "e15"))
    eng15.api = FakeApi()
    eng15.state["last_claim_error"] = "Нет связи с сайтом — бонус не получен"
    eng15._apply_status(eng15.api.status()["data"], time.time(), [])
    assert eng15.snapshot()["claim_error"] == ""

    # 20) L1: повтор GET после обрыва соединения всё ещё обновляет токен по 401
    class _SeqSession:
        headers = {}

        def __init__(self, outcomes):
            self.outcomes = list(outcomes)
            self.calls = []
            self.closed = False

        def request(self, method, url, **kw):
            self.calls.append((method, (kw.get("headers") or {}).get("Authorization")))
            out = self.outcomes.pop(0)
            if isinstance(out, Exception):
                raise out
            return out

        def post(self, *a, **k):
            return _Resp(200, {"token": "fresh", "refreshToken": "r2"}, {"content-type": "application/json"})

        def close(self):
            self.closed = True

    s1 = _SeqSession([requests.ConnectionError("reset")])
    s2 = _SeqSession([_Resp(401, {"message": "expired"}, {"content-type": "application/json"}),
                      _Resp(200, {"data": {"ok": True}}, {"content-type": "application/json"})])
    seq = [s2]
    api_l1 = PulseApi("old-access", "old-refresh", timeout=1)
    api_l1.session = s1
    orig_new = PulseApi._new_session
    PulseApi._new_session = staticmethod(lambda: seq.pop(0))
    try:
        res = api_l1._request("GET", "/daily-bonus/status")
    finally:
        PulseApi._new_session = orig_new
    assert res == {"data": {"ok": True}}, res
    assert s1.closed and s1.calls == [("GET", "Bearer old-access")], s1.calls
    assert api_l1.access == "fresh" and api_l1.refresh == "r2"
    assert s2.calls == [("GET", "Bearer old-access"), ("GET", "Bearer fresh")], s2.calls

print("engine tests OK")
