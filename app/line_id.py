"""165 LINE ID 比對器（任務 12.2；需求 13.1–13.3、13.9、22.5、22.12）。

- extract_line_ids(text)：抽出訊息中的 LINE ID（design.md「LineIdMatcher」的格式定義）。
- match_165(ids)：在筆電本機與 165 名單比對（去掉前綴 @／＠、不分大小寫）。
  名單 CSV 讀取失敗時視為無命中並印出警告，不中斷對話。
- strip_sensitive(text)：把 LINE ID、電話、網址、銀行帳號都換成「[已移除]」，
  移除後的文字才可以送給 LLM。

LINE ID 與名單內容只在本機處理，這個模組不做任何網路連線。
"""

from __future__ import annotations

import csv
import io
import os
import re
from typing import Callable, Iterable, Optional, Sequence

REMOVED = "[已移除]"

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FAKE_LIST_NAME = "165_line_ids.csv"  # repo 內的 Demo 假名單
REAL_LIST_NAME = "165_line_ids_real.csv"  # data/raw/ 下的真實名單（.gitignore 排除，不進 git）
DEFAULT_FAKE_PATH = os.path.join(ROOT, "data", FAKE_LIST_NAME)

# 候選 token：@?[A-Za-z0-9][A-Za-z0-9._-]{3,19}（design.md）
_TOKEN = r"[A-Za-z0-9][A-Za-z0-9._-]{3,19}"
_NOT_TOKEN_BEFORE = r"(?<![A-Za-z0-9._@＠-])"
_NOT_TOKEN_AFTER = r"(?![A-Za-z0-9._-])"

# @handle（半形或全形 @）；前面不能接英數字，避免把 email 當成 LINE ID
_AT_RE = re.compile(_NOT_TOKEN_BEFORE + r"[@＠](" + _TOKEN + r")" + _NOT_TOKEN_AFTER)
# LINE 語境：「LINE：xxx」「LINE ID: xxx」「line id：@xxx」「加賴 xxx」
_CTX_RE = re.compile(
    _NOT_TOKEN_BEFORE
    + r"(?:line\s*id|line|賴)\s*[:：=＝]?\s*[@＠]?("
    + _TOKEN
    + r")"
    + _NOT_TOKEN_AFTER,
    re.IGNORECASE,
)

# 網址（只吃 ASCII 網址字元，遇到中文或全形標點就停）
_URL_CHARS = r"[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+"
_URL_RE = re.compile(r"(?:https?://|www\.)" + _URL_CHARS, re.IGNORECASE)
# 看起來像帳號代碼的英數字 token（同時含英文字母與數字或底線、長度 ≥ 4）：沒有 LINE 語境也一併移除
_IDLIKE_RE = re.compile(
    r"(?<![A-Za-z0-9._-])"
    r"(?=[A-Za-z0-9._-]*[A-Za-z])(?=[A-Za-z0-9._-]*[0-9_])"
    r"[A-Za-z0-9][A-Za-z0-9._-]{3,}"
    r"(?![A-Za-z0-9._-])"
)
# 以連字號分段的數字（市話、分段寫的帳號）：數字合計 ≥ 8 位才移除
_DIGIT_GROUP_RE = re.compile(r"(?<!\d)\d{2,6}(?:-\d{2,8}){1,4}(?!\d)")
# 電話（design.md）
_PHONE_RES = (
    re.compile(r"\+886[-\s]?9\d{2}[-\s]?\d{3}[-\s]?\d{3}(?!\d)"),
    re.compile(r"(?<!\d)09\d{2}[-\s]?\d{3}[-\s]?\d{3}(?!\d)"),
    re.compile(r"(?<!\d)0\d{1,2}[-\s]?\d{6,8}(?!\d)"),
)
# 銀行帳號：連續 10 位以上數字（design.md 為 10–16 位；更長的也一併移除）
_ACCOUNT_RE = re.compile(r"(?<!\d)\d{10,}(?!\d)")


def normalize_line_id(raw: str) -> str:
    """比對用：去掉空白與前綴 @／＠，轉小寫。"""
    return str(raw or "").strip().lstrip("@＠").strip().lower()


def _clean_id(raw: str) -> str:
    return str(raw).lstrip("@＠").rstrip(".")


def _pick_column(header: Sequence[str]) -> int:
    """依名單的 CSV 欄位名稱找出 LINE ID 欄位（需求 22.12）。

    優先順序：line_id → 名稱含 line → 名稱含「帳號」→ 名稱含 id → 第一欄。
    """
    names = [h.strip().lstrip("\ufeff").lower() for h in header]
    for i, n in enumerate(names):
        if n == "line_id":
            return i
    for key in ("line", "帳號", "id"):
        for i, n in enumerate(names):
            if key in n:
                return i
    return 0


def _decode(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        # 政府開放資料偶爾是 Big5；仍無法解碼就讓呼叫端視為讀取失敗
        return data.decode("cp950")


def load_line_id_csv(path: str) -> set[str]:
    """讀取 165 名單 CSV，回傳正規化後的 LINE ID 集合。第一行是欄位名稱。"""
    with open(path, "rb") as f:
        text = _decode(f.read())
    rows = list(csv.reader(io.StringIO(text)))
    if not rows:
        return set()
    col = _pick_column(rows[0])
    ids: set[str] = set()
    for row in rows[1:]:
        if len(row) > col:
            ident = normalize_line_id(row[col])
            if ident:
                ids.add(ident)
    return ids


def _safe_print(text: str) -> None:
    try:
        print(text)
    except UnicodeEncodeError:  # 終端機編碼不支援中文時改印 ASCII
        print(text.encode("ascii", "replace").decode("ascii"))


class LineIdMatcher:
    """抽出 LINE ID、在本機比對 165 名單、移除敏感片段。

    paths：要讀取的名單 CSV（依序合併）；ids：直接給名單內容（測試用，優先於 paths）。
    名單在第一次比對時才讀取。
    """

    def __init__(
        self,
        paths: Optional[Sequence[str]] = None,
        ids: Optional[Iterable[str]] = None,
        warn: Callable[[str], None] = _safe_print,
    ) -> None:
        self.paths: list[str] = list(paths) if paths is not None else [DEFAULT_FAKE_PATH]
        self._warn = warn
        self.loaded_counts: dict[str, int] = {}
        self._ids: Optional[set[str]] = None
        if ids is not None:
            self._ids = {normalize_line_id(i) for i in ids if normalize_line_id(i)}

    # -- 名單 ---------------------------------------------------------------

    def load(self) -> set[str]:
        if self._ids is None:
            merged: set[str] = set()
            for path in self.paths:
                try:
                    got = load_line_id_csv(path)
                except (OSError, UnicodeDecodeError, csv.Error, ValueError) as exc:
                    self._warn(f"[警告] 無法讀取 165 名單 {path}：{exc}；這份名單視為無命中")
                    continue
                self.loaded_counts[path] = len(got)
                merged |= got
            self._ids = merged
        return self._ids

    @property
    def size(self) -> int:
        return len(self.load())

    # -- 抽出與比對 ---------------------------------------------------------

    def extract_line_ids(self, text: str) -> list[str]:
        """抽出所有 LINE ID（去掉前綴 @／＠），依出現順序、不重複。"""
        text = text or ""
        hits: list[tuple[int, str]] = []
        for rx in (_CTX_RE, _AT_RE):
            for m in rx.finditer(text):
                hits.append((m.start(1), m.group(1)))
        hits.sort(key=lambda x: x[0])
        out: list[str] = []
        seen: set[str] = set()
        for _, raw in hits:
            ident = _clean_id(raw)
            key = ident.lower()
            if ident and key not in seen:
                seen.add(key)
                out.append(ident)
        return out

    def match_165(self, ids: Iterable[str]) -> list[str]:
        """回傳命中 165 名單的 ID（保留抽出時的寫法，去掉 @ 前綴）。"""
        table = self.load()
        out: list[str] = []
        for i in ids:
            if normalize_line_id(i) in table:
                ident = _clean_id(str(i).strip())
                if ident not in out:
                    out.append(ident)
        return out

    # -- 移除敏感片段 -------------------------------------------------------

    def strip_sensitive(self, text: str) -> str:
        """把 LINE ID、電話、網址、銀行帳號換成「[已移除]」（需求 13.3、13.10）。"""
        out = text or ""
        ids = self.extract_line_ids(out)

        out = _URL_RE.sub(REMOVED, out)

        def _keep_prefix(m: "re.Match[str]") -> str:
            return m.group(0)[: m.start(1) - m.start(0)] + REMOVED

        out = _CTX_RE.sub(_keep_prefix, out)
        out = _AT_RE.sub(_keep_prefix, out)
        # 同一個 ID 在訊息別處又出現（沒有 LINE 語境）時也移除
        for ident in ids:
            out = re.sub(
                r"(?<![A-Za-z0-9._-])" + re.escape(ident) + r"(?![A-Za-z0-9._-])",
                REMOVED,
                out,
                flags=re.IGNORECASE,
            )
        out = _IDLIKE_RE.sub(REMOVED, out)

        def _digit_group(m: "re.Match[str]") -> str:
            digits = sum(ch.isdigit() for ch in m.group(0))
            return REMOVED if digits >= 8 else m.group(0)

        out = _DIGIT_GROUP_RE.sub(_digit_group, out)
        for rx in _PHONE_RES:
            out = rx.sub(REMOVED, out)
        out = _ACCOUNT_RE.sub(REMOVED, out)
        return out


def build_line_matcher(data_dir: str = "data") -> tuple[LineIdMatcher, str]:
    """建立 app 用的比對器，回傳（比對器, 啟動時要印出的說明）。

    一律載入 repo 內的 Demo 假名單（情境 B 的 fake_mentor_888 在這裡）；
    data/raw/165_line_ids_real.csv 存在時再合併真實名單。
    """
    fake = os.path.join(data_dir, FAKE_LIST_NAME)
    real = os.path.join(data_dir, "raw", REAL_LIST_NAME)
    if os.path.exists(real):
        matcher = LineIdMatcher([real, fake])
        matcher.load()
        label = (
            f"165 名單：真實名單 {real}（{matcher.loaded_counts.get(real, 0)} 筆）"
            f"＋ Demo 假名單 {fake}（{matcher.loaded_counts.get(fake, 0)} 筆）"
        )
    else:
        matcher = LineIdMatcher([fake])
        matcher.load()
        label = (
            f"165 名單：Demo 假名單 {fake}（{matcher.loaded_counts.get(fake, 0)} 筆）；"
            f"找不到真實名單 {real}"
        )
    return matcher, label
