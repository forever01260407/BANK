"""Bedrock 用戶端的單元測試（任務 9.5；需求 12.3、21.2、21.5、21.11）。

一律注入假的 converse_fn 與假時鐘；不建立真實的 AWS 用戶端（conftest 會讓那種嘗試直接失敗）。
"""

import json

import pytest
from botocore.exceptions import (
    ClientError,
    ConnectTimeoutError,
    EndpointConnectionError,
    NoCredentialsError,
    ReadTimeoutError,
)

from app.bedrock_client import (
    BEDROCK_REGION,
    MIN_INTERVAL_S,
    BedrockLLMClient,
    ResilientLLMClient,
    classify_exception,
    extract_tool_input,
)
from app.conversation import ConversationEngine
from app.llm_client import REPORT_ANALYSIS_TOOL, LLMRequest, LLMResult, MockBedrockClient
from app.main import build_llm_factory

FAKE_ENV = {
    "BEDROCK_MODEL_ID": "test-model-id",
    "AWS_ACCESS_KEY_ID": "test-access-id",
    "AWS_SECRET_ACCESS_KEY": "test-secret-value",
}


class FakeClock:
    def __init__(self, start=0.0):
        self.t = start
        self.slept = []

    def monotonic(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += max(0.0, seconds)


def _req(text="嗨"):
    return LLMRequest(system="指示", messages=[{"role": "user", "content": text}])


def _scripted(clock, outcomes, duration=0.0):
    calls = []

    def converse(request):
        calls.append(clock.monotonic())
        clock.t += duration
        return outcomes[min(len(calls) - 1, len(outcomes) - 1)]

    return converse, calls


# --- ResilientLLMClient ---------------------------------------------------------


def test_retry_twice_then_success_with_spacing():
    clock = FakeClock()
    converse, calls = _scripted(
        clock,
        [LLMResult.failure("timeout"), LLMResult.failure("timeout"), LLMResult.success("{}")],
    )
    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    result = client.analyze(_req())
    assert result.ok
    assert len(calls) == 3
    for a, b in zip(calls, calls[1:]):
        assert b - a >= MIN_INTERVAL_S
    # 指數退避：1 秒、2 秒
    assert 1.0 in clock.slept and 2.0 in clock.slept


def test_cache_hit_does_not_send_new_request():
    clock = FakeClock()
    converse, calls = _scripted(clock, [LLMResult.success('{"reply": "好"}')])
    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    first = client.analyze(_req("同一句"))
    second = client.analyze(_req("同一句"))
    assert first == second
    assert len(calls) == 1
    client.analyze(_req("另一句"))
    assert len(calls) == 2


def test_failures_are_not_cached():
    clock = FakeClock()
    converse, calls = _scripted(clock, [LLMResult.failure("credential"), LLMResult.success("{}")])
    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    assert client.analyze(_req()).error == "credential"
    assert client.analyze(_req()).ok
    assert len(calls) == 2


def test_total_budget_over_20s_stops_retrying():
    clock = FakeClock()
    converse, calls = _scripted(clock, [LLMResult.failure("timeout")], duration=9.0)
    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    result = client.analyze(_req())
    # 第 1 次 0–9 秒，退避 1 秒後第 2 次 10–19 秒，再退避 2 秒會超過 20 秒 → 停止
    assert result.error == "timeout"
    assert len(calls) == 2
    assert clock.t <= 20.0


def test_single_slow_attempt_over_budget_is_not_retried():
    clock = FakeClock()
    converse, calls = _scripted(clock, [LLMResult.failure("network")], duration=21.0)
    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    assert client.analyze(_req()).error == "network"
    assert len(calls) == 1


@pytest.mark.parametrize("kind", ["credential", "not_configured"])
def test_credential_and_not_configured_are_not_retried(kind):
    clock = FakeClock()
    converse, calls = _scripted(clock, [LLMResult.failure(kind)])
    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    assert client.analyze(_req()).error == kind
    assert len(calls) == 1
    assert clock.slept == []


def test_network_failures_give_at_most_three_requests():
    clock = FakeClock()
    converse, calls = _scripted(clock, [LLMResult.failure("network")])
    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    assert client.analyze(_req()).error == "network"
    assert len(calls) == 3


def test_converse_exception_is_treated_as_network():
    clock = FakeClock()

    def converse(request):
        raise RuntimeError("boom")

    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    assert client.analyze(_req()).error == "network"
    assert client.request_count == 3


def test_throttle_applies_across_messages():
    clock = FakeClock(50.0)
    converse, calls = _scripted(clock, [LLMResult.success("{}")])
    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    client.analyze(_req("一"))
    clock.t += 0.3
    client.analyze(_req("二"))
    assert calls[1] - calls[0] >= MIN_INTERVAL_S


# --- BedrockLLMClient -------------------------------------------------------------


def _tool_response(payload):
    return {
        "output": {
            "message": {
                "role": "assistant",
                "content": [{"toolUse": {"toolUseId": "t1", "name": "report_analysis", "input": payload}}],
            }
        },
        "stopReason": "tool_use",
    }


def test_bedrock_request_parameters_and_tool_output():
    sent = []
    payload = {
        "reply": "我懂。",
        "scam_type": "假投資",
        "stage": "要求保證金",
        "guessed_next_step": "會再要稅金",
        "red_flags": [],
        "confidence": 0.8,
    }

    def fake_converse(**kwargs):
        sent.append(kwargs)
        return _tool_response(payload)

    client = BedrockLLMClient(converse_fn=fake_converse, env=FAKE_ENV)
    assert client.region == BEDROCK_REGION == "us-west-2"
    req = LLMRequest(
        system="系統指示",
        messages=[
            {"role": "user", "content": "一"},
            {"role": "assistant", "content": "二"},
            {"role": "user", "content": "三"},
        ],
    )
    result = client.analyze(req)
    assert result.ok
    assert json.loads(result.raw_json) == payload

    kwargs = sent[0]
    assert kwargs["modelId"] == "test-model-id"
    assert kwargs["toolConfig"]["toolChoice"] == {"tool": {"name": "report_analysis"}}
    assert kwargs["toolConfig"]["tools"] == [REPORT_ANALYSIS_TOOL]
    assert kwargs["system"] == [{"text": "系統指示"}]
    assert kwargs["messages"][0] == {"role": "user", "content": [{"text": "一"}]}
    assert [m["role"] for m in kwargs["messages"]] == ["user", "assistant", "user"]
    # 金鑰不會出現在送出的參數裡
    assert "test-secret-value" not in json.dumps(kwargs, ensure_ascii=False)


def test_model_id_not_set_returns_not_configured_without_calling():
    sent = []
    env = dict(FAKE_ENV)
    del env["BEDROCK_MODEL_ID"]
    client = BedrockLLMClient(converse_fn=lambda **kw: sent.append(kw), env=env)
    result = client.analyze(_req())
    assert result.error == "not_configured"
    assert sent == []
    assert client.sent_requests == 0


def test_missing_keys_returns_credential_without_calling():
    sent = []
    env = {"BEDROCK_MODEL_ID": "test-model-id"}
    client = BedrockLLMClient(converse_fn=lambda **kw: sent.append(kw), env=env)
    assert client.analyze(_req()).error == "credential"
    assert sent == []


def test_aws_client_is_created_lazily():
    # 建構時不碰 AWS 套件；沒有模型 ID 時 analyze 也不會建立用戶端
    client = BedrockLLMClient(env={})
    assert client.analyze(_req()).error == "not_configured"


@pytest.mark.parametrize(
    "exc, kind",
    [
        (ReadTimeoutError(endpoint_url="https://example.invalid"), "timeout"),
        (ConnectTimeoutError(endpoint_url="https://example.invalid"), "timeout"),
        (EndpointConnectionError(endpoint_url="https://example.invalid"), "network"),
        (NoCredentialsError(), "credential"),
        (ClientError({"Error": {"Code": "ExpiredTokenException", "Message": "x"}}, "Converse"), "credential"),
        (ClientError({"Error": {"Code": "ThrottlingException", "Message": "x"}}, "Converse"), "network"),
        (ClientError({"Error": {"Code": "ValidationException", "Message": "x"}}, "Converse"), "not_configured"),
        (TimeoutError(), "timeout"),
        (RuntimeError("x"), "network"),
    ],
)
def test_exception_classification(exc, kind):
    assert classify_exception(exc) == kind

    def fake_converse(**kwargs):
        raise exc

    client = BedrockLLMClient(converse_fn=fake_converse, env=FAKE_ENV)
    assert client.analyze(_req()).error == kind


def test_extract_tool_input_falls_back_to_text_or_none():
    assert extract_tool_input({"output": {"message": {"content": [{"text": "純文字"}]}}}) == "純文字"
    assert extract_tool_input({}) is None
    assert extract_tool_input(None) is None


def test_resilient_bedrock_end_to_end_with_fake_converse():
    clock = FakeClock()
    attempts = []

    def fake_converse(**kwargs):
        attempts.append(clock.monotonic())
        if len(attempts) < 3:
            raise ReadTimeoutError(endpoint_url="https://example.invalid")
        return _tool_response({"reply": "好", "scam_type": "不確定", "stage": "", "guessed_next_step": "", "red_flags": [], "confidence": 0})

    bedrock = BedrockLLMClient(converse_fn=fake_converse, env=FAKE_ENV)
    client = ResilientLLMClient(bedrock.analyze, monotonic=clock.monotonic, sleep=clock.sleep)
    assert client.analyze(_req()).ok
    assert len(attempts) == 3
    for a, b in zip(attempts, attempts[1:]):
        assert b - a >= MIN_INTERVAL_S


# --- 用戶端工廠（任務 9.2） ---------------------------------------------------------


def test_factory_mock_by_default_and_for_other_values():
    for env in ({}, {"LLM_BACKEND": "mock"}, {"LLM_BACKEND": "something-else"}):
        factory, label = build_llm_factory(env)
        assert label == "LLM：Mock"
        a, b = factory(), factory()
        assert isinstance(a, MockBedrockClient)
        assert a is not b


def test_factory_bedrock_without_model_id_falls_back_in_conversation():
    factory, label = build_llm_factory({"LLM_BACKEND": "bedrock"})
    assert label == "LLM：Bedrock（us-west-2，模型 ID 未設定）"
    client = factory()
    assert isinstance(client, ResilientLLMClient)
    assert factory() is client  # 整個 app 共用一個實例

    # 只送一則（避免第二次呼叫觸發真實的 1.2 秒節流等待）；未設定模型 ID → 不送請求、走備援
    engine = ConversationEngine(client)
    engine.start()
    turn = engine.reply("是老師叫我先繳保證金")
    assert turn.is_fallback is True
    assert turn.error == "not_configured"
    assert client.request_count == 1  # 只算一次嘗試，沒有重試


def test_factory_bedrock_label_with_model_id_does_not_print_secrets():
    factory, label = build_llm_factory({"LLM_BACKEND": "Bedrock", **FAKE_ENV})
    assert label == "LLM：Bedrock（us-west-2，模型 ID 已設定）"
    assert "test-secret-value" not in label
    assert "test-model-id" not in label


def test_bedrock_api_key_alone_counts_as_credentials():
    # 主控台產生的「短期 API 金鑰」放在 AWS_BEARER_TOKEN_BEDROCK，不需要 Access Key
    sent = []
    env = {"BEDROCK_MODEL_ID": "test-model-id", "AWS_BEARER_TOKEN_BEDROCK": "fake-token-for-test"}

    def fake_converse(**kwargs):
        sent.append(kwargs)
        return _tool_response(
            {"reply": "好", "scam_type": "不確定", "stage": "", "guessed_next_step": "", "red_flags": [], "confidence": 0}
        )

    client = BedrockLLMClient(converse_fn=fake_converse, env=env)
    assert client.has_credentials()
    assert client.analyze(_req()).ok
    assert len(sent) == 1
    assert sent[0]["modelId"] == "test-model-id"
