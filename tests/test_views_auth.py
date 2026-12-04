"""三個網址與分享密碼的測試（任務 21.3、21.5）。

- GET /phone、/backoffice 回傳同一份 index.html（200、HTML）。
- DEMO_PASSWORD 未設定：不需要密碼。
- DEMO_PASSWORD 已設定：沒帶或帶錯密碼 → 401；帶對密碼（使用者名稱不限）→ 200。
"""

import base64
import os

from fastapi.testclient import TestClient

from app.llm_client import MockBedrockClient
from app.main import basic_auth_ok, create_app

DATA_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")
TEST_PASSWORD = "only-for-tests-7391"


def _client(tmp_path):
    app = create_app(
        audit_path=str(tmp_path / "audit.jsonl"),
        data_dir=DATA_DIR,
        llm_client=MockBedrockClient.demo_script_b(),
    )
    return TestClient(app)


def _basic(user, password):
    token = base64.b64encode(f"{user}:{password}".encode("utf-8")).decode("ascii")
    return {"Authorization": "Basic " + token}


def test_phone_and_backoffice_views_return_html(tmp_path):
    client = _client(tmp_path)
    for path in ("/", "/phone", "/backoffice"):
        r = client.get(path)
        assert r.status_code == 200, path
        assert "text/html" in r.headers["content-type"], path
        assert "示範銀行" in r.text
        assert 'id="phone-screen"' in r.text
        assert 'id="back-office"' in r.text


def test_views_share_the_same_session(tmp_path):
    client = _client(tmp_path)
    client.post("/api/scenario/B")
    client.post("/api/transfer/confirm")
    # 每個版面都輪詢同一個 /api/state，看到同一個畫面
    assert client.get("/api/state").json()["screen"] == "conversation"


def test_no_password_when_unset(tmp_path, monkeypatch):
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    client = _client(tmp_path)
    assert client.get("/api/state").status_code == 200
    assert client.get("/phone").status_code == 200


def test_empty_password_means_no_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", "")
    client = _client(tmp_path)
    assert client.get("/api/state").status_code == 200


def test_password_required_when_set(tmp_path, monkeypatch):
    monkeypatch.setenv("DEMO_PASSWORD", TEST_PASSWORD)
    client = _client(tmp_path)

    for path in ("/", "/phone", "/backoffice", "/api/state", "/app.js"):
        r = client.get(path)
        assert r.status_code == 401, path
        assert r.headers["www-authenticate"].startswith("Basic")
        assert TEST_PASSWORD not in r.text
    assert client.post("/api/scenario/A").status_code == 401

    ok = _basic("任何人", TEST_PASSWORD)  # 使用者名稱不限
    assert client.get("/api/state", headers=ok).status_code == 200
    assert client.get("/phone", headers=_basic("teammate", TEST_PASSWORD)).status_code == 200
    assert client.post("/api/scenario/A", headers=ok).status_code == 200

    assert client.get("/api/state", headers=_basic("teammate", "wrong")).status_code == 401
    assert client.get("/api/state", headers=_basic("teammate", TEST_PASSWORD + "x")).status_code == 401
    assert client.get("/api/state", headers={"Authorization": "Basic not-base64!!"}).status_code == 401
    assert client.get("/api/state", headers={"Authorization": "Bearer " + TEST_PASSWORD}).status_code == 401


def test_basic_auth_helper():
    expected = TEST_PASSWORD.encode("utf-8")
    good = _basic("x", TEST_PASSWORD)["Authorization"]
    assert basic_auth_ok(good, expected) is True
    assert basic_auth_ok(None, expected) is False
    assert basic_auth_ok("", expected) is False
    assert basic_auth_ok("Basic " + base64.b64encode(b"no-colon").decode(), expected) is False
    # 密碼本身含冒號：只用第一個冒號切開使用者名稱
    with_colon = base64.b64encode(b"user:pa:ss").decode()
    assert basic_auth_ok("Basic " + with_colon, b"pa:ss") is True
