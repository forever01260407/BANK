"""四筆情境的稽核序列測試（任務 15.2；需求 1.4、2.16、3.8、4.5、14.4、20.2、20.3、20.6）。

稽核紀錄的驗收基準，不標為選做。
A、B、C、D 各跑一次完整流程，斷言事件種類順序與必要欄位；A、C、D 全程 Mock 呼叫次數為 0；
稽核檔每行都能單獨解析；165 只記命中的 ID，不保存使用者輸入或貼上的原文；時間是模擬時間。
"""

import json
import os

from fastapi.testclient import TestClient

from app.audit import AuditLogger
from app.llm_client import MockBedrockClient
from app.main import create_app
from app.second_opinion import SecondOpinionModel

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")

FIRST_REPLY = "是投資群組的老師說要先繳保證金才能出金。"
MENTOR_MESSAGE = "王姐您好，保證金今晚 12 點前匯入才能出金喔，有問題加我 LINE：fake_mentor_888"
MENTOR_ID = "fake_mentor_888"

# 需求 20.2：每筆轉帳評估的稽核事件要有的欄位
EVALUATION_KEYS = {
    "sim_time",
    "transfer",
    "score",
    "level",
    "reasons",
    "entered_conversation",
    "conversation_rounds",
    "llm_analysis",
    "is_fallback",
    "user_choice",
}
# 交易內容只放帳號代碼、金額、用途與狀態（合成資料，不含任何真實個資）
TRANSFER_KEYS = {
    "transfer_id",
    "from_account",
    "to_account",
    "amount",
    "purpose",
    "status",
    "confirm_time",
    "auto_cancel_time",
}
SYNTHETIC_ACCOUNTS = {"user_chen", "user_wang", "landlord_001", "mentor_acc", "seller_777", "scam_landlord"}


def _client(tmp_path, mock):
    audit = str(tmp_path / "audit.jsonl")
    app = create_app(
        audit_path=audit,
        data_dir=DATA_DIR,
        llm_client=mock,
        second_opinion_model=SecondOpinionModel(model_path=str(tmp_path / "no_model.txt")),
    )
    return TestClient(app), audit


def _lines(path):
    with open(path, "r", encoding="utf-8") as f:
        return [line for line in f.read().splitlines() if line.strip()]


def _events(path):
    lines = _lines(path)
    for line in lines:
        assert isinstance(json.loads(line), dict)  # 每行都能單獨解析（需求 20.6）
    return [AuditLogger.from_json_line(line) for line in lines]


def _check_common(path, scenario_date):
    """每一筆事件：模擬時間、合成的交易內容、所有欄位都在 JSON 裡。"""
    for line in _lines(path):
        data = json.loads(line)
        assert EVALUATION_KEYS <= set(data)
        assert data["sim_time"].startswith(scenario_date), data["sim_time"]
        assert set(data["transfer"]) <= TRANSFER_KEYS
        assert data["transfer"]["from_account"] in SYNTHETIC_ACCOUNTS
        assert data["transfer"]["to_account"] in SYNTHETIC_ACCOUNTS


def _check_evaluation(e, score, level, n_reasons, entered, rounds, choice):
    assert e.score == score
    assert e.level == level
    assert len(e.reasons) == n_reasons
    assert e.entered_conversation is entered
    assert e.conversation_rounds == rounds
    assert e.is_fallback is not None
    assert e.user_choice == choice


def test_scenario_a_audit_sequence(tmp_path):
    mock = MockBedrockClient.demo_script_b()
    client, audit = _client(tmp_path, mock)
    client.post("/api/scenario/A")
    client.post("/api/transfer/confirm")

    events = _events(audit)
    assert [e.event_type for e in events] == ["score"]
    e = events[0]
    _check_evaluation(e, 0, "LOW", 0, False, 0, "確認轉帳")
    assert e.is_fallback is False
    assert e.llm_analysis is None
    assert e.transfer["status"] == "已送出"
    assert e.transfer["amount"] == 15000 and e.transfer["purpose"] == "房租"
    assert e.sim_time == "2026-03-01T10:00:00"
    _check_common(audit, "2026-03-01")
    assert mock.calls == 0


def test_scenario_c_audit_sequences(tmp_path):
    mock = MockBedrockClient.demo_script_b()
    client, audit = _client(tmp_path, mock)

    client.post("/api/scenario/C")
    client.post("/api/transfer/confirm")
    client.post("/api/conversation/decision", json={"action": "仍要轉帳"})
    client.post("/api/scenario/C")
    client.post("/api/transfer/confirm")
    client.post("/api/conversation/decision", json={"action": "取消轉帳"})

    events = _events(audit)
    assert [e.event_type for e in events] == ["score", "send", "score", "cancel"]
    _check_evaluation(events[0], 35, "MEDIUM", 2, False, 0, None)
    _check_evaluation(events[1], 35, "MEDIUM", 2, False, 0, "仍要轉帳")
    assert events[1].transfer["status"] == "已送出"
    _check_evaluation(events[3], 35, "MEDIUM", 2, False, 0, "取消轉帳")
    assert events[3].transfer["status"] == "已取消"
    _check_common(audit, "2026-03-20")
    assert mock.calls == 0


def test_scenario_d_audit_sequence(tmp_path):
    mock = MockBedrockClient.demo_script_b()
    client, audit = _client(tmp_path, mock)
    client.post("/api/scenario/D")
    client.post("/api/transfer/confirm")
    client.post("/api/conversation/decision", json={"action": "撥打165"})

    events = _events(audit)
    assert [e.event_type for e in events] == ["score", "block", "call_165"]
    block = events[1]
    assert block.level == "BLOCK"
    assert block.reasons[0] == "收款帳號命中警示帳戶名單"
    assert block.entered_conversation is False
    assert block.transfer["status"] == "已擋下"
    assert events[2].transfer["status"] == "已擋下"
    assert events[2].user_choice == "撥打165"
    _check_common(audit, "2026-03-22")
    assert mock.calls == 0


def test_scenario_b_audit_sequence(tmp_path):
    mock = MockBedrockClient.demo_script_b()
    client, audit = _client(tmp_path, mock)
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    client.post("/api/conversation/reply", json={"text": FIRST_REPLY})
    client.post("/api/conversation/paste", json={"text": MENTOR_MESSAGE})
    client.post("/api/conversation/decision", json={"action": "延後 24 小時"})
    client.post("/api/delay/fast-forward")
    client.post("/api/delay/answer", json={"answer": "有"})
    client.post("/api/delay/answer", json={"answer": "取消"})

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
    score = events[0]
    _check_evaluation(score, 100, "HIGH", 8, True, 0, None)
    assert "50 倍" in score.reasons[0]

    turn = events[2]
    assert turn.conversation_rounds == 1
    assert turn.is_fallback is False
    assert turn.llm_analysis["scam_type"] == "假投資"

    hit = events[3]
    assert hit.matched_line_ids == [MENTOR_ID]
    assert hit.conversation_rounds == 1  # 貼上不計輪次

    delay = events[4]
    _check_evaluation(delay, 100, "HIGH", 8, True, 1, "延後24小時")
    assert delay.transfer["status"] == "延後中"
    assert delay.transfer["confirm_time"] == "2026-03-16T23:00:00"
    assert delay.llm_analysis["scam_type"] == "假投資"
    assert "稅金" in delay.llm_analysis["guessed_next_step"]

    answer = events[5]
    assert answer.user_choice == "有"
    assert answer.sim_time == "2026-03-16T23:00:00"  # 快轉後的模擬時間

    cancel = events[6]
    _check_evaluation(cancel, 100, "HIGH", 8, True, 1, "取消")
    assert cancel.transfer["status"] == "已取消"
    assert cancel.is_fallback is False
    assert set(cancel.llm_analysis) == {"scam_type", "stage", "guessed_next_step", "red_flags", "confidence"}

    # 165 只記命中的 ID；使用者輸入與貼上的原文都不在稽核檔裡
    with open(audit, "r", encoding="utf-8") as f:
        raw = f.read()
    assert raw.count(MENTOR_ID) == 1
    assert "王姐您好" not in raw
    assert "保證金今晚 12 點前匯入" not in raw
    assert FIRST_REPLY not in raw
    _check_common(audit, "2026-03-1")
    assert mock.calls == 2  # 1 次回覆 + 1 次貼上


def test_scenario_b_fallback_marks_audit(tmp_path):
    mock = MockBedrockClient.always_error("timeout")
    client, audit = _client(tmp_path, mock)
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    client.post("/api/conversation/reply", json={"text": FIRST_REPLY})
    client.post("/api/conversation/decision", json={"action": "延後 24 小時"})
    client.post("/api/delay/cancel")

    events = _events(audit)
    assert [e.event_type for e in events] == ["score", "enter_conversation", "turn", "delay", "cancel"]
    assert events[2].is_fallback is True
    assert events[2].llm_analysis is None
    assert events[3].is_fallback is True
    assert events[4].is_fallback is True
    assert events[4].user_choice == "取消這筆轉帳"


def test_delay_flow_care_call_and_auto_cancel_audited(tmp_path):
    mock = MockBedrockClient.demo_script_b()
    client, audit = _client(tmp_path, mock)
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    client.post("/api/conversation/reply", json={"text": FIRST_REPLY})
    client.post("/api/conversation/decision", json={"action": "延後 24 小時"})
    client.post("/api/backoffice/care-call")
    client.post("/api/backoffice/care-call/result", json={"result": "未接通"})
    client.post("/api/delay/fast-forward")
    client.post("/api/delay/fast-forward")

    events = _events(audit)
    assert [e.event_type for e in events] == [
        "score",
        "enter_conversation",
        "turn",
        "delay",
        "care_call_start",
        "care_call",
        "auto_cancel",
    ]
    assert events[5].care_call_result == "未接通"
    auto = events[6]
    assert auto.transfer["status"] == "已取消"
    assert auto.sim_time == "2026-03-17T23:00:00"
    _check_evaluation(auto, 100, "HIGH", 8, True, 1, "48 小時未決定，自動取消")
    assert "send" not in [e.event_type for e in events]
