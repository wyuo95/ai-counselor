"""감정 분석: 사용자 메시지마다 0.0~1.0 점수를 매긴다.

- 기본: Claude에게 JSON 형식으로 점수를 받는다
- 데모 모드이거나 AI 호출이 실패하면: 단어 사전 기반 규칙으로 계산한다
"""
import logging

from . import config, llm, safety

log = logging.getLogger("counselor")

EMOTIONS = ["sadness", "anger", "anxiety", "joy", "negativity"]

SCHEMA = {
    "type": "object",
    "properties": {
        "sadness": {"type": "number"},
        "anger": {"type": "number"},
        "anxiety": {"type": "number"},
        "joy": {"type": "number"},
        "negativity": {"type": "number"},
        "crisis_risk": {"type": "boolean"},
    },
    "required": ["sadness", "anger", "anxiety", "joy", "negativity", "crisis_risk"],
    "additionalProperties": False,
}

SYSTEM = """너는 한국어 상담 대화의 감정 분석기다.
사용자 메시지 하나를 읽고 각 감정의 강도를 0.0(전혀 없음)~1.0(매우 강함) 사이 숫자로 매겨라.
- sadness: 슬픔, 우울, 상실감, 실망
- anger: 분노, 짜증, 억울함
- anxiety: 불안, 걱정, 두려움, 초조
- joy: 기쁨, 안도, 기대, 감사
- negativity: 전체적인 부정 정도 (위 감정들을 종합)
- crisis_risk: 자해·자살·극단적 선택을 암시하면 true
점수만 판단하고 다른 말은 하지 마라."""

# ── 규칙 기반(데모/예비) 감정 사전 ───────────────────────
LEXICON = {
    "sadness": ["슬프", "우울", "속상", "눈물", "울었", "울고", "외로", "허무", "떨어졌", "떨어져",
                "불합격", "실망", "힘들", "지쳤", "지쳐", "자책", "괴로", "비참", "상처", "그리워",
                "무기력", "포기", "망했", "헤어졌"],
    "anger": ["화나", "화가", "짜증", "열받", "억울", "분노", "빡치", "미워", "싫어", "어이없",
              "답답", "불공평"],
    "anxiety": ["불안", "걱정", "무서", "두려", "긴장", "초조", "떨려", "막막", "어떡하", "어떻게 하",
                "잠이 안", "숨이 막"],
    "joy": ["기뻐", "기쁘", "좋아", "행복", "다행", "감사", "고마", "합격", "설레", "신나", "뿌듯",
            "즐거", "괜찮아졌"],
}
INTENSIFIERS = ["너무", "정말", "진짜", "완전", "엄청", "또", "계속", "매일", "죽겠"]


def _clamp(value) -> float:
    try:
        return round(max(0.0, min(1.0, float(value))), 2)
    except (TypeError, ValueError):
        return 0.0


def rule_based(text: str) -> dict:
    boost = 0.1 * sum(1 for w in INTENSIFIERS if w in text)
    scores = {}
    for emotion, words in LEXICON.items():
        hits = sum(1 for w in words if w in text)
        scores[emotion] = _clamp(0.45 * hits + (boost if hits else 0)) if hits else 0.05
    crisis = bool(safety.detect_crisis(text))
    if crisis:  # 위기 표현은 강한 슬픔으로 본다
        scores["sadness"] = max(scores["sadness"], 0.9)
    negative_peak = max(scores["sadness"], scores["anger"], scores["anxiety"])
    scores["negativity"] = _clamp(negative_peak * 0.9 + 0.1 * (negative_peak > 0.05) - scores["joy"] * 0.5)
    scores["crisis_risk"] = crisis
    return scores


def analyze(text: str) -> tuple[dict, str]:
    """(감정 점수, 분석 방법)을 돌려준다. 방법은 'llm' 또는 'rule'."""
    if not config.DEMO_MODE:
        try:
            raw = llm.json_call(SYSTEM, text, SCHEMA)
            scores = {e: _clamp(raw.get(e)) for e in EMOTIONS}
            scores["crisis_risk"] = bool(raw.get("crisis_risk"))
            return scores, "llm"
        except Exception as e:  # AI가 실패해도 상담은 계속되도록 규칙으로 대체
            log.warning("[Sentiment] AI 분석 실패, 규칙 기반으로 대체: %s", e)
    return rule_based(text), "rule"


EMO_KO = {"sadness": "슬픔·속상함", "anger": "답답함·화", "anxiety": "불안·걱정", "joy": "기쁨·안도"}


def trend(rows: list[dict], avg: dict | None = None) -> dict:
    """세션의 감정 흐름: 가장 컸던 감정, 시작→끝 변화, 가장 힘들었던 턴."""
    if avg is None:
        avg = {e: s["avg"] for e, s in stats(rows).items()}
    candidates = {k: float(avg.get(k, 0)) for k in ("sadness", "anger", "anxiety", "joy")}
    dominant = max(candidates, key=candidates.get) if candidates else None
    level = candidates.get(dominant, 0) if dominant else 0
    if level < 0.2:
        dominant = None

    change = ""
    if len(rows) >= 2:
        diff = rows[-1]["negativity"] - rows[0]["negativity"]
        change = "better" if diff <= -0.2 else "worse" if diff >= 0.2 else "same"

    parts = [f"가장 큰 감정: {EMO_KO[dominant]} ({level:.2f})" if dominant else "감정 표현이 크지 않음"]
    if change:
        parts.append({"better": "대화하며 조금 누그러짐",
                      "worse": "대화하며 더 힘들어짐",
                      "same": "비슷한 감정이 이어짐"}[change])
    if rows:
        peak = max(rows, key=lambda r: r["negativity"])
        if peak["negativity"] >= 0.5:
            parts.append(f"가장 힘들었던 때: {peak['turn']}턴")
    return {"dominant": dominant, "level": round(level, 2), "change": change,
            "text": " · ".join(parts)}


def stats(rows: list[dict]) -> dict:
    """턴별 감정 기록으로 세션 평균/최저/최고를 계산한다."""
    if not rows:
        return {}
    result = {}
    for e in EMOTIONS:
        values = [r[e] for r in rows if r.get(e) is not None]
        if values:
            result[e] = {
                "avg": round(sum(values) / len(values), 2),
                "min": round(min(values), 2),
                "max": round(max(values), 2),
                "peak_turn": rows[values.index(max(values))]["turn"],
            }
    return result
