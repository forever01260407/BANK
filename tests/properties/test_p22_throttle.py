# Feature: pre-transfer-fraud-gatekeeper, Property 22: 相鄰 Bedrock 請求間隔不小於 1.2 秒
# Validates: Requirements 5.6, 21.3, 21.9
"""注入假 monotonic 與假 sleep，任意呼叫間隔與成功／失敗序列，
記錄的請求開始時間相鄰差都不小於 1.2 秒（不真的 sleep）。"""

from hypothesis import given
from hypothesis import strategies as st

from app.bedrock_client import MIN_INTERVAL_S, ResilientLLMClient
from app.llm_client import LLMRequest, LLMResult


class FakeClock:
    def __init__(self, start: float) -> None:
        self.t = start
        self.slept = []

    def monotonic(self) -> float:
        return self.t

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.t += max(0.0, seconds)

    def advance(self, seconds: float) -> None:
        self.t += seconds


OUTCOMES = st.sampled_from(
    [
        LLMResult.success('{"reply": "好"}'),
        LLMResult.failure("timeout"),
        LLMResult.failure("network"),
        LLMResult.failure("credential"),
        LLMResult.failure("not_configured"),
    ]
)

# 每一步：呼叫前等待的時間、這則訊息的內容代號（可能重複以觸發快取）
STEPS = st.lists(
    st.tuples(
        st.floats(min_value=0.0, max_value=5.0, allow_nan=False),
        st.integers(min_value=0, max_value=5),
    ),
    min_size=1,
    max_size=8,
)


@given(
    st.floats(min_value=0.0, max_value=1e6, allow_nan=False),
    STEPS,
    st.lists(OUTCOMES, min_size=1, max_size=30),
    st.lists(st.floats(min_value=0.0, max_value=12.0, allow_nan=False), min_size=1, max_size=30),
)
def test_adjacent_request_starts_are_at_least_1_2s_apart(start, steps, outcomes, durations):
    clock = FakeClock(start)
    starts = []
    counter = {"n": 0}

    def converse(request):
        i = counter["n"]
        counter["n"] += 1
        starts.append(clock.monotonic())
        clock.advance(durations[i % len(durations)])
        return outcomes[i % len(outcomes)]

    client = ResilientLLMClient(converse, monotonic=clock.monotonic, sleep=clock.sleep)
    for gap, msg_id in steps:
        clock.advance(gap)
        req = LLMRequest(system="s", messages=[{"role": "user", "content": f"m{msg_id}"}])
        client.analyze(req)

    assert starts == client.request_starts
    for a, b in zip(starts, starts[1:]):
        assert b - a >= MIN_INTERVAL_S
