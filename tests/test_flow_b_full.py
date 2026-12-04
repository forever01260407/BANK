"""B 的完整 API 流程測試（任務 10.7、12.10）。B 的驗收基準，不標為選做。

確認轉帳 → HIGH → 開場（Mock 呼叫 0 次）→ 回覆 → 貼上「老師」訊息（165 命中）→ 延後中
→ 快轉 24 小時 → 答「有」→「這就是昨天猜到的下一步」→ 取消 → 已取消。
以「每次都逾時」的 Mock 參數化再跑一次：全程走備援，貼上回覆仍告知 165 命中，延後、快轉、取消照常完成。

Requirements: 2.3, 2.5, 2.6, 2.8, 2.9, 2.10, 2.13, 2.14, 2.15, 2.16, 2.17, 10.2,
13.5, 13.6, 13.7, 13.8, 13.10
"""

import json
import os

import pytest
from fastapi.testclient import TestClient

from app.audit import AuditLogger
from app.conversation import HIT_165_NOTICE_CORE, PASTE_LIMIT_MESSAGE
from app.delay import CHECK_QUESTION, GUESS_CONFIRMED_HEADLINE
from app.llm_client import MockBedrockClient
from app.main import create_app

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

FIRST_REPLY = "是投資群組的老師說要先繳保證金才能出金。"
MENTOR_MESSAGE = "王姐您好，保證金今晚 12 點前匯入才能出金喔，有問題加我 LINE：fake_mentor_888"
MENTOR_ID = "fake_mentor_888"


def _client(tmp_path, mock):
    audit = str(tmp_path / "audit.jsonl")
    app = create_app(audit_path=audit, data_dir=DATA_DIR, llm_client=mock)
    return TestClient(app), audit


def _events(path):
    with open(path, "r", encoding="utf-8") as f:
        return [AuditLogger.from_json_line(line) for line in f if line.strip()]


def _request_text(req):
    return json.dumps(req.to_dict(), ensure_ascii=False)


@pytest.mark.parametrize(
    "mock_factory,expect_guess",
    [
        (MockBedrockClient.demo_script_b, True),
        (lambda: MockBedrockClient.always_error("timeout"), False),
    ],
    ids=["demo_script_b", "always_timeout"],
)
def test_b_full_flow(tmp_path, mock_factory, expect_guess):
    mock = mock_factory()
    client, audit = _client(tmp_path, mock)

    # 確認轉帳 → HIGH → 開場（不呼叫 LLM）
    client.post("/api/scenario/B")
    r = client.post("/api/transfer/confirm").json()
    assert r["risk"]["level"] == "HIGH"
    assert r["screen"] == "conversation"
    assert "決定權在你" in r["opening"]
    assert mock.calls == 0

    # 第 1 輪回覆
    turn = client.post("/api/conversation/reply", json={"text": FIRST_REPLY}).json()["turn"]
    assert turn["round"] == 1
    if expect_guess:
        assert turn["is_fallback"] is False
        assert "稅金" in turn["reply"] and "解凍費" in turn["reply"]
        assert "稅金" in turn["guessed_next_step"]
    else:
        assert turn["is_fallback"] is True
        assert turn["guessed_next_step"] == "無"
    assert mock.calls == 1

    # 貼上「老師」訊息 → 165 命中
    resp = client.post("/api/conversation/paste", json={"text": MENTOR_MESSAGE})
    assert resp.status_code == 200, resp.text
    paste = resp.json()["paste"]
    assert HIT_165_NOTICE_CORE in paste["reply"]
    assert paste["hit_165"] is True
    assert paste["matched_line_ids"] == [MENTOR_ID]
    assert paste["is_fallback"] is (not expect_guess)
    assert mock.calls == 2
    assert mock.requests[-1].is_paste is True
    # 送往 LLM 的內容沒有 LINE ID 與貼上原文中的敏感片段
    for req in mock.requests:
        assert MENTOR_ID not in _request_text(req)

    state = client.get("/api/state").json()
    assert state["hits_165"] == [{"paste_no": 1, "line_ids": [MENTOR_ID]}]
    assert state["paste_count"] == 1
    assert state["conversation"]["rounds"] == 1  # 貼上不計入輪次
    assert state["risk"]["level"] == "HIGH"  # 命中不升級成 BLOCK
    assert state["transfer"]["status"] == ""
    # 手機與後台看到的貼上內容是移除敏感片段後的文字
    assert MENTOR_ID not in json.dumps(state["conversation"]["messages"], ensure_ascii=False)

    # 延後 24 小時 → 延後中，保留猜測的下一步
    d = client.post("/api/conversation/decision", json={"action": "延後 24 小時"}).json()
    assert d["transfer"]["status"] == "延後中"
    assert d["screen"] == "delayed"
    state = client.get("/api/state").json()
    delay = state["delay"]
    assert delay["confirm_time"] == "2026-03-16T23:00:00"
    assert delay["auto_cancel_time"] == "2026-03-17T23:00:00"
    assert [x["transfer_id"] for x in state["delayed_list"]] == [delay["transfer_id"]]
    if expect_guess:
        assert delay["scam_type"] == "假投資"
        assert "稅金" in delay["guessed_next_step"]
        assert "稅金" in delay["delayed_message"]
    else:
        assert delay["guessed_next_step"] == "無"

    # 快轉 24 小時 → 確認提問
    ff = client.post("/api/delay/fast-forward").json()
    assert ff["prompt"] == CHECK_QUESTION
    assert ff["screen"] == "delay_check"
    assert ff["transfer"]["status"] == "延後中"
    assert ff["sim_time"] == "2026-03-16T23:00:00"

    # 答「有」→ 這就是昨天猜到的下一步（沒有猜測時是安撫訊息）
    a = client.post("/api/delay/answer", json={"answer": "有"}).json()
    assert a["screen"] == "delay_yes"
    assert a["transfer"]["status"] == "延後中"
    if expect_guess:
        assert a["message"]["title"] == GUESS_CONFIRMED_HEADLINE
        assert "稅金" in a["message"]["body"]
    else:
        assert a["message"]["title"] != GUESS_CONFIRMED_HEADLINE
        assert a["message"]["body"]

    # 取消 → 已取消
    c = client.post("/api/delay/answer", json={"answer": "取消"}).json()
    assert c["transfer"]["status"] == "已取消"
    assert c["screen"] == "cancelled"

    events = _events(audit)
    assert [e.event_type for e in events] == [
        "score",
        "enter_conversation",
        "turn",
        "paste_165_hit",
        "delay",
        "fast_forward_answer",
        "cancel",
    ]
    hit = events[3]
    assert hit.matched_line_ids == [MENTOR_ID]
    assert hit.is_fallback is (not expect_guess)
    assert events[4].user_choice == "延後24小時"
    assert events[5].user_choice == "有"
    assert events[6].transfer["status"] == "已取消"

    # 稽核只記命中的 ID，不保存貼上的原文
    with open(audit, "r", encoding="utf-8") as f:
        raw = f.read()
    assert "王姐您好" not in raw
    assert "保證金今晚 12 點前匯入" not in raw
    assert raw.count(MENTOR_ID) == 1


def test_paste_limit_rejects_fourth_without_llm_call(tmp_path):
    mock = MockBedrockClient.demo_script_b()
    client, audit = _client(tmp_path, mock)
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")

    for i in range(3):
        r = client.post("/api/conversation/paste", json={"text": f"第 {i + 1} 則：今晚前要匯保證金"})
        assert r.status_code == 200, r.text
        assert r.json()["paste"]["hit_165"] is False
    assert mock.calls == 3

    state = client.get("/api/state").json()
    assert state["paste_count"] == 3
    assert state["paste_disabled"] is True
    assert state["paste_disabled_reason"] == PASTE_LIMIT_MESSAGE
    assert state["conversation"]["rounds"] == 0

    r = client.post("/api/conversation/paste", json={"text": MENTOR_MESSAGE})
    assert r.status_code == 409
    assert r.json()["detail"] == PASTE_LIMIT_MESSAGE
    assert mock.calls == 3

    # 對話框與三個大按鈕仍可用
    turn = client.post("/api/conversation/reply", json={"text": FIRST_REPLY})
    assert turn.status_code == 200
    assert turn.json()["turn"]["round"] == 1
    d = client.post("/api/conversation/decision", json={"action": "取消"}).json()
    assert d["transfer"]["status"] == "已取消"

    types = [e.event_type for e in _events(audit)]
    assert types.count("paste") == 3
    assert "paste_165_hit" not in types


def test_paste_rejected_after_four_rounds_and_outside_conversation(tmp_path):
    mock = MockBedrockClient.demo_script_b()
    client, _ = _client(tmp_path, mock)

    client.post("/api/scenario/C")
    client.post("/api/transfer/confirm")
    assert client.post("/api/conversation/paste", json={"text": MENTOR_MESSAGE}).status_code == 409

    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    assert client.post("/api/conversation/paste", json={"text": "   "}).status_code == 400
    for i in range(4):
        client.post("/api/conversation/reply", json={"text": f"回覆 {i}"})
    calls = mock.calls
    r = client.post("/api/conversation/paste", json={"text": MENTOR_MESSAGE})
    assert r.status_code == 409
    assert mock.calls == calls
