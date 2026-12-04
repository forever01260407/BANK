# Feature: pre-transfer-fraud-gatekeeper, Property 16: 撥打 165 後狀態受限
# Validates: Requirements 15.10
"""以 TestClient 隨機挑情境（B、C、D）與進入點（一分鐘對話、中風險提示卡、擋下畫面、
延後中畫面、24 小時後確認畫面），按「撥打 165」後狀態只會是延後中或已擋下；
已是延後中時確認時間與自動取消時間不變。"""

import os
import tempfile

from fastapi.testclient import TestClient
from hypothesis import given
from hypothesis import strategies as st

from app.llm_client import MockBedrockClient
from app.main import create_app

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.path.join(ROOT, "data")
_TMP = tempfile.mkdtemp(prefix="p16_")
CLIENT = TestClient(
    create_app(
        audit_path=os.path.join(_TMP, "audit.jsonl"),
        data_dir=DATA_DIR,
        llm_factory=MockBedrockClient.demo_script_b,
    )
)

# (情境, 進入點)
ENTRIES = [
    ("B", "conversation"),
    ("B", "conversation_after_reply"),
    ("B", "delayed"),
    ("B", "check"),
    ("B", "answered_yes"),
    ("B", "answered_no"),
    ("C", "medium_card"),
    ("C", "check"),
    ("D", "blocked"),
]


def _post(path, body=None):
    r = CLIENT.post(path, json=body) if body is not None else CLIENT.post(path)
    assert r.status_code == 200, (path, body, r.text)
    return r.json()


def _call_165():
    return _post("/api/conversation/decision", {"action": "撥打165"})


def _go_to(scenario, entry):
    _post(f"/api/scenario/{scenario}")
    confirm = _post("/api/transfer/confirm")
    if entry == "conversation":
        assert confirm["screen"] == "conversation"
        return
    if entry == "conversation_after_reply":
        _post("/api/conversation/reply", {"text": "老師說要先繳保證金"})
        return
    if entry in ("medium_card", "blocked"):
        assert confirm["screen"] == ("medium_card" if entry == "medium_card" else "blocked")
        return
    # 以下進入點都先讓轉帳變成延後中
    if scenario == "B":
        _post("/api/conversation/decision", {"action": "延後24小時"})
    else:
        _call_165()
        _post("/api/conversation/decision", {"action": "結束通話"})
    if entry == "delayed":
        return
    ff = _post("/api/delay/fast-forward")
    assert ff["screen"] == "delay_check"
    if entry == "answered_yes":
        _post("/api/delay/answer", {"answer": "有"})
    elif entry == "answered_no":
        _post("/api/delay/answer", {"answer": "沒有"})


@given(st.sampled_from(ENTRIES), st.integers(min_value=1, max_value=3))
def test_call_165_leaves_only_delayed_or_blocked(entry, presses):
    scenario, point = entry
    _go_to(scenario, point)
    before = CLIENT.get("/api/state").json()["delay"]

    for _ in range(presses):
        d = _call_165()
        assert d["screen"] == "dialing"
        assert d["transfer"]["status"] in ("延後中", "已擋下")
        end = _post("/api/conversation/decision", {"action": "結束通話"})
        assert end["transfer"]["status"] in ("延後中", "已擋下")

    state = CLIENT.get("/api/state").json()
    assert state["transfer"]["status"] in ("延後中", "已擋下")
    if scenario == "D":
        assert state["transfer"]["status"] == "已擋下"
    if before is not None:  # 已是延後中：期限不變
        assert state["delay"]["confirm_time"] == before["confirm_time"]
        assert state["delay"]["auto_cancel_time"] == before["auto_cancel_time"]
