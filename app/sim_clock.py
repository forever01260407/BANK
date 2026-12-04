"""模擬時鐘（需求 5）。

整個 app 只從這裡取得「目前時間」，不讀取電腦的真實時鐘，
以確保每次 Demo 的結果只依模擬時間、與電腦真實時鐘無關。
"""

from __future__ import annotations

from datetime import datetime, timedelta

# 尚未載入任何情境時的預設模擬時間（固定值，不讀真實時鐘）。
DEFAULT_SIM_TIME = datetime(2026, 1, 1, 0, 0, 0)


class SimClock:
    def __init__(self, start: datetime | None = None) -> None:
        self._now: datetime = start if start is not None else DEFAULT_SIM_TIME

    def now(self) -> datetime:
        return self._now

    def set(self, t: datetime) -> None:
        self._now = t

    def advance(self, delta: timedelta) -> None:
        self._now = self._now + delta
