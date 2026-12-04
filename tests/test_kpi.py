"""營運 KPI 與後台收款端監控的測試。

- compute_kpis 的指標定義。
- 照 Demo 腳本跑完 A、C、D、B 後的 KPI 數字。
- KPI 跨情境累計，「重設統計」只清 KPI。
- 收款端偵測只在後台顯示：A–D 的風險等級、分數與警示名單都不變。
"""

import os

from fastapi.testclient import TestClient

from app.kpi import KpiEntry, compute_kpis
from app.llm_client import MockBedrockClient
from app.main import create_app
from app.second_opinion import SecondOpinionModel

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
FIRST_REPLY = "是投資群組的老師說要先繳保證金才能出金。"
MENTOR_MESSAGE = "王姐您好，保證金今晚 12 點前匯入才能出金喔，有問題加我 LINE：fake_mentor_888"


def _client(tmp_path):
    app = create_app(
        audit_path=str(tmp_path / "audit.jsonl"),
        data_dir=DATA_DIR,
        llm_client=MockBedrockClient.demo_script_b(),
        second_opinion_model=SecondOpinionModel(model_path=str(tmp_path / "no_model.txt")),
    )
    return TestClient(app)


def _bo(client):
    return client.get("/api/state").json()["back_office"]


def _ok(resp):
    assert resp.status_code == 200, resp.text
    return resp.json()


def _run_demo_script(client):
    """docs/demo-script.md 的順序：A → C（取消）→ D → B（對話、貼上、延後、快轉、有、取消）。"""
    _ok(client.post("/api/scenario/A"))
    _ok(client.post("/api/transfer/confirm"))

    _ok(client.post("/api/scenario/C"))
    _ok(client.post("/api/transfer/confirm"))
    _ok(client.post("/api/conversation/decision", json={"action": "取消轉帳"}))

    _ok(client.post("/api/scenario/D"))
    _ok(client.post("/api/transfer/confirm"))

    _ok(client.post("/api/scenario/B"))
    _ok(client.post("/api/transfer/confirm"))
    _ok(client.post("/api/conversation/reply", json={"text": FIRST_REPLY}))
    _ok(client.post("/api/conversation/paste", json={"text": MENTOR_MESSAGE}))
    _ok(client.post("/api/conversation/decision", json={"action": "延後 24 小時"}))
    _ok(client.post("/api/delay/fast-forward"))
    _ok(client.post("/api/delay/answer", json={"answer": "有"}))
    _ok(client.post("/api/delay/answer", json={"answer": "取消"}))


def test_compute_kpis_empty():
    k = compute_kpis([])
    assert k["total"] == 0
    assert k["interrupted"]["rate"] is None
    assert k["warned"]["sent_rate"] is None
    assert k["conversation"]["avg_rounds"] is None
    assert k["amounts"] == {"protected": 0, "sent": 0, "pending": 0}


def test_compute_kpis_definitions():
    k = compute_kpis(
        [
            KpiEntry(amount=1000, level="LOW", status="已送出"),
            KpiEntry(amount=2000, level="MEDIUM", status="已送出"),
            KpiEntry(amount=3000, level="MEDIUM", status="已取消"),
            KpiEntry(amount=4000, level="MEDIUM", status=""),
            KpiEntry(amount=5000, level="BLOCK", status="已擋下"),
            KpiEntry(
                amount=6000, level="HIGH", status="已取消", entered_conversation=True, rounds=4,
                llm_calls=5, fallback_calls=1, hits_165=1, delayed=True, auto_cancelled=True, care_calls=2,
            ),
        ]
    )
    assert k["total"] == 6
    assert k["by_level"] == {"LOW": 1, "MEDIUM": 3, "HIGH": 1, "BLOCK": 1}
    assert k["interrupted"] == {"count": 5, "rate": round(5 / 6, 4)}
    assert k["amounts"] == {"protected": 3000 + 5000 + 6000, "sent": 3000, "pending": 4000}
    # 中、高風險且已決定：2000 送出、3000 取消、6000 取消 → 1/3 仍送出（BLOCK 不算）
    assert k["warned"] == {"count": 4, "decided": 3, "sent": 1, "sent_rate": round(1 / 3, 4)}
    assert k["conversation"] == {
        "entered": 1, "avg_rounds": 4.0, "llm_calls": 5, "fallback_calls": 1,
        "fallback_rate": 0.2, "hits_165": 1,
    }
    assert k["delay"] == {"delayed": 1, "cancelled": 1, "auto_cancelled": 1, "sent": 0, "open": 0, "care_calls": 2}


def test_demo_script_kpis(tmp_path):
    client = _client(tmp_path)
    _run_demo_script(client)
    k = _bo(client)["kpi"]
    assert k["total"] == 4
    assert k["by_level"] == {"LOW": 1, "MEDIUM": 1, "HIGH": 1, "BLOCK": 1}
    assert k["interrupted"] == {"count": 3, "rate": 0.75}
    # 守住：C 3,000（取消）＋ D 8,000（擋下）＋ B 150,000（延後後取消）；送出：A 15,000
    assert k["amounts"] == {"protected": 161000, "sent": 15000, "pending": 0}
    assert k["warned"] == {"count": 2, "decided": 2, "sent": 0, "sent_rate": 0.0}
    assert k["conversation"]["entered"] == 1
    assert k["conversation"]["avg_rounds"] == 1.0
    assert k["conversation"]["llm_calls"] == 2  # 1 輪回覆 + 1 則貼上
    assert k["conversation"]["fallback_rate"] == 0.0
    assert k["conversation"]["hits_165"] == 1
    assert k["delay"]["delayed"] == 1
    assert k["delay"]["cancelled"] == 1
    assert k["delay"]["sent"] == 0
    assert k["mule"] == {"needs_review": 2, "watch": 1, "reports": 0}


def test_kpi_survives_scenario_load_and_resets_on_request(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/A"))
    _ok(client.post("/api/transfer/confirm"))
    _ok(client.post("/api/scenario/D"))
    assert _bo(client)["kpi"]["total"] == 1  # 載入情境不清 KPI
    _ok(client.post("/api/transfer/confirm"))
    assert _bo(client)["kpi"]["total"] == 2

    reset = _ok(client.post("/api/backoffice/kpi/reset"))
    assert reset["total"] == 0
    bo = _bo(client)
    assert bo["kpi"]["total"] == 0
    # 重設統計不影響目前這筆轉帳的後台資料
    assert bo["risk"]["level"] == "BLOCK"
    assert bo["final_decision"]["status"] == "已擋下"


def test_kpi_counts_delay_after_new_transfer_clears_delay_list(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/B"))
    _ok(client.post("/api/transfer/confirm"))
    _ok(client.post("/api/conversation/decision", json={"action": "延後 24 小時"}))
    _ok(client.post("/api/scenario/A"))  # 延後中清單被清掉，但 KPI 仍記得這筆延後過
    k = _bo(client)["kpi"]
    assert k["delay"]["delayed"] == 1
    assert k["delay"]["open"] == 1
    assert k["amounts"]["pending"] == 150000


def test_mule_panel_is_display_only(tmp_path):
    client = _client(tmp_path)
    expected = {"A": (0, "LOW"), "B": (100, "HIGH"), "C": (35, "MEDIUM"), "D": (30, "BLOCK")}
    current = {}
    for scn, (score, level) in expected.items():
        _ok(client.post(f"/api/scenario/{scn}"))
        r = _ok(client.post("/api/transfer/confirm"))
        assert (r["risk"]["score"], r["risk"]["level"]) == (score, level)
        current[scn] = _bo(client)["mule"]["current"]

    assert current["A"]["level"] == "LOW"
    assert current["B"]["account_id"] == "mentor_acc"
    assert current["B"]["needs_review"] is True
    assert current["C"]["level"] == "MEDIUM"
    assert current["D"]["is_watchlisted"] is True

    mule = _bo(client)["mule"]
    assert [a["account_id"] for a in mule["accounts"]][:2] == ["acct_0381", "mentor_acc"]
    # 偵測不會自動把帳戶加進警示名單：B 的收款帳戶仍不是 BLOCK
    _ok(client.post("/api/scenario/B"))
    assert _ok(client.post("/api/transfer/confirm"))["risk"]["level"] == "HIGH"


def test_mule_current_is_none_for_unknown_payee(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/A"))
    _ok(client.post("/api/transfer/confirm", json={"to_account": "not_in_data"}))
    mule = _bo(client)["mule"]
    assert mule["current_account"] == "not_in_data"
    assert mule["current"] is None
