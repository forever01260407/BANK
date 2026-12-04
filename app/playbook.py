"""詐騙劇本庫載入器（任務 7.1；需求 11.4、22.7–22.11）。

讀取並驗證 data/scam_playbook.json（context.md 第 11 節格式）。
格式錯誤或缺少必要欄位時，丟出指出「欄位名稱」與「第幾筆劇本（含 scam_type）」的錯誤。
dump() 可把劇本資料結構輸出回相同格式的 JSON，load → dump → load 得到等價結構。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, field
from typing import Any

from app.models import SCAM_TYPES


class PlaybookError(ValueError):
    """劇本庫檔案缺失、無法解析或格式錯誤。"""


@dataclass
class PlaybookStage:
    order: int
    name: str
    what_happens: str
    typical_phrases: list[str] = field(default_factory=list)
    red_flags: list[str] = field(default_factory=list)
    evidence: str = ""


@dataclass
class NextStepPrediction:
    when: str
    predict: str
    evidence: str


@dataclass
class PlaybookEntry:
    scam_type: str
    source_url: str
    stages: list[PlaybookStage] = field(default_factory=list)
    next_step_predictions: list[NextStepPrediction] = field(default_factory=list)
    guard_questions: list[str] = field(default_factory=list)


# 欄位型別代碼
_INT = "int"
_STR = "str"
_STR_LIST = "list[str]"
_LIST = "list"

_KIND_LABEL = {
    _INT: "整數",
    _STR: "字串",
    _STR_LIST: "字串陣列",
    _LIST: "陣列",
}

_STAGE_FIELDS = (
    ("order", _INT),
    ("name", _STR),
    ("what_happens", _STR),
    ("typical_phrases", _STR_LIST),
    ("red_flags", _STR_LIST),
    ("evidence", _STR),
)

_PREDICTION_FIELDS = (
    ("when", _STR),
    ("predict", _STR),
    ("evidence", _STR),
)


def _kind_ok(value: Any, kind: str) -> bool:
    if kind == _INT:
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == _STR:
        return isinstance(value, str)
    if kind == _STR_LIST:
        return isinstance(value, list) and all(isinstance(x, str) for x in value)
    if kind == _LIST:
        return isinstance(value, list)
    return False  # pragma: no cover


def _where(index: int, scam_type: Any) -> str:
    label = scam_type if isinstance(scam_type, str) and scam_type else "未知"
    return f"第 {index + 1} 筆劇本（scam_type={label}）"


def _prefix(where: str, path: str) -> str:
    return f"{where}的 {path} " if path else where


def _get(obj: dict, name: str, kind: str, where: str, path: str = "") -> Any:
    if name not in obj:
        raise PlaybookError(f"{_prefix(where, path)}缺少必要欄位 {name}")
    value = obj[name]
    if not _kind_ok(value, kind):
        raise PlaybookError(
            f"{_prefix(where, path)}的欄位 {name} 型別錯誤，應為{_KIND_LABEL[kind]}"
        )
    return value


def _parse_entry(index: int, raw: Any) -> PlaybookEntry:
    if not isinstance(raw, dict):
        raise PlaybookError(f"第 {index + 1} 筆劇本格式錯誤，應為 JSON 物件")

    where = _where(index, raw.get("scam_type"))
    scam_type = _get(raw, "scam_type", _STR, where)
    if scam_type not in SCAM_TYPES:
        raise PlaybookError(
            f"{where}的欄位 scam_type 不在詐騙類型清單中：{scam_type}"
            f"（可用：{'、'.join(SCAM_TYPES)}）"
        )
    source_url = _get(raw, "source_url", _STR, where)

    stages: list[PlaybookStage] = []
    for i, st in enumerate(_get(raw, "stages", _LIST, where)):
        path = f"stages[{i}]"
        if not isinstance(st, dict):
            raise PlaybookError(f"{_prefix(where, path)}格式錯誤，應為 JSON 物件")
        values = {name: _get(st, name, kind, where, path) for name, kind in _STAGE_FIELDS}
        values["typical_phrases"] = list(values["typical_phrases"])
        values["red_flags"] = list(values["red_flags"])
        stages.append(PlaybookStage(**values))

    predictions: list[NextStepPrediction] = []
    for i, pr in enumerate(_get(raw, "next_step_predictions", _LIST, where)):
        path = f"next_step_predictions[{i}]"
        if not isinstance(pr, dict):
            raise PlaybookError(f"{_prefix(where, path)}格式錯誤，應為 JSON 物件")
        values = {name: _get(pr, name, kind, where, path) for name, kind in _PREDICTION_FIELDS}
        predictions.append(NextStepPrediction(**values))

    guard_questions = list(_get(raw, "guard_questions", _STR_LIST, where))

    return PlaybookEntry(
        scam_type=scam_type,
        source_url=source_url,
        stages=stages,
        next_step_predictions=predictions,
        guard_questions=guard_questions,
    )


class PlaybookLoader:
    def load(self, path: str) -> list[PlaybookEntry]:
        """讀取並驗證劇本庫檔案。"""
        if not os.path.exists(path):
            raise PlaybookError(f"找不到劇本庫檔案：{path}")
        try:
            with open(path, "r", encoding="utf-8") as f:
                text = f.read()
        except OSError as exc:
            raise PlaybookError(f"無法讀取劇本庫檔案：{path}（{exc}）") from exc
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise PlaybookError(f"劇本庫無法解析：{path}（{exc}）") from exc
        return self.parse(data)

    def loads(self, text: str) -> list[PlaybookEntry]:
        """從 JSON 字串讀取並驗證劇本庫。"""
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise PlaybookError(f"劇本庫無法解析（{exc}）") from exc
        return self.parse(data)

    def parse(self, data: Any) -> list[PlaybookEntry]:
        """驗證已解析的 JSON 資料，轉成劇本資料結構。"""
        if not isinstance(data, list):
            raise PlaybookError("劇本庫最外層必須是 JSON 陣列")
        return [_parse_entry(i, raw) for i, raw in enumerate(data)]

    def to_data(self, entries: list[PlaybookEntry]) -> list[dict[str, Any]]:
        return [asdict(e) for e in entries]

    def dump(self, entries: list[PlaybookEntry]) -> str:
        """輸出為 context.md 第 11 節格式的 JSON 字串。"""
        return json.dumps(self.to_data(entries), ensure_ascii=False, indent=2)


def guard_questions_for(entries: list[PlaybookEntry], scam_type: str) -> list[str]:
    """依劇本庫順序回傳某詐騙類型的所有 guard_questions。"""
    out: list[str] = []
    for e in entries:
        if e.scam_type == scam_type:
            out.extend(e.guard_questions)
    return out
