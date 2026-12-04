"""Lambda 進入點（app/lambda_handler.py）。

在子行程模擬 Lambda 環境：擋掉 lightgbm、numpy、pandas、uvicorn 與 boto3 的 import，
沒有模型檔，稽核寫到 AUDIT_PATH 指定的路徑（Lambda 上是 /tmp/audit.jsonl）。
用 Lambda 函式網址（API Gateway v2）格式的事件呼叫 handler，不連線任何 AWS 服務。
"""

import json
import os
import subprocess
import sys

import pytest

pytest.importorskip("mangum")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

_SCRIPT = r"""
import json, sys

# 模擬 Lambda：這些套件不在 requirements-lambda.txt 裡（boto3 在 Lambda 內建，這裡擋掉確認 Mock 路徑用不到）
for name in ("lightgbm", "numpy", "pandas", "uvicorn", "boto3", "botocore"):
    sys.modules[name] = None

from app.lambda_handler import handler


def event(method, path, body=None):
    return {
        "version": "2.0",
        "routeKey": "$default",
        "rawPath": path,
        "rawQueryString": "",
        "headers": {"content-type": "application/json", "host": "example.lambda-url.us-west-2.on.aws"},
        "requestContext": {
            "http": {"method": method, "path": path, "protocol": "HTTP/1.1", "sourceIp": "127.0.0.1", "userAgent": "pytest"},
            "stage": "$default",
        },
        "body": json.dumps(body) if body is not None else None,
        "isBase64Encoded": False,
    }


out = {}
for key, method, path, body in (
    ("scenario", "POST", "/api/scenario/A", None),
    ("confirm", "POST", "/api/transfer/confirm", {}),
    ("state", "GET", "/api/state", None),
):
    resp = handler(event(method, path, body), None)
    out[key] = {"status": resp["statusCode"], "body": json.loads(resp["body"])}
print("RESULT=" + json.dumps(out, ensure_ascii=False))
"""


def test_lambda_handler_runs_without_model_and_writes_audit_to_audit_path(tmp_path):
    audit = tmp_path / "tmp" / "audit.jsonl"
    env = dict(os.environ)
    env.update(
        {
            "AUDIT_PATH": str(audit),
            "SECOND_OPINION_MODEL_PATH": str(tmp_path / "no_model.txt"),
            "LLM_BACKEND": "mock",
            "PYTHONIOENCODING": "utf-8",
        }
    )
    env.pop("DEMO_PASSWORD", None)

    proc = subprocess.run(
        [sys.executable, "-c", _SCRIPT],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )
    assert proc.returncode == 0, proc.stderr
    line = next(l for l in proc.stdout.splitlines() if l.startswith("RESULT="))
    out = json.loads(line[len("RESULT="):])

    assert out["scenario"]["status"] == 200
    assert out["confirm"]["status"] == 200
    assert out["confirm"]["body"]["risk"]["level"] == "LOW"

    state = out["state"]
    assert state["status"] == 200
    so = state["body"]["second_opinion"]
    assert so["available"] is False
    assert so["status"] == "模型未載入"

    assert audit.exists()
    lines = audit.read_text(encoding="utf-8").splitlines()
    assert lines and json.loads(lines[0])["event_type"] == "score"


def test_second_opinion_degrades_when_lightgbm_missing(tmp_path, monkeypatch):
    """Lambda 上沒有 LightGBM：就算有模型檔也只回「模型未載入」，不丟例外。"""
    from app.second_opinion import STATUS_NOT_LOADED, SecondOpinionModel

    model_file = tmp_path / "second_opinion.txt"
    model_file.write_text("not a real model", encoding="utf-8")
    monkeypatch.setitem(sys.modules, "lightgbm", None)

    model = SecondOpinionModel(model_path=str(model_file))
    assert model.available() is False
    assert model.status == STATUS_NOT_LOADED
    assert model.predict(None, 1000, None) is None
