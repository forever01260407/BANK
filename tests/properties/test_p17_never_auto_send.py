# Feature: pre-transfer-fraud-gatekeeper, Property 17: 未經明確確認不會送出
# Validates: Requirements 17.6, 17.9
"""任意長度的「快轉、tick_auto_cancel、撥打 165、答有／沒有、仍要轉帳、返回、專員關懷電話」
操作序列（不含明確確認送出），延後中轉帳的狀態只會是延後中或已取消；
模擬時間到達（含剛好）48 小時並執行 tick_auto_cancel 後一定是已取消。"""

from datetime import datetime, timedelta

from hypothesis import given
from hypothesis import strategies as st

from app.delay import CARE_CALL_RESULTS, DelayError, DelayManager
from app.models import STATUS_CANCELLED, STATUS_DELAYED, Transfer
from app.sim_clock import SimClock

START = datetime(2026, 3, 15, 23, 0, 0)

# 快轉的小時數刻意包含 24、48 邊界附近的值
HOURS = st.sampled_from([0, 1, 12, 23, 24, 25, 47, 48])

OPS = st.one_of(
    st.tuples(st.just("advance"), HOURS),
    st.tuples(st.just("fast_forward"), HOURS),  # 與 API 相同：前進 → tick_auto_cancel → check_due
    st.tuples(st.just("tick"), st.just(0)),
    st.tuples(st.just("check_due"), st.just(0)),
    st.tuples(st.just("call_165"), st.just(0)),
    st.tuples(st.just("answer"), st.sampled_from(["有", "沒有", "仍要轉帳", "返回", "隨便"])),
    st.tuples(st.just("care_call"), st.sampled_from(list(CARE_CALL_RESULTS))),
)


@given(st.lists(OPS, max_size=25), st.booleans())
def test_no_send_without_explicit_confirmation(ops, with_guess):
    clock = SimClock(START)
    dm = DelayManager(clock)
    t = Transfer("T0001", "user_wang", "mentor_acc", 150000, "投資", "")
    dm.delay(t, ["理由"], "假投資", "會再要稅金" if with_guess else None)
    auto_cancel_time = START + timedelta(hours=48)

    for op, arg in ops:
        try:
            if op == "advance":
                clock.advance(timedelta(hours=arg))
            elif op == "fast_forward":
                clock.advance(timedelta(hours=arg))
                dm.tick_auto_cancel()
                dm.check_due(t)
            elif op == "tick":
                dm.tick_auto_cancel()
            elif op == "check_due":
                dm.check_due(t)
            elif op == "call_165":
                dm.call_165(t)
            elif op == "answer":
                dm.answer(t, arg)
            elif op == "care_call":
                dm.start_care_call(t)
                dm.record_care_call(t, arg)
        except DelayError:
            pass  # 被拒絕的操作維持原狀態
        assert t.status in (STATUS_DELAYED, STATUS_CANCELLED)
        if op in ("fast_forward", "tick") and clock.now() >= auto_cancel_time:
            assert t.status == STATUS_CANCELLED

    # 一直沒有回應：到達 48 小時（剛好）就自動取消，絕不自動送出
    if clock.now() < auto_cancel_time:
        clock.set(auto_cancel_time)
    dm.tick_auto_cancel()
    assert t.status == STATUS_CANCELLED
