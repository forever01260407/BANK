"""後台狀態 API 的測試（任務 13.3、14.5；需求 18.2–18.8、19.2、19.4）。

每個改變狀態的 API 呼叫後，下一次 GET /api/state 的 back_office 立即反映；
沒有猜測時顯示「無」；備援輪次標記為備援；模型第二意見只顯示、不改變等級與流程。
"""

import os
from datetime import datetime

import numpy as np
from fastapi.testclient import TestClient

from app.llm_client import MockBedrockClient
from app.main import create_app
from app.second_opinion import MANUAL_REVIEW_LABEL, UNAVAILABLE_MESSAGE, SecondOpinionModel

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
MENTOR_MESSAGE = "王姐您好，保證金今晚 12 點前匯入才能出金喔，有問題加我 LINE：fake_mentor_888"


class StubBooster:
    def __init__(self, prob):
        self.prob = prob

    def predict(self, X, pred_contrib=False):
        n = len(X)
        if pred_contrib:
            return np.array([[0.2, 0.9, -0.4, 0.6, 0.1, 0.0, 0.0, -1.0]] * n)
        return np.array([self.prob] * n)


def _client(tmp_path, mock=None, model=None):
    if model is None:
        model = SecondOpinionModel(model_path=str(tmp_path / "no_model.txt"))
    app = create_app(
        audit_path=str(tmp_path / "audit.jsonl"),
        data_dir=DATA_DIR,
        llm_client=mock if mock is not None else MockBedrockClient.demo_script_b(),
        second_opinion_model=model,
    )
    return TestClient(app)


def _bo(client):
    return client.get("/api/state").json()["back_office"]


def _decision(client, action):
    r = client.post("/api/conversation/decision", json={"action": action})
    assert r.status_code == 200, r.text
    return r.json()


def test_initial_state_has_fixed_structure(tmp_path):
    bo = _bo(_client(tmp_path))
    assert set(bo) >= {
        "risk",
        "analysis",
        "hits_165",
        "red_flags_165",
        "final_decision",
        "delayed_list",
        "care_calls",
        "second_opinion",
    }
    assert bo["risk"] is None
    assert bo["second_opinion"] is None
    assert bo["analysis"]["entered"] is False
    assert bo["final_decision"]["choice_label"] == "—"


def test_scenario_a_low(tmp_path):
    client = _client(tmp_path)
    client.post("/api/scenario/A")
    client.post("/api/transfer/confirm")
    bo = _bo(client)
    assert bo["risk"]["score"] == 0
    assert bo["risk"]["level"] == "LOW"
    assert bo["risk"]["level_label"] == "低風險"
    assert bo["risk"]["rules"] == []
    assert bo["risk"]["reason_count"] == 0
    assert "確認轉帳" in bo["final_decision"]["choice"]
    assert bo["final_decision"]["status"] == "已送出"
    assert bo["analysis"]["entered"] is False


def test_scenario_c_medium_rules_and_choice(tmp_path):
    client = _client(tmp_path)
    client.post("/api/scenario/C")
    client.post("/api/transfer/confirm")
    bo = _bo(client)
    risk = bo["risk"]
    assert (risk["score"], risk["level"]) == (35, "MEDIUM")
    assert [r["code"] for r in risk["rules"]] == ["R8", "R1"]
    assert [r["weight"] for r in risk["rules"]] == [20, 15]
    assert risk["rules"][0]["name"] == "近 24 小時多人匯入"
    assert risk["rules"][0]["reason"] == risk["reasons"][0]
    assert risk["reason_count"] == 2
    assert bo["final_decision"]["choice_label"] == "尚未決定"

    _decision(client, "取消轉帳")
    bo = _bo(client)
    assert bo["final_decision"]["choice"] == "取消轉帳"
    assert bo["final_decision"]["status"] == "已取消"


def test_scenario_d_block_shows_watchlist_rule_first(tmp_path):
    client = _client(tmp_path, model=SecondOpinionModel(booster=StubBooster(0.05)))
    client.post("/api/scenario/D")
    client.post("/api/transfer/confirm")
    bo = _bo(client)
    assert bo["risk"]["level"] == "BLOCK"
    assert bo["risk"]["level_label"] == "直接擋下"
    assert bo["risk"]["rules"][0]["code"] == "名單"
    assert bo["risk"]["rules"][0]["reason"] == "收款帳號命中警示帳戶名單"
    assert bo["risk"]["reasons"][0] == "收款帳號命中警示帳戶名單"
    assert bo["final_decision"]["status"] == "已擋下"
    so = bo["second_opinion"]
    assert so["available"] is True
    assert so["comparison_skipped"] is True
    assert so["needs_manual_review"] is False


def test_scenario_b_full_back_office(tmp_path):
    client = _client(tmp_path)
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    bo = _bo(client)
    risk = bo["risk"]
    assert (risk["score"], risk["level"]) == (100, "HIGH")
    # design.md 寫 7 條，但 B 的收款帳號沒有轉帳歷史，R1 也命中，實際為 8 條
    assert risk["reason_count"] == 8
    assert "50 倍" in risk["reasons"][0]
    assert [r["code"] for r in risk["rules"]] == ["R3", "R2", "R4", "R1", "R7", "R9", "R10", "R5"]
    assert bo["analysis"]["entered"] is True
    assert bo["analysis"]["rounds"] == 0
    assert bo["analysis"]["guessed_next_step"] == "無"
    assert bo["final_decision"]["choice_label"] == "尚未決定"

    client.post("/api/conversation/reply", json={"text": "是投資群組的老師說要先繳保證金才能出金。"})
    bo = _bo(client)
    row = bo["analysis"]["turns"][0]
    assert row["label"] == "第 1 輪"
    assert row["scam_type"] == "假投資"
    assert row["stage"] == "要求保證金"
    assert "稅金" in row["guessed_next_step"]
    assert row["is_fallback"] is False and row["fallback_label"] is None
    assert row["red_flags"]
    assert 0.0 <= row["confidence"] <= 1.0
    assert bo["analysis"]["current_scam_type"] == "假投資"
    assert "稅金" in bo["analysis"]["guessed_next_step"]

    client.post("/api/conversation/paste", json={"text": MENTOR_MESSAGE})
    bo = _bo(client)
    assert bo["hits_165"] == [{"paste_no": 1, "line_ids": ["fake_mentor_888"]}]
    assert "fake_mentor_888" in bo["red_flags_165"][0]
    paste_row = bo["analysis"]["turns"][1]
    assert paste_row["kind"] == "paste" and paste_row["hit_165"] is True
    assert bo["analysis"]["rounds"] == 1
    assert bo["risk"]["level"] == "HIGH"

    _decision(client, "延後 24 小時")
    bo = _bo(client)
    assert len(bo["delayed_list"]) == 1
    assert bo["delayed_list"][0]["scam_type"] == "假投資"
    assert bo["final_decision"]["choice"] == "延後 24 小時"
    assert bo["final_decision"]["status"] == "延後中"

    client.post("/api/backoffice/care-call")
    client.post("/api/backoffice/care-call/result", json={"result": "已接通、確認是詐騙"})
    bo = _bo(client)
    assert [c["result"] for c in bo["care_calls"]] == ["已接通、確認是詐騙"]
    assert bo["final_decision"]["status"] == "延後中"  # 專員不能替使用者決定

    client.post("/api/delay/fast-forward")
    client.post("/api/delay/answer", json={"answer": "有"})
    assert _bo(client)["final_decision"]["choice"] == "有"
    client.post("/api/delay/answer", json={"answer": "取消"})
    bo = _bo(client)
    assert bo["final_decision"]["choice"] == "取消"
    assert bo["final_decision"]["status"] == "已取消"
    assert bo["delayed_list"] == []
    assert len(bo["care_calls"]) == 1  # 關懷電話紀錄在取消後仍保留


def test_fallback_turn_is_marked_and_guess_is_none(tmp_path):
    client = _client(tmp_path, mock=MockBedrockClient.always_error("timeout"))
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    client.post("/api/conversation/reply", json={"text": "老師說要先繳保證金"})
    bo = _bo(client)
    row = bo["analysis"]["turns"][0]
    assert row["is_fallback"] is True
    assert row["fallback_label"] == "備援回覆"
    assert row["guessed_next_step"] == "無"
    assert row["scam_type"] is None
    assert bo["analysis"]["any_fallback"] is True
    assert bo["analysis"]["guessed_next_step"] == "無"

    _decision(client, "延後 24 小時")
    assert _bo(client)["delayed_list"][0]["guessed_next_step"] == "無"


def test_second_opinion_missing_model_does_not_change_flow(tmp_path):
    client = _client(tmp_path)  # 指向不存在的模型檔
    for scn, level, screen in (
        ("A", "LOW", "success"),
        ("B", "HIGH", "conversation"),
        ("C", "MEDIUM", "medium_card"),
        ("D", "BLOCK", "blocked"),
    ):
        client.post(f"/api/scenario/{scn}")
        r = client.post("/api/transfer/confirm").json()
        assert r["risk"]["level"] == level
        assert r["screen"] == screen
        so = _bo(client)["second_opinion"]
        assert so["available"] is False
        assert so["message"] == UNAVAILABLE_MESSAGE
        assert so["status"] == "模型未載入"


def test_second_opinion_shown_but_never_changes_level(tmp_path):
    # 模型說 LOW（10 分）、規則說 HIGH → 建議人工複查；等級與畫面仍照規則
    client = _client(tmp_path, model=SecondOpinionModel(booster=StubBooster(0.10)))
    client.post("/api/scenario/B")
    r = client.post("/api/transfer/confirm").json()
    assert r["risk"]["level"] == "HIGH"
    assert r["screen"] == "conversation"
    state = client.get("/api/state").json()
    so = state["back_office"]["second_opinion"]
    assert state["second_opinion"] == so
    assert so["available"] is True
    assert (so["score"], so["level"]) == (10, "LOW")
    assert so["needs_manual_review"] is True
    assert so["manual_review_label"] == MANUAL_REVIEW_LABEL
    assert [f["name"] for f in so["top_features"]] == ["轉帳金額", "轉帳後餘額", "轉帳前餘額"]

    # A：規則 LOW、模型 LOW → 不需要人工複查
    client.post("/api/scenario/A")
    r = client.post("/api/transfer/confirm").json()
    assert r["screen"] == "success"
    so = _bo(client)["second_opinion"]
    assert so["needs_manual_review"] is False
    assert so["manual_review_label"] is None


def test_scenario_reload_clears_back_office(tmp_path):
    client = _client(tmp_path)
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    client.post("/api/scenario/A")
    bo = _bo(client)
    assert bo["risk"] is None
    assert bo["second_opinion"] is None
    assert bo["analysis"]["turns"] == []
    assert bo["final_decision"]["choice"] is None


def test_sim_time_used_for_care_call_log(tmp_path):
    client = _client(tmp_path)
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    _decision(client, "延後 24 小時")
    client.post("/api/backoffice/care-call")
    client.post("/api/backoffice/care-call/result", json={"result": "未接通"})
    call = _bo(client)["care_calls"][0]
    assert call["sim_time"] == datetime(2026, 3, 15, 23, 0, 0).isoformat()
