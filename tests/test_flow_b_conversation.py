"""B 對話段的 API 流程測試（任務 7.15；需求 2.3、2.5、2.6、2.17、10.2、10.8、11.2、12.8）。

確認轉帳 → HIGH → 開場（Mock 呼叫 0 次）→ 4 輪回覆（Mock 呼叫 4 次）→ 第 5 次被拒絕；
以每次都失敗的 Mock 再跑一次，全程是備援且仍可「我已確認，仍要轉帳」→「確認送出」。
"""

import os

from fastapi.testclient import TestClient

from app.audit import AuditLogger
from app.llm_client import MockBedrockClient
from app.main import build_llm_factory, create_app

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

REPLIES = [
    "是投資群組的老師說要先繳保證金才能出金。",
    "老師說這件事先不要跟家人講。",
    "他說今晚 12 點前要匯。",
    "那我現在該怎麼辦？",
]


def _client(tmp_path, mock):
    audit = str(tmp_path / "audit.jsonl")
    app = create_app(audit_path=audit, data_dir=DATA_DIR, llm_client=mock)
    return TestClient(app), audit


def _events(path):
    with open(path, "r", encoding="utf-8") as f:
        return [AuditLogger.from_json_line(line) for line in f if line.strip()]


def _start_b(client):
    client.post("/api/scenario/B")
    r = client.post("/api/transfer/confirm")
    assert r.status_code == 200
    return r.json()


def test_b_conversation_with_demo_script(tmp_path):
    mock = MockBedrockClient.demo_script_b()
    client, audit = _client(tmp_path, mock)

    r = _start_b(client)
    assert r["risk"]["level"] == "HIGH"
    assert r["screen"] == "conversation"
    assert r["transfer"]["status"] == ""  # 暫停中，尚未送出
    assert "決定權在你" in r["opening"]
    assert "50 倍" in r["opening"]
    assert "現在有人在電話或 LINE 上指導你操作嗎？" in r["opening"]
    assert mock.calls == 0

    for i, text in enumerate(REPLIES, start=1):
        resp = client.post("/api/conversation/reply", json={"text": text})
        assert resp.status_code == 200, resp.text
        turn = resp.json()["turn"]
        assert turn["round"] == i
        assert turn["is_fallback"] is False
        if i == 1:
            assert "稅金" in turn["reply"] and "解凍費" in turn["reply"]
            assert "稅金" in turn["guessed_next_step"]
    assert mock.calls == 4

    rejected = client.post("/api/conversation/reply", json={"text": "第五則"})
    assert rejected.status_code == 409
    assert mock.calls == 4

    state = client.get("/api/state").json()
    conv = state["conversation"]
    assert conv["rounds"] == 4
    assert conv["finished"] is True
    assert conv["current_scam_type"] == "假投資"
    assert "解凍費" in conv["guessed_next_step"]
    assert conv["messages"][0]["kind"] == "opening"
    # 開場分三則訊息，之後每輪一則回覆一則守門員訊息
    assert [m["kind"] for m in conv["messages"][:3]] == ["opening"] * 3
    assert len(conv["messages"]) == 3 + 2 * 4
    assert conv["quick_replies"] == []  # 對話結束後不再提供快速回覆
    assert [t["analysis"]["scam_type"] for t in conv["turns"]] == ["假投資"] * 4
    assert state["transfer"]["status"] == ""

    # 滿 4 輪後三個大按鈕仍可用：取消
    d = client.post("/api/conversation/decision", json={"action": "取消"}).json()
    assert d["transfer"]["status"] == "已取消"
    assert d["screen"] == "cancelled"

    types = [e.event_type for e in _events(audit)]
    assert types == ["score", "enter_conversation", "turn", "turn", "turn", "turn", "cancel"]
    events = _events(audit)
    assert events[0].level == "HIGH" and events[0].entered_conversation is True
    turn_events = [e for e in events if e.event_type == "turn"]
    assert [e.conversation_rounds for e in turn_events] == [1, 2, 3, 4]
    assert all(e.is_fallback is False for e in turn_events)
    assert turn_events[0].llm_analysis["scam_type"] == "假投資"


def test_b_conversation_all_fallback_then_confirm_send(tmp_path):
    mock = MockBedrockClient.always_error("timeout")
    client, audit = _client(tmp_path, mock)
    r = _start_b(client)
    assert r["risk"]["level"] == "HIGH"
    assert mock.calls == 0

    for i, text in enumerate(REPLIES, start=1):
        turn = client.post("/api/conversation/reply", json={"text": text}).json()["turn"]
        assert turn["is_fallback"] is True
        assert turn["reply"].strip()
        assert turn["round"] == i
        assert turn["guessed_next_step"] == "無"
    assert client.post("/api/conversation/reply", json={"text": "再一則"}).status_code == 409

    # 「我已確認，仍要轉帳」→ 再確認畫面；「返回」→ 回到一分鐘對話
    d = client.post("/api/conversation/decision", json={"action": "我已確認，仍要轉帳"}).json()
    assert d["screen"] == "reconfirm"
    assert d["transfer"]["status"] == ""
    d = client.post("/api/conversation/decision", json={"action": "返回"}).json()
    assert d["screen"] == "conversation"

    d = client.post("/api/conversation/decision", json={"action": "我已確認，仍要轉帳"}).json()
    assert d["screen"] == "reconfirm"
    d = client.post("/api/conversation/decision", json={"action": "確認送出"}).json()
    assert d["transfer"]["status"] == "已送出"
    assert d["screen"] == "success"

    events = _events(audit)
    turn_events = [e for e in events if e.event_type == "turn"]
    assert len(turn_events) == 4
    assert all(e.is_fallback is True for e in turn_events)
    assert all(e.llm_analysis is None for e in turn_events)
    assert events[-1].event_type == "send"
    assert events[-1].user_choice == "確認送出"


def test_high_cannot_send_without_reconfirm(tmp_path):
    client, _ = _client(tmp_path, MockBedrockClient.demo_script_b())
    _start_b(client)
    # 直接按「確認送出」被拒絕
    assert client.post("/api/conversation/decision", json={"action": "確認送出"}).status_code == 409
    # HIGH 時「仍要轉帳」也只會進入再確認，不會直接送出
    d = client.post("/api/conversation/decision", json={"action": "仍要轉帳"}).json()
    assert d["screen"] == "reconfirm"
    assert d["transfer"]["status"] == ""


def test_reply_validation_and_no_conversation(tmp_path):
    client, _ = _client(tmp_path, MockBedrockClient.demo_script_b())
    client.post("/api/scenario/A")
    client.post("/api/transfer/confirm")
    # LOW 沒有一分鐘對話
    assert client.post("/api/conversation/reply", json={"text": "嗨"}).status_code == 409

    _start_b(client)
    assert client.post("/api/conversation/reply", json={"text": "   "}).status_code == 400
    assert client.post("/api/conversation/reply", json={"text": "字" * 501}).status_code == 400


def test_delay_and_call165_placeholders_do_not_crash(tmp_path):
    client, _ = _client(tmp_path, MockBedrockClient.demo_script_b())
    _start_b(client)
    client.post("/api/conversation/reply", json={"text": REPLIES[0]})
    d = client.post("/api/conversation/decision", json={"action": "延後 24 小時"})
    assert d.status_code == 200
    assert d.json()["transfer"]["status"] == "延後中"
    assert d.json()["screen"] == "delayed"
    # 延後中不能再回覆
    assert client.post("/api/conversation/reply", json={"text": "嗯"}).status_code == 409
    d = client.post("/api/conversation/decision", json={"action": "取消"}).json()
    assert d["transfer"]["status"] == "已取消"

    _start_b(client)
    d = client.post("/api/conversation/decision", json={"action": "撥打 165"})
    assert d.status_code == 200
    assert d.json()["screen"] == "dialing"
    assert d.json()["transfer"]["status"] in ("延後中", "已擋下")
    d = client.post("/api/conversation/decision", json={"action": "結束通話"}).json()
    assert d["screen"] == "delayed"


def test_each_conversation_gets_fresh_demo_script_from_default_factory(tmp_path):
    factory, label = build_llm_factory({"LLM_BACKEND": "mock"})
    assert label == "LLM：Mock"
    app = create_app(audit_path=str(tmp_path / "a.jsonl"), data_dir=DATA_DIR, llm_factory=factory)
    client = TestClient(app)
    for _ in range(2):
        _start_b(client)
        turn = client.post("/api/conversation/reply", json={"text": REPLIES[0]}).json()["turn"]
        assert turn["round"] == 1
        assert "稅金" in turn["reply"]
