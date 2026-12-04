"""手機 App 首頁資料（state["app"]）的測試。

- 載入情境後顯示合成帳戶的餘額、帳號、約定帳戶與最近交易。
- 已送出的轉帳會扣餘額、排在最近交易最前面；連續送兩筆都會算進去。
- 攔截、延後中的轉帳不扣餘額；重新載入情境會回到原始餘額。
- App 資料只供顯示，不改變風險等級。
"""

import os

from fastapi.testclient import TestClient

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


def _app(client):
    return client.get("/api/state").json()["app"]


def test_app_payload_after_loading_scenario(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/B"))
    app = _app(client)
    assert app["owner"] == "王阿姨"
    assert app["account_no"] == "999-0027-881203"
    assert app["balance"] == 158000
    assert app["designated"] == [{"account_id": "mentor_acc", "nickname": "投資老師", "added_days_ago": 3}]
    assert app["sent"] == []


def test_sent_transfers_reduce_balance_and_lead_recent(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/A"))
    before = _app(client)
    assert before["balance"] == 48000
    assert [t["sim_time"][:10] for t in before["recent"]] == ["2025-11-01", "2025-10-01", "2025-09-01"]

    assert _ok(client.post("/api/transfer/confirm"))["risk"]["level"] == "LOW"
    after = _app(client)
    assert after["balance"] == 33000
    assert after["recent"][0]["nickname"] == "房東 林先生"
    assert after["recent"][0]["amount"] == 15000
    assert after["recent"][0]["sim_time"].startswith("2026-03-01")
    assert len(after["sent"]) == 1

    # 完成後在 App 裡再轉一次：兩筆都扣
    _ok(client.post("/api/transfer/confirm"))
    again = _app(client)
    assert again["balance"] == 18000
    assert [t["sim_time"][:10] for t in again["recent"][:3]] == ["2026-03-01", "2026-03-01", "2025-11-01"]

    # 重新載入情境回到原始資料
    _ok(client.post("/api/scenario/A"))
    assert _app(client)["balance"] == 48000
    assert _app(client)["sent"] == []


def test_blocked_and_delayed_transfers_do_not_reduce_balance(tmp_path):
    client = _client(tmp_path)
    _ok(client.post("/api/scenario/D"))
    assert _ok(client.post("/api/transfer/confirm"))["risk"]["level"] == "BLOCK"
    assert _app(client)["balance"] == 48000
    assert _app(client)["sent"] == []

    _ok(client.post("/api/scenario/B"))
    assert _ok(client.post("/api/transfer/confirm"))["risk"]["level"] == "HIGH"
    _ok(client.post("/api/conversation/decision", json={"action": "延後24小時"}))
    assert client.get("/api/state").json()["screen"] == "delayed"
    assert _app(client)["balance"] == 158000
    assert _app(client)["sent"] == []
