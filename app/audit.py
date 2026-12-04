"""稽核紀錄器（需求 20）。

把 AuditEvent 序列化為單行 JSON（ensure_ascii=False），以 append 模式寫入
logs/audit.jsonl；目錄不存在就先建立。事件時間取自 SimClock。
寫入失敗只印警告、不丟例外（Demo 不中斷）。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, fields
from typing import Optional

from app.models import AuditEvent
from app.sim_clock import SimClock

_AUDIT_FIELDS = {f.name for f in fields(AuditEvent)}


class AuditLogger:
    def __init__(self, path: str = "logs/audit.jsonl", clock: Optional[SimClock] = None) -> None:
        self.path = path
        self.clock = clock

    def write(self, event: AuditEvent) -> None:
        if event.sim_time is None and self.clock is not None:
            event.sim_time = self.clock.now().isoformat()
        try:
            directory = os.path.dirname(self.path)
            if directory:
                os.makedirs(directory, exist_ok=True)
            line = json.dumps(asdict(event), ensure_ascii=False)
            with open(self.path, "a", encoding="utf-8", newline="\n") as f:
                f.write(line + "\n")
        except OSError as exc:  # pragma: no cover - Demo 連續性優先
            print(f"[警告] 稽核寫入失敗：{exc}")

    @staticmethod
    def from_json_line(line: str) -> AuditEvent:
        data = json.loads(line)
        known = {k: v for k, v in data.items() if k in _AUDIT_FIELDS}
        return AuditEvent(**known)
