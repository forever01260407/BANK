"""延後流程其他路徑的測試（任務 10.8）。

48 小時自動取消並寫 auto_cancel 稽核；C 提示卡「撥打 165」→ 延後中；D「撥打 165」→ 已擋下；
延後中「撥打 165」不改期限；答「沒有」→「仍要轉帳」→ 再確認 → 已送出；
三種關懷電話結果都寫稽核，「確認是詐騙」後維持延後中。

Requirements: 9.7, 14.6, 15.9, 16.5, 16.7, 17.3, 17.4, 17.5, 17.6, 17.7, 17.8
"""

import os
from datetime import timedelta

from fastapi.testclient import TestClient

from app.audit import AuditLogger
from app.delay import (
    AGENT_CONFIRMED_MESSAGE,
    CARE_CALL_RESULTS,
    CARE_CONFIRMED_SCAM,
    DelayError,
    DelayManager,
)
from app.llm_client import MockBedrockClient
from app.main import create_app
from app.models import Transfer
from app.sim_clock import SimClock

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _client(tmp_path):
    audit = str(tmp_path / "audit.jsonl")
    app = create_app(audit_path=audit, data_dir=DATA_DIR, llm_client=MockBedrockClient.demo_script_b())
    return TestClient(app), audit


def _events(path):
    if not os.path.exists(path):
        return []
    with open(path, "r", encoding="utf-8") as f:
        return [AuditLogger.from_json_line(line) for line in f if line.strip()]


def _decision(client, action):
    return client.post("/api/conversation/decision", json={"action": action})


def _delay_b(client):
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    client.post("/api/conversation/reply", json={"text": "老師說要先繳保證金才能出金。"})
    d = _decision(client, "延後 24 小時").json()
    assert d["transfer"]["status"] == "延後中"
    return client.get("/api/state").json()["delay"]


def test_auto_cancel_after_48_hours_never_sends(tmp_path):
    client, audit = _client(tmp_path)
    _delay_b(client)
    ff1 = client.post("/api/delay/fast-forward").json()
    assert ff1["transfer"]["status"] == "延後中"
    assert ff1["auto_cancelled"] is False
    ff2 = client.post("/api/delay/fast-forward").json()
    assert ff2["transfer"]["status"] == "已取消"
    assert ff2["auto_cancelled"] is True
    assert ff2["screen"] == "auto_cancelled"
    assert ff2["delay"]["auto_cancel_message"]

    events = _events(audit)
    assert events[-1].event_type == "auto_cancel"
    assert events[-1].transfer["status"] == "已取消"
    assert "send" not in [e.event_type for e in events]
    # 已取消後不能再快轉，也不會出現在延後中清單
    assert client.post("/api/delay/fast-forward").status_code == 409
    assert client.get("/api/state").json()["delayed_list"] == []


def test_medium_card_call_165_delays_and_end_call_shows_delayed(tmp_path):
    client, audit = _client(tmp_path)
    client.post("/api/scenario/C")
    client.post("/api/transfer/confirm")
    d = _decision(client, "撥打165").json()
    assert d["screen"] == "dialing"
    assert d["transfer"]["status"] == "延後中"
    state = client.get("/api/state").json()
    assert state["delay"]["confirm_time"] == "2026-03-21T14:30:00"
    assert state["delay"]["auto_cancel_time"] == "2026-03-22T14:30:00"
    assert state["delay"]["source"] == "撥打165"
    assert state["delay"]["guessed_next_step"] == "無"
    assert state["delay"]["delayed_message"]  # 沒有猜測時是安撫訊息
    d = _decision(client, "結束通話").json()
    assert d["screen"] == "delayed"
    # 延後中的提示卡轉帳不能直接「仍要轉帳」送出
    assert _decision(client, "仍要轉帳").status_code == 409
    assert client.get("/api/state").json()["transfer"]["status"] == "延後中"
    delay_events = [e for e in _events(audit) if e.event_type == "delay"]
    assert len(delay_events) == 1
    assert delay_events[0].user_choice == "撥打165"
    assert delay_events[0].level == "MEDIUM"


def test_blocked_call_165_stays_blocked(tmp_path):
    client, audit = _client(tmp_path)
    client.post("/api/scenario/D")
    client.post("/api/transfer/confirm")
    d = _decision(client, "撥打165").json()
    assert d["transfer"]["status"] == "已擋下"
    assert d["screen"] == "dialing"
    assert _decision(client, "結束通話").json()["screen"] == "blocked"
    assert client.get("/api/state").json()["delay"] is None
    assert _events(audit)[-1].event_type == "call_165"


def test_call_165_while_delayed_keeps_deadlines(tmp_path):
    client, _ = _client(tmp_path)
    before = _delay_b(client)
    d = _decision(client, "撥打165").json()
    assert d["screen"] == "dialing"
    assert d["transfer"]["status"] == "延後中"
    after = client.get("/api/state").json()["delay"]
    assert after["confirm_time"] == before["confirm_time"]
    assert after["auto_cancel_time"] == before["auto_cancel_time"]
    assert _decision(client, "結束通話").json()["screen"] == "delayed"

    # 24 小時後確認畫面按「撥打 165」也不改期限，結束通話回到確認畫面
    client.post("/api/delay/fast-forward")
    client.post("/api/delay/answer", json={"answer": "有"})
    d = _decision(client, "撥打165").json()
    assert d["transfer"]["status"] == "延後中"
    again = client.get("/api/state").json()["delay"]
    assert again["confirm_time"] == before["confirm_time"]
    assert again["auto_cancel_time"] == before["auto_cancel_time"]
    assert _decision(client, "結束通話").json()["screen"] == "delay_yes"


def test_answer_no_then_still_send_requires_reconfirm(tmp_path):
    client, audit = _client(tmp_path)
    _delay_b(client)
    # 還沒到 24 小時：不能回答
    assert client.post("/api/delay/answer", json={"answer": "沒有"}).status_code == 409
    client.post("/api/delay/fast-forward")
    # 還沒答「沒有」就想送出：被拒絕
    assert client.post("/api/delay/answer", json={"answer": "確認送出"}).status_code == 409
    a = client.post("/api/delay/answer", json={"answer": "沒有"}).json()
    assert a["screen"] == "delay_no"
    a = client.post("/api/delay/answer", json={"answer": "仍要轉帳"}).json()
    assert a["screen"] == "delay_reconfirm"
    assert a["transfer"]["status"] == "延後中"
    a = client.post("/api/delay/answer", json={"answer": "返回"}).json()
    assert a["screen"] == "delay_no"
    client.post("/api/delay/answer", json={"answer": "仍要轉帳"})
    a = client.post("/api/delay/answer", json={"answer": "確認送出"}).json()
    assert a["transfer"]["status"] == "已送出"
    assert a["screen"] == "success"

    answers = [e.user_choice for e in _events(audit) if e.event_type == "fast_forward_answer"]
    assert answers == ["沒有", "仍要轉帳", "返回", "仍要轉帳"]
    assert _events(audit)[-1].event_type == "send"


def test_delayed_screen_cancel(tmp_path):
    client, audit = _client(tmp_path)
    _delay_b(client)
    c = client.post("/api/delay/cancel").json()
    assert c["transfer"]["status"] == "已取消"
    assert c["screen"] == "cancelled"
    assert _events(audit)[-1].event_type == "cancel"
    assert client.post("/api/delay/cancel").status_code == 409


def test_care_call_results_audited_and_confirmed_scam_stays_delayed(tmp_path):
    client, audit = _client(tmp_path)
    _delay_b(client)

    for result in CARE_CALL_RESULTS:
        r = client.post("/api/backoffice/care-call").json()
        assert r["screen"] == "care_call"
        assert "示範銀行反詐專員正在來電，這通電話是真的" in r["verify_lines"]
        assert "銀行不會要你轉帳或提供密碼" in r["verify_lines"]
        assert client.get("/api/state").json()["delay"]["care_call_active"] is True
        r = client.post("/api/backoffice/care-call/result", json={"result": result}).json()
        assert r["care_call_result"] == result
        assert r["transfer"]["status"] == "延後中"
        assert r["screen"] == "delayed"

    state = client.get("/api/state").json()
    delay = state["delay"]
    assert [c["result"] for c in delay["care_calls"]] == list(CARE_CALL_RESULTS)
    assert delay["agent_confirmed_scam"] is True
    assert delay["agent_message"] == AGENT_CONFIRMED_MESSAGE
    assert state["transfer"]["status"] == "延後中"

    results = [e.care_call_result for e in _events(audit) if e.event_type == "care_call"]
    assert results == list(CARE_CALL_RESULTS)

    # 只接受三種結果；寫法不同（沒有頓號）也對應回標準結果
    assert client.post("/api/backoffice/care-call/result", json={"result": "替使用者送出"}).status_code == 400
    ok = client.post("/api/backoffice/care-call/result", json={"result": "已接通確認是詐騙"}).json()
    assert ok["care_call_result"] == CARE_CONFIRMED_SCAM
    # 專員的 API 沒有送出轉帳的能力：多帶參數也不會送出
    client.post("/api/backoffice/care-call/result", json={"result": "未接通", "action": "確認送出"})
    assert client.get("/api/state").json()["transfer"]["status"] == "延後中"


def test_care_call_requires_delayed_transfer(tmp_path):
    client, _ = _client(tmp_path)
    client.post("/api/scenario/A")
    client.post("/api/transfer/confirm")
    assert client.post("/api/backoffice/care-call").status_code == 409
    assert client.post("/api/backoffice/care-call/result", json={"result": "未接通"}).status_code == 409


def test_delay_manager_unit_rules():
    clock = SimClock()
    dm = DelayManager(clock)
    t = Transfer("T1", "user_wang", "mentor_acc", 150000, "投資", "")
    rec = dm.delay(t, ["理由"], "假投資", "會再要稅金")
    start = clock.now()
    assert t.status == "延後中"
    assert rec.delayed.confirm_time - start == timedelta(hours=24)
    assert rec.delayed.auto_cancel_time - start == timedelta(hours=48)

    # 已是延後中：再延後不改期限
    clock.advance(timedelta(hours=3))
    assert dm.delay(t) is rec
    assert rec.delayed.confirm_time - start == timedelta(hours=24)

    # 沒答「沒有」就送出 → 拒絕
    try:
        dm.confirm_send(t)
        raise AssertionError("應該被拒絕")
    except DelayError:
        pass
    assert t.status == "延後中"

    # 已擋下：delay 與 call_165 都維持已擋下
    b = Transfer("T2", "user_chen", "scam_landlord", 8000, "訂金", "已擋下")
    assert dm.delay(b) is None
    assert dm.call_165(b) == "已擋下"
    assert b.status == "已擋下"
