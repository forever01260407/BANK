"""中風險「幫我確認一下」重新評估，與「轉接反詐專員」的測試。

- 題庫依用途挑選；打字回答用關鍵字對應選項，對不上就是「不太確定」（0 分）。
- 重新評估只用固定加減分：同樣的答案一定得到同樣的分數與等級，不會變成 BLOCK。
- C 答出風險 → 提高為 HIGH，後續要再確認才能送出；答得安心 → 降為 LOW，可以直接送出。
- 轉接專員時轉帳保留（不延後）；專員只能回報結果，確認沒問題後仍要使用者自己按「確認送出」。
"""

import os

from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app.llm_client import MockBedrockClient
from app.main import create_app
from app.models import RiskResult
from app.recheck import (
    GENERIC,
    INVESTMENT,
    ONLINE_SHOPPING,
    UNSURE,
    Recheck,
    match_option,
    pick_questions,
)
from app.second_opinion import SecondOpinionModel

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
BASE_C = RiskResult(score=35, level="MEDIUM", reasons=["收款帳戶異常", "第一次轉帳"], hit_rules=["R8", "R1"])


def _client(tmp_path):
    app = create_app(
        audit_path=str(tmp_path / "audit.jsonl"),
        data_dir=DATA_DIR,
        llm_client=MockBedrockClient.demo_script_b(),
        second_opinion_model=SecondOpinionModel(model_path=str(tmp_path / "no_model.txt")),
    )
    return TestClient(app)


def _ok(resp):
    assert resp.status_code == 200, resp.text
    return resp.json()


# --- 題庫與對應 -------------------------------------------------------------------


def test_pick_questions_by_purpose():
    assert pick_questions("網拍（二手票）")[1] is ONLINE_SHOPPING
    assert pick_questions("投資")[1] is INVESTMENT
    assert pick_questions("保證金")[1] is INVESTMENT
    assert pick_questions("房租")[1] is GENERIC


def test_match_option_by_label_keyword_and_unsure():
    q = ONLINE_SHOPPING[1]
    assert match_option(q, "有").label == "有"
    assert match_option(q, "沒有").label == "沒有"  # 「沒有」不會被「有」搶走
    assert match_option(q, "他說直接匯款比較快，有啦").label == "有"
    assert match_option(q, "嗯……").label == UNSURE.label


@settings(max_examples=60, deadline=None)
@given(st.lists(st.integers(min_value=0, max_value=3), min_size=3, max_size=3), st.integers(0, 59))
def test_recheck_is_deterministic_and_never_blocks(picks, base_score):
    base = RiskResult(score=base_score, level="MEDIUM", reasons=["r"], hit_rules=["R1"])

    def run():
        rc = Recheck(base, "網拍", 3000)
        for q, i in zip(rc.questions, picks):
            rc.answer(q.options[min(i, len(q.options) - 1)].label)
        return rc.result

    a, b = run(), run()
    assert a == b
    assert 0 <= a.score <= 100
    assert a.level in ("LOW", "MEDIUM", "HIGH")


# --- C：重新評估 -----------------------------------------------------------------


def _start_c(client):
    _ok(client.post("/api/scenario/C"))
    r = _ok(client.post("/api/transfer/confirm"))
    assert r["screen"] == "medium_card"
    r = _ok(client.post("/api/recheck/start"))
    assert r["screen"] == "recheck"
    assert r["recheck"]["topic"] == "網購"
    return r


def test_c_risky_answers_raise_to_high_and_need_reconfirm(tmp_path):
    client = _client(tmp_path)
    _start_c(client)
    for text in ("對方叫我加 LINE 私下聊", "有", "有啊，他說今天不匯就賣別人"):
        r = _ok(client.post("/api/recheck/answer", json={"text": text}))
    assert r["screen"] == "recheck_result"
    assert r["base_risk"]["score"] == 35
    assert r["risk"]["level"] == "HIGH" and r["risk"]["score"] == 90
    assert r["risk"]["reasons"][0].startswith("你說：")

    # 高風險：「仍要轉帳」要再確認；返回回到結果畫面
    r = _ok(client.post("/api/conversation/decision", json={"action": "我已確認，仍要轉帳"}))
    assert r["screen"] == "reconfirm"
    r = _ok(client.post("/api/conversation/decision", json={"action": "返回"}))
    assert r["screen"] == "recheck_result"
    # 也可以延後 24 小時
    r = _ok(client.post("/api/conversation/decision", json={"action": "延後24小時"}))
    assert r["transfer"]["status"] == "延後中"


def test_c_reassuring_answers_lower_to_low_and_send(tmp_path):
    client = _client(tmp_path)
    _start_c(client)
    for text in ("在拍賣平台上，訊息都在平台裡", "沒有", "沒有"):
        r = _ok(client.post("/api/recheck/answer", json={"text": text}))
    assert r["risk"]["level"] == "LOW"
    r = _ok(client.post("/api/conversation/decision", json={"action": "仍要轉帳"}))
    assert r["screen"] == "success"
    assert r["transfer"]["status"] == "已送出"


def test_recheck_only_from_medium_card(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/B"))
    _ok(client.post("/api/transfer/confirm"))
    assert client.post("/api/recheck/start").status_code == 409
    assert client.post("/api/recheck/answer", json={"text": "有"}).status_code == 409


# --- 轉接專員 ---------------------------------------------------------------------


def _start_b(client):
    _ok(client.post("/api/scenario/B"))
    r = _ok(client.post("/api/transfer/confirm"))
    assert r["screen"] == "conversation"


def test_handoff_keeps_transfer_pending_and_agent_cannot_send(tmp_path):
    client = _client(tmp_path)
    _start_b(client)
    r = _ok(client.post("/api/handoff/request"))
    assert r["screen"] == "handoff"
    assert r["handoff"]["status"] == "waiting"
    assert r["transfer"]["status"] == ""  # 保留，沒有延後

    r = _ok(client.post("/api/handoff/result", json={"result": "確認沒有問題"}))
    assert r["handoff"]["status"] == "ok"
    assert r["transfer"]["status"] == ""  # 專員不能替使用者送出
    # 結果只能回報一次
    assert client.post("/api/handoff/result", json={"result": "確認是詐騙"}).status_code == 409

    r = _ok(client.post("/api/conversation/decision", json={"action": "確認送出"}))
    assert r["screen"] == "success" and r["transfer"]["status"] == "已送出"
    state = client.get("/api/state").json()
    assert state["back_office"]["final_decision"]["choice"] == "專員確認後送出"


def test_handoff_scam_then_cancel(tmp_path):
    client = _client(tmp_path)
    _start_b(client)
    _ok(client.post("/api/handoff/request"))
    r = _ok(client.post("/api/handoff/result", json={"result": "確認是詐騙"}))
    assert r["handoff"]["status"] == "scam"
    # 專員說是詐騙時，「確認送出」不能直接用
    assert client.post("/api/conversation/decision", json={"action": "確認送出"}).status_code == 409
    r = _ok(client.post("/api/conversation/decision", json={"action": "取消"}))
    assert r["transfer"]["status"] == "已取消"


def test_handoff_no_answer_can_retry_or_delay(tmp_path):
    client = _client(tmp_path)
    _start_b(client)
    _ok(client.post("/api/handoff/request"))
    _ok(client.post("/api/handoff/result", json={"result": "未接通"}))
    r = _ok(client.post("/api/handoff/request"))  # 再轉接一次
    assert r["handoff"]["status"] == "waiting"
    assert r["handoff"]["from"] == "conversation"
    _ok(client.post("/api/handoff/result", json={"result": "未接通"}))
    r = _ok(client.post("/api/conversation/decision", json={"action": "延後24小時"}))
    assert r["transfer"]["status"] == "延後中"


def test_handoff_back_returns_to_conversation(tmp_path):
    client = _client(tmp_path)
    _start_b(client)
    _ok(client.post("/api/handoff/request"))
    r = _ok(client.post("/api/conversation/decision", json={"action": "返回"}))
    assert r["screen"] == "conversation"
    assert client.get("/api/state").json()["handoff"] is None


def test_handoff_rejects_bad_result_and_low_risk(tmp_path):
    client = _client(tmp_path)
    _start_b(client)
    _ok(client.post("/api/handoff/request"))
    assert client.post("/api/handoff/result", json={"result": "幫他送出"}).status_code == 400
    _ok(client.post("/api/scenario/A"))
    _ok(client.post("/api/transfer/confirm"))  # LOW 直接成功
    assert client.post("/api/handoff/request").status_code == 409


def test_opening_quick_replies(tmp_path):
    client = _client(tmp_path)
    _start_b(client)
    conv = client.get("/api/state").json()["conversation"]
    assert [m["kind"] for m in conv["messages"]] == ["opening"] * 3
    assert conv["quick_replies"] == ["有，對方正在教我", "沒有，是我自己決定的", "不方便說"]
    r = _ok(client.post("/api/conversation/reply", json={"text": "有，對方正在教我"}))
    assert r["conversation"]["quick_replies"] == ["是", "不是", "不太確定"]


def test_kpi_counts_recheck_and_handoff(tmp_path):
    client = _client(tmp_path)
    _start_c(client)
    for text in ("對方叫我加 LINE 私下聊", "有", "有"):
        _ok(client.post("/api/recheck/answer", json={"text": text}))
    _ok(client.post("/api/conversation/decision", json={"action": "取消轉帳"}))
    _start_b(client)
    _ok(client.post("/api/handoff/request"))
    _ok(client.post("/api/handoff/result", json={"result": "未接通"}))
    _ok(client.post("/api/handoff/request"))
    _ok(client.post("/api/handoff/result", json={"result": "確認是詐騙"}))
    _ok(client.post("/api/conversation/decision", json={"action": "取消"}))

    k = client.get("/api/state").json()["back_office"]["kpi"]
    assert k["recheck"] == {"count": 1, "raised": 1, "lowered": 0}
    assert k["handoff"] == {"count": 2, "transfers": 1, "scam": 1, "ok": 0, "no_answer": 1, "cancelled": 1}
    # 等級分布仍以第一次評估為準：C 算中風險
    assert k["by_level"]["MEDIUM"] == 1 and k["by_level"]["HIGH"] == 1
