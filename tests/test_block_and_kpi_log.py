"""擋下（D）畫面的說明與通報，以及後台 KPI 的等級處理結果、轉帳紀錄。

- 擋下是規定：沒有任何方式能送出；說明文字依用途挑選，固定、不呼叫 LLM。
- 通報收款人只是附註：不改變人頭帳戶分數與等級，也不改變警示名單；「重設統計」會清掉。
- KPI 的轉帳紀錄只描述發生過的步驟，最新的在上面；各等級結果的筆數加起來等於評估筆數。
"""

import os

from fastapi.testclient import TestClient
from hypothesis import given, settings
from hypothesis import strategies as st

from app.block_guide import GENERIC, INVESTMENT, RENTAL, REPORT_CHANNELS, SHOPPING, pick_guide
from app.kpi import KpiEntry, compute_kpis, journey
from app.llm_client import MockBedrockClient
from app.main import create_app
from app.second_opinion import SecondOpinionModel

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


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


def test_pick_guide_by_purpose():
    assert pick_guide("訂金") is RENTAL
    assert pick_guide("押金") is RENTAL
    assert pick_guide("投資") is INVESTMENT
    assert pick_guide("網拍（二手票）") is SHOPPING
    assert pick_guide("生日禮物") is GENERIC


def test_block_screen_explains_and_cannot_send(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/D"))
    r = _ok(client.post("/api/transfer/confirm"))
    assert r["screen"] == "blocked"
    b = client.get("/api/state").json()["block"]
    assert b["amount"] == 8000
    assert b["topic"] == "租屋"
    assert "暫停所有交易" in b["why"]
    # 第一條（命中警示名單）已在標題說明，其他理由另外列出
    assert b["other_reasons"] == ["這是你第一次轉帳給這個收款人", "收款帳戶開戶僅 9 天"]
    assert any("改匯" in m for m in b["next_moves"])
    assert "另一個帳戶" in b["new_account_warning"]
    assert b["report"] is None
    # 擋下沒有任何送出的方式
    for action in ("確認送出", "仍要轉帳", "我已確認，仍要轉帳"):
        assert client.post("/api/conversation/decision", json={"action": action}).status_code == 409
    assert client.post("/api/conversation/handoff").status_code == 409


def test_report_payee_is_note_only_and_once(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/D"))
    _ok(client.post("/api/transfer/confirm"))
    before = client.get("/api/state").json()["back_office"]["mule"]["current"]

    assert client.post("/api/block/report", json={"channel": "隨便"}).status_code == 400
    r = _ok(client.post("/api/block/report", json={"channel": "LINE 或私訊"}))
    assert r["block"]["report"]["channel"] == "LINE 或私訊"
    assert r["transfer"]["status"] == "已擋下"
    assert client.post("/api/block/report", json={"channel": "電話"}).status_code == 409

    state = client.get("/api/state").json()
    bo = state["back_office"]
    after = bo["mule"]["current"]
    # 通報不改變分數、等級與警示狀態
    assert (after["score"], after["level"], after["is_watchlisted"]) == (
        before["score"],
        before["level"],
        before["is_watchlisted"],
    )
    assert after["reports"] == 1 and after["report_channels"] == ["LINE 或私訊"]
    assert bo["final_decision"]["choice"] == "系統擋下；使用者通報收款人"
    assert bo["kpi"]["block"] == {"count": 1, "reported": 1, "amount": 8000}
    assert bo["kpi"]["mule"]["reports"] == 1
    assert bo["kpi"]["log"][0]["steps"] == ["警示帳戶擋下", "使用者通報收款人"]

    # 重設統計會清掉通報
    _ok(client.post("/api/backoffice/kpi/reset"))
    assert client.get("/api/state").json()["back_office"]["mule"]["current"]["reports"] == 0


def test_report_only_when_blocked(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/A"))
    _ok(client.post("/api/transfer/confirm"))
    assert client.post("/api/block/report", json={"channel": REPORT_CHANNELS[0]}).status_code == 409
    assert client.get("/api/state").json()["block"] is None


def test_kpi_log_for_demo_order(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/A"))
    _ok(client.post("/api/transfer/confirm"))
    _ok(client.post("/api/scenario/C"))
    _ok(client.post("/api/transfer/confirm"))
    _ok(client.post("/api/recheck/start"))
    for text in ("對方叫我加 LINE 私下聊", "有", "有"):
        _ok(client.post("/api/recheck/answer", json={"text": text}))
    _ok(client.post("/api/conversation/decision", json={"action": "取消轉帳"}))
    _ok(client.post("/api/scenario/D"))
    _ok(client.post("/api/transfer/confirm"))
    _ok(client.post("/api/scenario/B"))
    _ok(client.post("/api/transfer/confirm"))
    tid = _ok(client.post("/api/conversation/handoff"))["transfer"]["transfer_id"]
    _ok(client.post("/api/backoffice/care-call", json={"transfer_id": tid}))
    _ok(client.post("/api/backoffice/care-call/result", json={"transfer_id": tid, "result": "已接通、確認是詐騙"}))
    _ok(client.post("/api/conversation/decision", json={"action": "取消"}))

    k = client.get("/api/state").json()["back_office"]["kpi"]
    assert [r["owner"] for r in k["log"]] == ["王阿姨", "小陳", "小陳", "小陳"]
    b, d, c, a = k["log"]
    assert a["steps"] == ["直接放行"] and a["status_label"] == "已送出"
    assert c["steps"] == ["中風險提示卡", "幫我確認一下 35→90 分"]
    assert (c["level"], c["final_level"], c["status_label"]) == ("MEDIUM", "HIGH", "已取消")
    assert d["steps"] == ["警示帳戶擋下"] and d["outcome"] == "blocked"
    assert b["steps"] == ["一分鐘對話 0 輪", "專員：確認是詐騙", "延後 24 小時", "關懷電話 1 通"]
    assert k["outcomes"]["MEDIUM"] == {"total": 1, "sent": 0, "cancelled": 1, "blocked": 0, "open": 0}
    assert k["outcomes"]["BLOCK"]["blocked"] == 1


def test_journey_steps_for_delay_and_waiting():
    e = KpiEntry(
        amount=100,
        level="HIGH",
        status="已取消",
        entered_conversation=True,
        rounds=2,
        hits_165=1,
        delayed=True,
        care_calls=1,
        handoffs=2,
        agent_results=("no_answer",),
    )
    assert journey(e) == [
        "一分鐘對話 2 輪",
        "貼上命中 165",
        "專員：未接通",
        "專員：等待接聽",
        "延後 24 小時",
        "關懷電話 1 通",
    ]


_STATUSES = st.sampled_from(["", "已送出", "已取消", "已擋下", "延後中"])
_LEVELS = st.sampled_from(["LOW", "MEDIUM", "HIGH", "BLOCK"])


@settings(max_examples=60, deadline=None)
@given(st.lists(st.tuples(_LEVELS, _STATUSES, st.integers(1, 200000)), max_size=12))
def test_outcomes_add_up_and_log_is_newest_first(rows):
    entries = [KpiEntry(amount=amt, level=lv, status=s, ref=f"T{i:04d}") for i, (lv, s, amt) in enumerate(rows)]
    k = compute_kpis(entries)
    assert sum(v["total"] for v in k["outcomes"].values()) == k["total"] == len(rows)
    for v in k["outcomes"].values():
        assert v["sent"] + v["cancelled"] + v["blocked"] + v["open"] == v["total"]
    assert [r["ref"] for r in k["log"]] == [e.ref for e in reversed(entries)]
    assert all(r["steps"] for r in k["log"])
