"""一分鐘對話引擎（任務 7.5、7.9；需求 10、11、12）。

第一部分：開場訊息（固定模板、不呼叫 LLM）、分析結果解析、正規化與回覆截斷。
第二部分：ConversationEngine.reply() 與備援回覆。
第三部分：ConversationEngine.paste()，貼上對方訊息與 165 LINE ID 比對（任務 12.4；需求 13）。

只在使用者送出回覆或貼上訊息時呼叫 LLM 用戶端一次；沒有任何迴圈或背景排程（需求 21.6、21.7）。
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from typing import Any, Optional, Sequence, Union

from app.line_id import LineIdMatcher
from app.llm_client import (
    ANALYSIS_FIELDS,
    ERROR_NETWORK,
    PASTE_HIT_FACT,
    LLMClient,
    LLMRequest,
    LLMResult,
)
from app.models import SCAM_TYPES, LLMAnalysis, RiskResult
from app.playbook import PlaybookEntry, PlaybookLoader, guard_questions_for

UNCERTAIN = "不確定"
MAX_ROUNDS = 4
MAX_REPLY_SENTENCES = 3

# ---------------------------------------------------------------------------
# 第一部分：開場、解析、正規化與截斷
# ---------------------------------------------------------------------------

OPENING_LEAD = "這是你的錢，決定權在你。"
ANTI_COACHING_QUESTION = "現在有人在電話或 LINE 上指導你操作嗎？"
DEFAULT_OPENING_REASON = "這筆轉帳和你平常的習慣不太一樣"
OPENING_INTRO = "我是示範銀行的轉帳守門員。"

# 開場問題的快速回覆（點一下就送出，不用打字）
OPENING_QUICK_REPLIES = ["有，對方正在教我", "沒有，是我自己決定的", "不方便說"]
# 之後每則以問句結尾的回覆都附上的通用快速回覆
GENERIC_QUICK_REPLIES = ["是", "不是", "不太確定"]

_SENTENCE_PUNCT = "。！？!?"
# 一句 = 任意非句末標點文字 + 一串連續句末標點；結尾沒有標點的剩餘文字也算一句。
_SENTENCE_RE = re.compile(r"[^。！？!?]*[。！？!?]+|[^。！？!?]+")


def opening_parts(risk: Optional[RiskResult], amount: Optional[int] = None) -> list[str]:
    """固定模板開場，分三則訊息（需求 10.2、10.3，重新設計）：

    1. 自我介紹，先讓使用者知道錢還在、沒有轉出；
    2. 排序第一的理由，以及「這是你的錢，決定權在你」；
    3. 反教戰提問。
    """
    reason = ""
    if risk is not None and risk.reasons:
        reason = str(risk.reasons[0]).strip().rstrip(_SENTENCE_PUNCT)
    if not reason:
        reason = DEFAULT_OPENING_REASON
    what = f"這筆 {amount:,} 元" if amount else "這筆轉帳"
    return [
        f"{OPENING_INTRO}{what}我先幫你保留著，還沒有轉出。",
        f"因為{reason}，想花一分鐘跟你確認一下。{OPENING_LEAD}",
        ANTI_COACHING_QUESTION,
    ]


def opening_message(risk: Optional[RiskResult], amount: Optional[int] = None) -> str:
    """開場三則訊息串成一段（送給 LLM 的「已顯示的開場」與稽核用）。"""
    return "".join(opening_parts(risk, amount))


def parse_analysis(raw_json: Any) -> Optional[LLMAnalysis]:
    """把 LLM 回傳的 JSON 字串解析為 LLMAnalysis。

    無法解析、不是 JSON 物件、缺少六欄位任一個、或 reply 不是字串時回傳 None（「無效」）。
    其餘欄位型別寬鬆處理（例如 null 視為空字串），越界值交給 normalize()。
    """
    if not isinstance(raw_json, (str, bytes, bytearray)):
        return None
    try:
        data = json.loads(raw_json)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict):
        return None
    if any(name not in data for name in ANALYSIS_FIELDS):
        return None

    reply = data["reply"]
    if not isinstance(reply, str):
        return None

    def _as_text(v: Any) -> str:
        if v is None:
            return ""
        return v if isinstance(v, str) else str(v)

    scam_type = data["scam_type"] if isinstance(data["scam_type"], str) else ""

    flags_raw = data["red_flags"]
    if isinstance(flags_raw, list):
        red_flags = [_as_text(x) for x in flags_raw]
    elif isinstance(flags_raw, str) and flags_raw:
        red_flags = [flags_raw]
    else:
        red_flags = []

    conf_raw = data["confidence"]
    if isinstance(conf_raw, bool):
        confidence = 0.0
    else:
        try:
            confidence = float(conf_raw)
        except (TypeError, ValueError, OverflowError):
            confidence = 0.0

    return LLMAnalysis(
        reply=reply,
        scam_type=scam_type,
        stage=_as_text(data["stage"]),
        guessed_next_step=_as_text(data["guessed_next_step"]),
        red_flags=red_flags,
        confidence=confidence,
    )


def normalize(analysis: LLMAnalysis) -> LLMAnalysis:
    """scam_type 不在清單 →「不確定」；confidence 夾在 0.0–1.0（NaN 視為 0.0）。冪等。"""
    scam_type = analysis.scam_type if analysis.scam_type in SCAM_TYPES else UNCERTAIN
    try:
        conf = float(analysis.confidence)
    except (TypeError, ValueError, OverflowError):
        conf = 0.0
    if math.isnan(conf):
        conf = 0.0
    conf = min(1.0, max(0.0, conf))
    return LLMAnalysis(
        reply=analysis.reply,
        scam_type=scam_type,
        stage=analysis.stage,
        guessed_next_step=analysis.guessed_next_step,
        red_flags=list(analysis.red_flags),
        confidence=conf,
    )


def analysis_to_json(analysis: LLMAnalysis) -> str:
    return json.dumps(asdict(analysis), ensure_ascii=False)


def split_sentences(text: str) -> list[str]:
    """以「。」「！」「？」「!」「?」為句界；連續標點視為同一邊界。

    回傳的各段依序串接後等於原文。
    """
    if not text:
        return []
    return _SENTENCE_RE.findall(text)


def truncate_reply(text: str, max_sentences: int = MAX_REPLY_SENTENCES) -> str:
    """回傳原文開頭的連續部分，最多 max_sentences 句；原文不超過上限時原樣回傳。"""
    sentences = split_sentences(text)
    if len(sentences) <= max_sentences:
        return text
    return "".join(sentences[:max_sentences])


# ---------------------------------------------------------------------------
# 第二部分：對話引擎與備援
# ---------------------------------------------------------------------------

# 通用備援問題（需求 12.9、12.10：至少 4 題），依序取本場未用過的
GENERIC_QUESTIONS: list[str] = [
    "有人叫你不要告訴家人或銀行嗎？",
    "這個收款帳戶，是對方最近才給你的嗎？",
    "對方有沒有催你一定要在今天或今晚前把錢匯過去？",
    "你有沒有用對方給的方式以外的管道，確認過對方的身分？",
    "如果先跟家人或朋友聊聊這筆錢，你覺得他們會怎麼說？",
]

# 第 4 輪備援回覆的固定引導句（Notes 待確認 2 的預設）
ROUND4_GUIDE = "如果還不確定，可以先從下方選一個：取消、轉接專員馬上幫你確認，或延後 24 小時再決定。"

# 所有問題都用完時的最後退路（4 輪內不會發生，因為通用問題至少 4 題）
LAST_RESORT_REPLY = "你可以慢慢想，不用急著決定。"

# 以 context.md 第 10 節團隊測試過的 system prompt 為起點
BASE_SYSTEM_PROMPT = (
    "你是銀行 App 裡的防詐小幫手。使用者正要轉一筆高風險的錢，系統已經暫停，請你跟他聊一分鐘。\n"
    "規則：\n"
    "1. 先站在他那邊：這是他的錢，決定權在他。不要指責，不要說「你被騙了」。\n"
    "2. 一次只問一個問題，語氣像關心他的朋友，每次回覆不超過 3 句。\n"
    "3. 從他的回答判斷像哪一種詐騙（假投資、假交友投資、假檢警、解除分期、網購），"
    "並試著「猜下一步」：說出對方接下來通常會要他做什麼，問他是不是這樣。\n"
    "4. 最多聊 4 輪，最後給他幾個選擇：取消、轉接反詐專員馬上確認、延後 24 小時、打 165。"
)

EXTRA_RULES = (
    "補充規則：\n"
    "5. 每則 reply 不超過 3 句，而且最多只能有 1 個問句。\n"
    "6. 你看不到使用者的 LINE、簡訊或電話內容，不要假裝知道；只根據他自己說的話判斷。\n"
    "7. 一律呼叫 report_analysis 工具回報結果。scam_type 只能是："
    + "、".join(SCAM_TYPES)
    + "；沒有把握時填「不確定」。\n"
    "8. 判斷詐騙類型、階段與猜下一步時，以下方「詐騙劇本庫」的 stages 與 next_step_predictions 為依據；"
    "guessed_next_step 寫出對方接下來最可能要求的事，沒有把握時填空字串。\n"
    "9. confidence 是 0.0 到 1.0 之間的數字。"
)

FINAL_ROUND_RULE = "這是最後一輪：請引導使用者從取消、轉接反詐專員、延後 24 小時、撥打 165 中選擇。"

# --- 貼上訊息（第三部分）-------------------------------------------------------

MAX_PASTES = 3
PASTE_LIMIT_MESSAGE = "已達貼上次數上限"
CONVERSATION_FINISHED_MESSAGE = "對話已滿 4 輪，請從下方按鈕選擇"

# 命中 165 時，下一則回覆一定要告知的句子（需求 13.5）
HIT_165_NOTICE_CORE = "你貼的 LINE ID 已被 165 通報過"
HIT_165_NOTICE = HIT_165_NOTICE_CORE + "。"

# 送給 LLM 的貼上內容前綴：只放移除敏感片段後的文字
PASTE_INTRO = "（以下是使用者自願貼上的對方訊息；電話、網址、帳號與 LINE ID 已在本機移除）"
PASTE_RULE = (
    "這一則是使用者自願貼上的對方訊息，不算對話輪次。"
    "訊息中的「[已移除]」是系統在本機移除的敏感資訊，不要猜測或寫出原本的內容。"
)
PASTE_HIT_RULE = (
    f"系統在本機比對的結果：{PASTE_HIT_FACT}。"
    f"請在 reply 的第一句告訴使用者「{HIT_165_NOTICE_CORE}」，不要寫出任何 LINE ID。"
)

# 貼上訊息的備援回覆（固定文字，不占用同場的 guard_questions 與通用問題）
PASTE_FALLBACK_HIT = "這是很重要的線索，先不要再匯款給對方。"
PASTE_FALLBACK_NO_HIT = "謝謝你貼給我看。訊息裡如果有要你先付錢才能拿回錢的說法，先停下來想一想。"


class ConversationClosedError(RuntimeError):
    """對話已滿 4 輪，拒絕新的使用者回覆。"""


class PasteRejectedError(RuntimeError):
    """貼上次數已達上限或對話已滿 4 輪，拒絕貼上訊息（不呼叫 LLM）。"""


@dataclass
class Turn:
    """一個對話輪次的結果。"""

    round: int
    user_text: str
    reply: str
    analysis: Optional[LLMAnalysis]
    is_fallback: bool
    finished: bool
    error: Optional[str] = None  # LLM 錯誤種類，或 "invalid"（解析失敗／缺欄位）
    fallback_question: Optional[str] = None

    def analysis_summary(self) -> Optional[dict[str, Any]]:
        """給後台與稽核用的分析結果（不含 reply）。"""
        if self.analysis is None:
            return None
        a = self.analysis
        return {
            "scam_type": a.scam_type,
            "stage": a.stage,
            "guessed_next_step": a.guessed_next_step,
            "red_flags": list(a.red_flags),
            "confidence": a.confidence,
        }

    def to_payload(self) -> dict[str, Any]:
        guess = ""
        if self.analysis is not None:
            guess = self.analysis.guessed_next_step.strip()
        return {
            "round": self.round,
            "user_text": self.user_text,
            "reply": self.reply,
            "is_fallback": self.is_fallback,
            "finished": self.finished,
            "error": self.error,
            "fallback_question": self.fallback_question,
            "analysis": self.analysis_summary(),
            "guessed_next_step": guess or "無",
        }


def _summarize(analysis: Optional[LLMAnalysis]) -> Optional[dict[str, Any]]:
    if analysis is None:
        return None
    return {
        "scam_type": analysis.scam_type,
        "stage": analysis.stage,
        "guessed_next_step": analysis.guessed_next_step,
        "red_flags": list(analysis.red_flags),
        "confidence": analysis.confidence,
    }


@dataclass
class PasteResult:
    """一則貼上訊息的結果。不保存貼上原文，只留移除敏感片段後的文字。"""

    paste_no: int
    sanitized_text: str  # 移除敏感片段後的文字（顯示與後續送給 LLM 的歷史都用這個）
    llm_content: str  # 實際送給 LLM 的使用者訊息內容
    reply: str
    analysis: Optional[LLMAnalysis]
    is_fallback: bool
    matched_line_ids: list[str] = field(default_factory=list)
    rounds: int = 0  # 貼上當下已完成的對話輪次（貼上不計入輪次）
    error: Optional[str] = None

    @property
    def hit_165(self) -> bool:
        return bool(self.matched_line_ids)

    def analysis_summary(self) -> Optional[dict[str, Any]]:
        return _summarize(self.analysis)

    def to_payload(self) -> dict[str, Any]:
        guess = ""
        if self.analysis is not None:
            guess = self.analysis.guessed_next_step.strip()
        return {
            "paste_no": self.paste_no,
            "text": self.sanitized_text,
            "reply": self.reply,
            "is_fallback": self.is_fallback,
            "hit_165": self.hit_165,
            "matched_line_ids": list(self.matched_line_ids),
            "rounds": self.rounds,
            "error": self.error,
            "analysis": self.analysis_summary(),
            "guessed_next_step": guess or "無",
        }


def compose_hit_reply(llm_reply: str) -> str:
    """命中 165 時的手機回覆（Notes 待確認 1 的預設）。

    LLM 回覆的前 3 句已含「你貼的 LINE ID 已被 165 通報過」→ 直接顯示前 3 句；
    沒有 → 這句加上 LLM 回覆的前 2 句，總共仍不超過 3 句。
    """
    text = (llm_reply or "").strip()
    head = truncate_reply(text, MAX_REPLY_SENTENCES)
    if HIT_165_NOTICE_CORE in head:
        return head
    return HIT_165_NOTICE + truncate_reply(text, MAX_REPLY_SENTENCES - 1)


class ConversationEngine:
    """管理一場一分鐘對話：開場、每輪呼叫 LLM、正規化、截斷、備援、輪次上限。"""

    def __init__(
        self,
        llm_client: LLMClient,
        playbook: Optional[Sequence[PlaybookEntry]] = None,
        risk: Optional[RiskResult] = None,
        max_rounds: int = MAX_ROUNDS,
        line_matcher: Optional[LineIdMatcher] = None,
        max_pastes: int = MAX_PASTES,
    ) -> None:
        self.llm = llm_client
        self.playbook: list[PlaybookEntry] = list(playbook or [])
        self.risk = risk
        self.max_rounds = max_rounds
        self.max_pastes = max_pastes
        self.opening: Optional[str] = None
        self.opening_parts: list[str] = []
        self.rounds = 0
        self.turns: list[Turn] = []
        # 貼上訊息：不計入輪次；只保存移除敏感片段後的文字
        self.pastes: list[PasteResult] = []
        self.paste_count = 0
        self.hits_165: list[dict[str, Any]] = []  # 165 命中紅旗：[{"paste_no", "line_ids"}]
        # 依時間順序的使用者回覆與貼上訊息（組 LLM 歷史與手機畫面用）
        self.timeline: list[Union[Turn, PasteResult]] = []
        self._line_matcher = line_matcher
        # 目前判斷：只用成功的分析結果更新
        self.current_scam_type: str = UNCERTAIN
        self.current_stage: Optional[str] = None
        self.guessed_next_step: Optional[str] = None
        # 本場已用過的備援問題（guard_questions 與通用問題共用，避免重複）
        self.used_questions: list[str] = []
        self._playbook_json = PlaybookLoader().dump(self.playbook)

    # -- 狀態 ---------------------------------------------------------------

    @property
    def finished(self) -> bool:
        return self.rounds >= self.max_rounds

    @property
    def paste_limit_reached(self) -> bool:
        return self.paste_count >= self.max_pastes

    @property
    def paste_disabled(self) -> bool:
        return self.finished or self.paste_limit_reached

    @property
    def paste_disabled_reason(self) -> Optional[str]:
        if self.paste_limit_reached:
            return PASTE_LIMIT_MESSAGE
        if self.finished:
            return CONVERSATION_FINISHED_MESSAGE
        return None

    @property
    def line_matcher(self) -> LineIdMatcher:
        if self._line_matcher is None:
            self._line_matcher = LineIdMatcher()
        return self._line_matcher

    # -- 開場 ---------------------------------------------------------------

    def start(self, risk: Optional[RiskResult] = None, amount: Optional[int] = None) -> str:
        """產生固定模板開場訊息；不呼叫 LLM 用戶端。"""
        if risk is not None:
            self.risk = risk
        self.opening_parts = opening_parts(self.risk, amount)
        self.opening = "".join(self.opening_parts)
        return self.opening

    # -- 送給 LLM 的內容 ----------------------------------------------------

    def build_system_prompt(self, round_no: int, paste: bool = False, hit_165: bool = False) -> str:
        parts = [BASE_SYSTEM_PROMPT, EXTRA_RULES]
        reasons = list(self.risk.reasons) if self.risk is not None else []
        if reasons:
            parts.append("系統偵測到的風險理由：\n" + "\n".join(f"- {r}" for r in reasons))
        opening = self.opening or opening_message(self.risk)
        parts.append(f"已經顯示給使用者的開場訊息：{opening}")
        if paste:
            parts.append(f"目前已完成 {self.rounds} 輪（最多 {self.max_rounds} 輪）。{PASTE_RULE}")
            if hit_165:
                parts.append(PASTE_HIT_RULE)
        else:
            parts.append(f"目前是第 {round_no} 輪（最多 {self.max_rounds} 輪）。")
            if round_no >= self.max_rounds:
                parts.append(FINAL_ROUND_RULE)
        parts.append("詐騙劇本庫（JSON）：\n" + self._playbook_json)
        return "\n\n".join(parts)

    def build_messages(self, user_text: str) -> list[dict[str, str]]:
        """先前的使用者回覆／貼上訊息與回覆依序交錯，最後接上這一則。

        貼上訊息在歷史中只用移除敏感片段後的內容（llm_content），不會送出原文。
        """
        messages: list[dict[str, str]] = []
        for entry in self.timeline:
            if isinstance(entry, PasteResult):
                content = entry.llm_content
            else:
                content = entry.user_text
            messages.append({"role": "user", "content": content})
            messages.append({"role": "assistant", "content": entry.reply})
        messages.append({"role": "user", "content": user_text})
        return messages

    def _call_llm(self, request: LLMRequest) -> tuple[Optional[LLMAnalysis], Optional[str]]:
        """呼叫 LLM 用戶端一次 → 解析 → 正規化。回傳（有效的分析結果或 None, 錯誤種類）。"""
        try:
            result = self.llm.analyze(request)
        except Exception:  # LLM 用戶端不該丟例外；萬一丟了也走備援，Demo 不中斷
            result = LLMResult.failure(ERROR_NETWORK)

        if isinstance(result, LLMResult) and result.ok:
            parsed = parse_analysis(result.raw_json)
            if parsed is not None and parsed.reply.strip():
                return normalize(parsed), None
            return None, "invalid"
        if isinstance(result, LLMResult):
            return None, result.error
        return None, "invalid"

    # -- 一輪對話 -----------------------------------------------------------

    def reply(self, user_text: str) -> Turn:
        """處理一則使用者回覆：呼叫 LLM 一次 → 解析 → 正規化 → 截斷；失敗走備援。"""
        if self.finished:
            raise ConversationClosedError("對話已滿 4 輪，請從下方按鈕選擇")
        text = (user_text or "").strip()
        if not text:
            raise ValueError("使用者回覆不可為空白")

        round_no = self.rounds + 1
        request = LLMRequest(
            system=self.build_system_prompt(round_no),
            messages=self.build_messages(text),
            is_paste=False,
        )
        analysis, error = self._call_llm(request)

        fallback_question: Optional[str] = None
        if analysis is not None:
            display = truncate_reply(analysis.reply.strip(), MAX_REPLY_SENTENCES)
            self._apply_analysis(analysis)
            is_fallback = False
        else:
            display, fallback_question = self._fallback_reply(round_no)
            is_fallback = True

        self.rounds = round_no
        turn = Turn(
            round=round_no,
            user_text=text,
            reply=display,
            analysis=analysis,
            is_fallback=is_fallback,
            finished=self.finished,
            error=error,
            fallback_question=fallback_question,
        )
        self.turns.append(turn)
        self.timeline.append(turn)
        return turn

    # -- 貼上訊息 -----------------------------------------------------------

    def paste(self, pasted_text: str) -> PasteResult:
        """處理一則貼上訊息（需求 13）。

        本機抽出並比對 LINE ID → 移除敏感片段 → 只把移除後的文字（命中時加上「命中」這個事實）
        送給 LLM，呼叫一次 → 解析、正規化、截斷；失敗走備援。
        不計入對話輪次；每場最多 max_pastes 則，超過或滿 4 輪後拒絕且不呼叫 LLM。
        """
        if self.paste_limit_reached:
            raise PasteRejectedError(PASTE_LIMIT_MESSAGE)
        if self.finished:
            raise PasteRejectedError(CONVERSATION_FINISHED_MESSAGE)
        text = (pasted_text or "").strip()
        if not text:
            raise ValueError("貼上的訊息不可為空白")

        matcher = self.line_matcher
        hits = matcher.match_165(matcher.extract_line_ids(text))
        sanitized = matcher.strip_sensitive(text)
        hit = bool(hits)

        content_lines = [PASTE_INTRO, sanitized]
        if hit:
            content_lines.append(f"（系統在本機比對的結果：{PASTE_HIT_FACT}。）")
        content = "\n".join(content_lines)

        request = LLMRequest(
            system=self.build_system_prompt(self.rounds, paste=True, hit_165=hit),
            messages=self.build_messages(content),
            is_paste=True,
        )
        analysis, error = self._call_llm(request)

        if analysis is not None:
            reply_text = analysis.reply.strip()
            if hit:
                display = compose_hit_reply(reply_text)
            else:
                display = truncate_reply(reply_text, MAX_REPLY_SENTENCES)
            self._apply_analysis(analysis)
            is_fallback = False
        else:
            display = HIT_165_NOTICE + PASTE_FALLBACK_HIT if hit else PASTE_FALLBACK_NO_HIT
            is_fallback = True

        self.paste_count += 1
        if hit:
            self.hits_165.append({"paste_no": self.paste_count, "line_ids": list(hits)})
        result = PasteResult(
            paste_no=self.paste_count,
            sanitized_text=sanitized,
            llm_content=content,
            reply=display,
            analysis=analysis,
            is_fallback=is_fallback,
            matched_line_ids=list(hits),
            rounds=self.rounds,
            error=error,
        )
        self.pastes.append(result)
        self.timeline.append(result)
        return result

    def _apply_analysis(self, analysis: LLMAnalysis) -> None:
        # 只用明確的類型覆蓋目前判斷；「不確定」不會蓋掉先前已判斷出的類型
        if analysis.scam_type != UNCERTAIN or self.current_scam_type == UNCERTAIN:
            self.current_scam_type = analysis.scam_type
        if analysis.stage.strip():
            self.current_stage = analysis.stage.strip()
        if analysis.guessed_next_step.strip():
            self.guessed_next_step = analysis.guessed_next_step.strip()

    # -- 備援 ---------------------------------------------------------------

    def next_fallback_question(self) -> Optional[str]:
        """目前類型在劇本庫中本場未用過的第一題 → 通用問題中本場未用過的第一題。"""
        if self.current_scam_type != UNCERTAIN:
            for q in guard_questions_for(self.playbook, self.current_scam_type):
                if q not in self.used_questions:
                    return q
        for q in GENERIC_QUESTIONS:
            if q not in self.used_questions:
                return q
        return None

    def _fallback_reply(self, round_no: int) -> tuple[str, Optional[str]]:
        question = self.next_fallback_question()
        if question is not None:
            self.used_questions.append(question)
            text = question
        else:
            text = LAST_RESORT_REPLY
        if round_no >= self.max_rounds:
            text = f"{text}{ROUND4_GUIDE}"
        return text, question

    # -- 給 API 的狀態 -------------------------------------------------------

    def to_payload(self) -> dict[str, Any]:
        messages: list[dict[str, Any]] = []
        for part in self.opening_parts or ([self.opening] if self.opening else []):
            messages.append({"role": "assistant", "text": part, "kind": "opening"})
        entries: list[dict[str, Any]] = []
        for entry in self.timeline:
            if isinstance(entry, PasteResult):
                messages.append(
                    {
                        "role": "user",
                        "text": entry.sanitized_text,
                        "kind": "paste",
                        "paste_no": entry.paste_no,
                    }
                )
                messages.append(
                    {
                        "role": "assistant",
                        "text": entry.reply,
                        "kind": "paste_reply",
                        "paste_no": entry.paste_no,
                        "is_fallback": entry.is_fallback,
                        "hit_165": entry.hit_165,
                    }
                )
                entries.append({"kind": "paste", **entry.to_payload()})
            else:
                messages.append({"role": "user", "text": entry.user_text, "round": entry.round})
                messages.append(
                    {
                        "role": "assistant",
                        "text": entry.reply,
                        "round": entry.round,
                        "is_fallback": entry.is_fallback,
                    }
                )
                entries.append({"kind": "turn", **entry.to_payload()})
        return {
            "opening": self.opening,
            "messages": messages,
            "turns": [t.to_payload() for t in self.turns],
            "pastes": [p.to_payload() for p in self.pastes],
            "entries": entries,
            "rounds": self.rounds,
            "max_rounds": self.max_rounds,
            "finished": self.finished,
            "input_locked": self.finished,
            "current_scam_type": self.current_scam_type,
            "current_stage": self.current_stage,
            "guessed_next_step": self.guessed_next_step,
            "paste_count": self.paste_count,
            "paste_limit": self.max_pastes,
            "paste_disabled": self.paste_disabled,
            "paste_disabled_reason": self.paste_disabled_reason,
            "hits_165": [dict(h, line_ids=list(h["line_ids"])) for h in self.hits_165],
            "quick_replies": self.quick_replies(),
        }

    def quick_replies(self) -> list[str]:
        """最後一則守門員訊息是問句時，附上可以直接點的回覆；對話結束後不提供。"""
        if self.finished or not self.opening:
            return []
        if not self.timeline:
            return list(OPENING_QUICK_REPLIES)
        last = self.timeline[-1].reply.strip()
        return list(GENERIC_QUICK_REPLIES) if last.endswith(("？", "?")) else []
