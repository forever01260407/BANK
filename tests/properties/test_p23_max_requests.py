# Feature: pre-transfer-fraud-gatekeeper, Property 23: 同一則訊息最多送出 3 次 Bedrock 請求
# Validates: Requirements 21.4, 21.11, 21.12
"""以 MockBedrockClient 當 converse_fn，任意失敗／成功序列與任意請求耗時，
每則訊息的請求次數不超過 3。"""

from hypothesis import given
from hypothesis import strategies as st

from app.bedrock_client import ResilientLLMClient
from app.llm_client import LLMRequest, MockBedrockClient

SCRIPT_ITEMS = st.sampled_from(
    [
        '{"reply": "好"}',
        "壞掉的 JSON",
        MockBedrockClient.error("timeout"),
        MockBedrockClient.error("network"),
        MockBedrockClient.error("credential"),
        MockBedrockClient.error("not_configured"),
    ]
)


@given(
    st.lists(SCRIPT_ITEMS, min_size=1, max_size=20),
    st.lists(st.floats(min_value=0.0, max_value=25.0, allow_nan=False), min_size=1, max_size=20),
    st.integers(min_value=1, max_value=6),
)
def test_at_most_three_requests_per_message(script, durations, n_messages):
    clock = {"t": 100.0}
    mock = MockBedrockClient(script)
    durations_iter = {"i": 0}

    def converse(request):
        d = durations[durations_iter["i"] % len(durations)]
        durations_iter["i"] += 1
        clock["t"] += d
        return mock.analyze(request)

    def sleep(seconds):
        clock["t"] += max(0.0, seconds)

    client = ResilientLLMClient(converse, monotonic=lambda: clock["t"], sleep=sleep)

    for i in range(n_messages):
        before = mock.calls
        req = LLMRequest(system="s", messages=[{"role": "user", "content": f"訊息 {i}"}])
        result = client.analyze(req)
        sent = mock.calls - before
        assert 1 <= sent <= 3
        assert client.last_attempts == sent
        if not result.ok:
            assert result.error in ("timeout", "network", "credential", "not_configured")
