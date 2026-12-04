"""「轉接真人專員」流程測試（任務 20.3；需求 25）。

B → 確認轉帳 → 回覆 1 輪 → 轉接真人專員 → 延後中（期限同延後 24 小時、絕不送出）→
後台延後中清單標示「使用者要求真人專員」並附 AI 的詐騙類型、階段、猜測的下一步 →
專員撥打關懷電話（來電驗證畫面取代轉接畫面）→ 記錄結果後仍是延後中。
另測稽核事件 handoff_request、已是延後中時期限不變、已擋下／已送出／中風險不適用。

Requirements: 25.1, 25.2, 25.3, 25.4, 25.5, 25.6, 25.7, 25.8, 25.9
"""

import os

from fastapi.testclient import TestClient

from app.audit import AuditLogger
from app.delay import HANDOFF_BODY, HANDOFF_TAG, HANDOFF_TITLE
from app.llm_client import MockBedrockClient
from app.main import create_app

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
B_REPLY = "是投資群組的老師說要先繳保證金才能出金。"
B_START = "2026-03-15T23:00:00"
B_CONFIRM = "2026-03-16T23:00:00"
B_AUTO_CANCEL = "2026-03-17T23:00:00"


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


def _b_after_reply(client):
    client.post("/api/scenario/B")
    r = client.post("/api/transfer/confirm").json()
    assert r["screen"] == "conversation"
    client.post("/api/conversation/reply", json={"text": B_REPLY})


def test_handoff_flow_delays_tags_and_care_call_works(tmp_path):
    client, audit = _client(tmp_path)
    _b_after_reply(client)

    d = _decision(client, "轉接真人專員")
    assert d.status_code == 200, d.text
    d = d.json()
    assert d["screen"] == "handoff"
    assert d["transfer"]["status"] == "延後中"

    state = client.get("/api/state").json()
    assert state["screen"] == "handoff"
    delay = state["delay"]
    # 期限與延後 24 小時相同
    assert delay["confirm_time"] == B_CONFIRM
    assert delay["auto_cancel_time"] == B_AUTO_CANCEL
    assert delay["source"] == "轉接真人專員"
    assert delay["handoff_title"] == HANDOFF_TITLE == "正在為你轉接示範銀行反詐專員"
    assert delay["handoff_body"] == HANDOFF_BODY == "這筆轉帳已暫停，不會送出。"

    # 後台延後中清單：標示「使用者要求真人專員」與 AI 當下的判斷
    bo = state["back_office"]
    assert len(bo["delayed_list"]) == 1
    item = bo["delayed_list"][0]
    assert item["handoff_requested"] is True
    assert item["handoff_label"] == HANDOFF_TAG == "使用者要求真人專員"
    handoff = item["handoff"]
    assert handoff["scam_type"] == "假投資"
    assert handoff["stage"] == "要求保證金"
    assert "稅金" in handoff["guessed_next_step"]
    assert handoff["pending"] is True
    assert handoff["requested_at"] == B_START
    assert bo["final_decision"]["choice"] == "轉接真人專員"
    assert bo["final_decision"]["status"] == "延後中"

    # 延後中的轉帳不能從對話直接送出
    assert _decision(client, "確認送出").status_code == 409
    assert client.post("/api/conversation/reply", json={"text": "還在嗎"}).status_code == 409

    # 專員撥打關懷電話：來電驗證畫面取代轉接畫面
    r = client.post("/api/backoffice/care-call").json()
    assert r["screen"] == "care_call"
    assert "示範銀行反詐專員正在來電，這通電話是真的" in r["verify_lines"]
    assert client.get("/api/state").json()["delay"]["handoff"]["pending"] is False

    r = client.post("/api/backoffice/care-call/result", json={"result": "已接通、確認是詐騙"}).json()
    assert r["transfer"]["status"] == "延後中"
    assert r["screen"] == "delayed"
    state = client.get("/api/state").json()
    assert state["delay"]["agent_confirmed_scam"] is True
    assert state["delay"]["handoff_label"] == HANDOFF_TAG  # 標示保留，方便專員追蹤

    # 使用者取消；整個流程從沒有送出
    c = client.post("/api/delay/cancel").json()
    assert c["transfer"]["status"] == "已取消"
    events = _events(audit)
    assert "send" not in [e.event_type for e in events]
    assert all((e.transfer or {}).get("status") != "已送出" for e in events)


def test_handoff_writes_audit_event_with_usual_fields(tmp_path):
    client, audit = _client(tmp_path)
    _b_after_reply(client)
    _decision(client, "轉接真人專員")

    events = _events(audit)
    types = [e.event_type for e in events]
    assert types == ["score", "enter_conversation", "turn", "delay", "handoff_request"]
    delay_ev, ev = events[-2], events[-1]
    assert delay_ev.user_choice == "轉接真人專員"

    assert ev.sim_time == B_START
    assert ev.user_choice == "轉接真人專員"
    assert ev.transfer["status"] == "延後中"
    assert ev.transfer["confirm_time"] == B_CONFIRM
    assert ev.transfer["auto_cancel_time"] == B_AUTO_CANCEL
    assert ev.score == 100
    assert ev.level == "HIGH"
    assert ev.reasons and "50 倍" in ev.reasons[0]
    assert ev.entered_conversation is True
    assert ev.conversation_rounds == 1
    assert ev.llm_analysis["scam_type"] == "假投資"
    assert ev.llm_analysis["stage"] == "要求保證金"
    assert "稅金" in ev.llm_analysis["guessed_next_step"]
    assert ev.is_fallback is False
    # 稽核不保存使用者輸入的原文
    with open(audit, "r", encoding="utf-8") as f:
        assert B_REPLY not in f.read()


def test_handoff_endpoint_and_phone_buttons(tmp_path):
    client, audit = _client(tmp_path)
    _b_after_reply(client)

    r = client.post("/api/conversation/handoff")
    assert r.status_code == 200, r.text
    r = r.json()
    assert r["screen"] == "handoff"
    assert r["transfer"]["status"] == "延後中"
    assert r["delay"]["handoff_requested"] is True

    # 轉接畫面的「撥打 165」：延後中維持延後中，結束通話回到轉接畫面
    d = _decision(client, "撥打165").json()
    assert d["screen"] == "dialing"
    assert d["transfer"]["status"] == "延後中"
    assert _decision(client, "結束通話").json()["screen"] == "handoff"

    # 轉接畫面的「取消這筆轉帳」
    c = client.post("/api/delay/cancel").json()
    assert c["screen"] == "cancelled"
    assert c["transfer"]["status"] == "已取消"
    assert "send" not in [e.event_type for e in _events(audit)]


def test_handoff_while_delayed_keeps_deadlines(tmp_path):
    client, audit = _client(tmp_path)
    _b_after_reply(client)
    _decision(client, "延後 24 小時")
    before = client.get("/api/state").json()["delay"]
    assert before["handoff_requested"] is False

    client.post("/api/delay/fast-forward")  # 模擬時間 +24 小時
    d = _decision(client, "轉接真人專員")
    assert d.status_code == 200, d.text
    assert d.json()["transfer"]["status"] == "延後中"
    after = client.get("/api/state").json()["delay"]
    assert after["confirm_time"] == before["confirm_time"]
    assert after["auto_cancel_time"] == before["auto_cancel_time"]
    assert after["handoff_requested"] is True
    assert [e.event_type for e in _events(audit)].count("delay") == 1
    assert _events(audit)[-1].event_type == "handoff_request"


def test_handoff_not_applicable_outside_conversation(tmp_path):
    client, _ = _client(tmp_path)

    # 沒有轉帳
    assert _decision(client, "轉接真人專員").status_code == 400

    # D：已擋下不適用，維持已擋下
    client.post("/api/scenario/D")
    client.post("/api/transfer/confirm")
    assert _decision(client, "轉接真人專員").status_code == 409
    assert client.post("/api/conversation/handoff").status_code == 409
    state = client.get("/api/state").json()
    assert state["transfer"]["status"] == "已擋下"
    assert state["delay"] is None

    # A：已送出
    client.post("/api/scenario/A")
    client.post("/api/transfer/confirm")
    assert _decision(client, "轉接真人專員").status_code == 409

    # C：中風險提示卡沒有一分鐘對話
    client.post("/api/scenario/C")
    client.post("/api/transfer/confirm")
    assert _decision(client, "轉接真人專員").status_code == 409
    assert client.get("/api/state").json()["transfer"]["status"] == ""
