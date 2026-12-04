"""A、C、D 的 API 流程測試（任務 5.3）。A、C、D 的驗收基準，不標為選做。"""

import os

from fastapi.testclient import TestClient

from app.audit import AuditLogger
from app.main import create_app

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _client(tmp_path):
    audit = str(tmp_path / "audit.jsonl")
    app = create_app(audit_path=audit, data_dir=DATA_DIR)
    return TestClient(app), audit


def _events(path):
    out = []
    if not os.path.exists(path):
        return out
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                out.append(AuditLogger.from_json_line(line))
    return out


def test_scenario_a_flow(tmp_path):
    client, audit = _client(tmp_path)
    client.post("/api/scenario/A")
    r = client.post("/api/transfer/confirm").json()
    assert r["risk"]["level"] == "LOW"
    assert r["screen"] == "success"
    assert r["transfer"]["status"] == "已送出"

    events = _events(audit)
    assert len(events) == 1
    e = events[0]
    assert e.level == "LOW"
    assert e.entered_conversation is False
    assert e.transfer["status"] == "已送出"


def test_scenario_c_flow(tmp_path):
    client, audit = _client(tmp_path)
    client.post("/api/scenario/C")
    r = client.post("/api/transfer/confirm").json()
    assert r["risk"]["level"] == "MEDIUM"
    assert len(r["risk"]["reasons"]) == 2
    assert r["screen"] == "medium_card"

    d = client.post("/api/conversation/decision", json={"action": "取消轉帳"}).json()
    assert d["transfer"]["status"] == "已取消"
    assert d["screen"] == "cancelled"

    # 重跑一次，改按「仍要轉帳」
    client.post("/api/scenario/C")
    client.post("/api/transfer/confirm")
    d2 = client.post("/api/conversation/decision", json={"action": "仍要轉帳"}).json()
    assert d2["transfer"]["status"] == "已送出"
    assert d2["screen"] == "success"

    events = _events(audit)
    choices = [e.user_choice for e in events if e.user_choice]
    assert "取消轉帳" in choices
    assert "仍要轉帳" in choices


def test_scenario_d_flow(tmp_path):
    client, audit = _client(tmp_path)
    client.post("/api/scenario/D")
    r = client.post("/api/transfer/confirm").json()
    assert r["risk"]["level"] == "BLOCK"
    assert r["screen"] == "blocked"
    assert r["transfer"]["status"] == "已擋下"

    d = client.post("/api/conversation/decision", json={"action": "撥打165"}).json()
    assert d["transfer"]["status"] == "已擋下"
    assert d["screen"] == "dialing"

    events = _events(audit)
    assert events[0].level == "BLOCK"
    assert any("收款帳號命中警示帳戶名單" in (r0 or "") for r0 in (events[0].reasons or []))
