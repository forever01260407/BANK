"""對話引擎的單元測試（任務 7.12；需求 10.2、11.8、12.4、12.9、12.13）。"""

import json
import os

import pytest

from app.conversation import (
    ANTI_COACHING_QUESTION,
    GENERIC_QUESTIONS,
    ROUND4_GUIDE,
    ConversationClosedError,
    ConversationEngine,
    normalize,
    opening_message,
    parse_analysis,
    truncate_reply,
)
from app.data_store import DataStore
from app.llm_client import DEMO_B_GUESS, REPORT_ANALYSIS_TOOL, MockBedrockClient
from app.models import SCAM_TYPES, LLMAnalysis, RiskResult
from app.playbook import PlaybookLoader
from app.risk_scorer import RiskScorer
from app.scenarios import SCENARIOS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(ROOT, "data")
PLAYBOOK = PlaybookLoader().load(os.path.join(DATA_DIR, "scam_playbook.json"))
FAKE_INVEST_QUESTIONS = [e for e in PLAYBOOK if e.scam_type == "假投資"][0].guard_questions


def _risk_b():
    s = SCENARIOS["B"]
    ctx = DataStore(DATA_DIR).build_scoring_context(
        s["user_id"], s["to_account"], s["amount"], s["purpose"], s["sim_time"], s["call_on"]
    )
    return RiskScorer().score(ctx)


def _analysis_json(**overrides):
    data = {
        "reply": "我懂。你願意多說一點嗎？",
        "scam_type": "假投資",
        "stage": "要求保證金",
        "guessed_next_step": "對方可能會再要求匯款",
        "red_flags": ["被要求先付錢"],
        "confidence": 0.7,
    }
    data.update(overrides)
    return json.dumps(data, ensure_ascii=False)


# --- 開場 ---------------------------------------------------------------------


def test_opening_uses_template_and_does_not_call_llm():
    risk = _risk_b()
    mock = MockBedrockClient.demo_script_b()
    engine = ConversationEngine(mock, PLAYBOOK, risk)
    opening = engine.start()
    assert mock.calls == 0
    # 重新設計的開場：先自我介紹、說明錢還沒轉出，再說理由與「決定權在你」，最後反教戰提問
    assert opening.startswith("我是示範銀行的轉帳守門員。")
    assert "還沒有轉出" in opening
    assert "這是你的錢，決定權在你。" in opening
    assert len(engine.opening_parts) == 3
    assert "".join(engine.opening_parts) == opening
    assert "50 倍" in opening
    assert risk.reasons[0] in opening
    assert opening.endswith(ANTI_COACHING_QUESTION)
    assert "你被騙了" not in opening


def test_opening_without_reasons_still_has_required_parts():
    text = opening_message(RiskResult(score=60, level="HIGH", reasons=[], hit_rules=[]))
    assert "決定權在你" in text
    assert ANTI_COACHING_QUESTION in text


# --- 解析、正規化、截斷 -------------------------------------------------------


@pytest.mark.parametrize(
    "raw",
    [
        "不是 JSON",
        "[]",
        "123",
        '{"reply": "x"}',
        json.dumps({"scam_type": "假投資", "stage": "", "guessed_next_step": "", "red_flags": [], "confidence": 0.1}),
        json.dumps({"reply": 5, "scam_type": "假投資", "stage": "", "guessed_next_step": "", "red_flags": [], "confidence": 0.1}),
        None,
    ],
)
def test_parse_analysis_invalid(raw):
    assert parse_analysis(raw) is None


def test_normalize_example():
    a = LLMAnalysis(
        reply="好。",
        scam_type="投資詐騙",
        stage="",
        guessed_next_step="",
        red_flags=[],
        confidence=1.7,
    )
    n = normalize(a)
    assert n.scam_type == "不確定"
    assert n.confidence == 1.0
    assert normalize(n) == n


def test_truncate_example():
    assert truncate_reply("一。二！三？四。", 3) == "一。二！三？"


def test_report_analysis_tool_schema():
    spec = REPORT_ANALYSIS_TOOL["toolSpec"]
    assert spec["name"] == "report_analysis"
    schema = spec["inputSchema"]["json"]
    assert set(schema["required"]) == {
        "reply",
        "scam_type",
        "stage",
        "guessed_next_step",
        "red_flags",
        "confidence",
    }
    assert schema["properties"]["scam_type"]["enum"] == SCAM_TYPES


def test_llm_client_module_does_not_mention_aws_sdk():
    with open(os.path.join(ROOT, "app", "llm_client.py"), "r", encoding="utf-8") as f:
        assert "boto3" not in f.read()


# --- 情境 B 的 Mock 腳本 -------------------------------------------------------


def test_demo_script_b_four_rounds_then_closed():
    mock = MockBedrockClient.demo_script_b()
    engine = ConversationEngine(mock, PLAYBOOK, _risk_b())
    engine.start()

    t1 = engine.reply("是老師叫我先繳保證金")
    assert t1.round == 1 and not t1.is_fallback
    assert "稅金" in t1.reply and "解凍費" in t1.reply
    assert "他有跟你提過還要付其他費用嗎？" in t1.reply
    assert engine.current_scam_type == "假投資"
    assert engine.guessed_next_step == DEMO_B_GUESS

    engine.reply("他說今晚前要匯")
    engine.reply("老師說先不要跟家人講")
    t4 = engine.reply("那我該怎麼辦")
    assert t4.round == 4 and t4.finished
    # 第 4 輪引導使用者從三個大按鈕中選擇
    for word in ("取消", "延後 24 小時", "165"):
        assert word in t4.reply
    assert mock.calls == 4

    with pytest.raises(ConversationClosedError):
        engine.reply("第五則")
    assert mock.calls == 4


def test_llm_request_contains_playbook_and_rules_but_opening_is_not_a_message():
    mock = MockBedrockClient.demo_script_b()
    engine = ConversationEngine(mock, PLAYBOOK, _risk_b())
    engine.start()
    engine.reply("是老師叫我先繳保證金")
    req = mock.requests[0]
    assert "繳了之後還會再以稅金、解凍費等名目要求匯款" in req.system  # 劇本庫在指示裡
    assert "不超過 3 句" in req.system
    assert "你被騙了" in req.system  # 以「不要說」的形式出現
    assert req.messages == [{"role": "user", "content": "是老師叫我先繳保證金"}]
    assert req.is_paste is False

    engine.reply("第二則")
    engine.reply("第三則")
    engine.reply("第四則")
    assert "這是最後一輪" in mock.requests[3].system
    assert "這是最後一輪" not in mock.requests[2].system
    # 歷史依序 user / assistant 交錯
    roles = [m["role"] for m in mock.requests[3].messages]
    assert roles == ["user", "assistant", "user", "assistant", "user", "assistant", "user"]


# --- 備援 ---------------------------------------------------------------------


def test_fallback_uncertain_type_uses_generic_questions_in_order_and_round4_guide():
    mock = MockBedrockClient.always_error("timeout")
    engine = ConversationEngine(mock, PLAYBOOK, _risk_b())
    engine.start()
    turns = [engine.reply(f"回覆 {i}") for i in range(4)]
    assert all(t.is_fallback for t in turns)
    assert [t.fallback_question for t in turns] == GENERIC_QUESTIONS[:4]
    assert turns[3].reply == GENERIC_QUESTIONS[3] + ROUND4_GUIDE
    assert ROUND4_GUIDE not in turns[2].reply
    assert len({t.reply for t in turns}) == 4
    with pytest.raises(ConversationClosedError):
        engine.reply("第五則")


def test_fallback_uses_playbook_guard_questions_first_in_order():
    script = [_analysis_json(), MockBedrockClient.error("network")]
    engine = ConversationEngine(MockBedrockClient(script), PLAYBOOK, _risk_b())
    engine.start()
    t1 = engine.reply("老師要我繳保證金")
    assert not t1.is_fallback
    assert engine.current_scam_type == "假投資"
    t2 = engine.reply("嗯")
    t3 = engine.reply("嗯嗯")
    t4 = engine.reply("嗯嗯嗯")
    assert [t2.fallback_question, t3.fallback_question, t4.fallback_question] == FAKE_INVEST_QUESTIONS[:3]
    assert t4.reply.endswith(ROUND4_GUIDE)
    # 備援不會清掉先前成功的猜測
    assert engine.guessed_next_step == "對方可能會再要求匯款"


def test_fallback_switches_to_generic_after_guard_questions_used_up():
    data = json.loads(PlaybookLoader().dump(PLAYBOOK))
    for entry in data:
        if entry["scam_type"] == "假投資":
            entry["guard_questions"] = ["只有這一題劇本問題嗎？"]
    playbook = PlaybookLoader().parse(data)

    script = [_analysis_json(), MockBedrockClient.error("credential")]
    engine = ConversationEngine(MockBedrockClient(script), playbook, _risk_b())
    engine.start()
    engine.reply("老師要我繳保證金")
    t2 = engine.reply("嗯")
    t3 = engine.reply("嗯嗯")
    t4 = engine.reply("嗯嗯嗯")
    assert t2.fallback_question == "只有這一題劇本問題嗎？"
    assert t3.fallback_question == GENERIC_QUESTIONS[0]
    assert t4.fallback_question == GENERIC_QUESTIONS[1]


def test_generic_questions_skip_ones_already_used_from_playbook():
    # 劇本第一題與通用第一題相同時，同場也不重複
    assert FAKE_INVEST_QUESTIONS[0] == GENERIC_QUESTIONS[0]
    data = json.loads(PlaybookLoader().dump(PLAYBOOK))
    for entry in data:
        if entry["scam_type"] == "假投資":
            entry["guard_questions"] = [GENERIC_QUESTIONS[0]]
    playbook = PlaybookLoader().parse(data)
    script = [_analysis_json(), MockBedrockClient.error("timeout")]
    engine = ConversationEngine(MockBedrockClient(script), playbook, _risk_b())
    engine.start()
    engine.reply("a")
    qs = [engine.reply(x).fallback_question for x in ("b", "c", "d")]
    assert qs == [GENERIC_QUESTIONS[0], GENERIC_QUESTIONS[1], GENERIC_QUESTIONS[2]]


def test_out_of_range_scam_type_shows_reply_and_type_is_uncertain():
    script = [_analysis_json(reply="我們慢慢來。對方有要你保密嗎？", scam_type="投資詐騙", confidence=-2)]
    engine = ConversationEngine(MockBedrockClient(script), PLAYBOOK, _risk_b())
    engine.start()
    t = engine.reply("我不知道")
    assert not t.is_fallback
    assert t.reply == "我們慢慢來。對方有要你保密嗎？"
    assert t.analysis.scam_type == "不確定"
    assert t.analysis.confidence == 0.0
    assert t.to_payload()["analysis"]["scam_type"] == "不確定"


def test_long_reply_is_truncated_but_analysis_kept():
    script = [_analysis_json(reply="一。二。三。四？五。")]
    engine = ConversationEngine(MockBedrockClient(script), PLAYBOOK, _risk_b())
    engine.start()
    t = engine.reply("嗯")
    assert t.reply == "一。二。三。"
    assert t.analysis is not None
    assert t.analysis.reply == "一。二。三。四？五。"


def test_blank_guess_does_not_overwrite_previous_guess():
    script = [_analysis_json(guessed_next_step="會再要稅金"), _analysis_json(guessed_next_step="  ")]
    engine = ConversationEngine(MockBedrockClient(script), PLAYBOOK, _risk_b())
    engine.start()
    engine.reply("a")
    t2 = engine.reply("b")
    assert engine.guessed_next_step == "會再要稅金"
    assert t2.to_payload()["guessed_next_step"] == "無"


def test_client_exception_falls_back():
    class Boom:
        calls = 0

        def analyze(self, request):
            self.calls += 1
            raise RuntimeError("連線失敗")

    engine = ConversationEngine(Boom(), PLAYBOOK, _risk_b())
    engine.start()
    t = engine.reply("嗯")
    assert t.is_fallback and t.error == "network"


def test_blank_user_text_rejected_without_calling_llm():
    mock = MockBedrockClient.demo_script_b()
    engine = ConversationEngine(mock, PLAYBOOK, _risk_b())
    engine.start()
    with pytest.raises(ValueError):
        engine.reply("   ")
    assert mock.calls == 0
    assert engine.rounds == 0
