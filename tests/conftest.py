"""全測試共用設定。

- 強制 LLM_BACKEND=mock，測試一律使用 MockBedrockClient（需求 23.4）。
- 清掉 DEMO_PASSWORD，測試預設不需要 HTTP Basic 密碼。
- 把 boto3.client / boto3.resource / boto3.Session 換成丟出例外的假函式，
  任何測試嘗試建立真實 AWS 連線都會直接失敗，不會消耗 Bedrock 額度。
- 註冊 Hypothesis profile：每個 property 至少跑 100 次。
"""

import boto3
import pytest
from hypothesis import settings

settings.register_profile("gatekeeper", max_examples=100, deadline=None)
settings.load_profile("gatekeeper")


class RealAWSCallError(RuntimeError):
    """測試中嘗試建立真實 boto3 連線時丟出。"""


def _forbid_real_aws(*args, **kwargs):
    raise RealAWSCallError(
        "測試不准連線真實 AWS／Bedrock，請改用 MockBedrockClient 或假的 converse_fn"
    )


@pytest.fixture(autouse=True)
def _mock_only_llm(monkeypatch):
    monkeypatch.setenv("LLM_BACKEND", "mock")
    # 開發機若設了 DEMO_PASSWORD，測試仍以「未設定密碼」為準；需要密碼的測試自己設定
    monkeypatch.delenv("DEMO_PASSWORD", raising=False)
    monkeypatch.setattr(boto3, "client", _forbid_real_aws)
    monkeypatch.setattr(boto3, "resource", _forbid_real_aws)
    monkeypatch.setattr(boto3, "Session", _forbid_real_aws)
    yield
