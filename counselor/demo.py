"""데모 모드(API 키 없음)용 규칙 기반 문장 만들기.

AI 없이도 '지난 상담을 기억하고 이어가는' 느낌이 나도록
- 요약: 주제 사전 + 감정 단어 + 사용자가 한 핵심 한마디(인용)
- 첫 인사: 지난번 인용 + 그때 감정 + 감정 흐름 + 이어서 물어볼 질문
- 답변: 지난 이야기 질문에 기억으로 답하기, 관련 기억 언급, 감정 변화 비교
"""
import re

# ── 주제 사전 (키워드 → 주제 이름) ─────────────────────────
TOPIC_RULES = [
    ("취업·면접", ["면접", "취업", "입사", "이직", "채용", "합격", "불합격", "서류", "자소서"]),
    ("직장 생활", ["직장", "상사", "동료", "팀장", "야근", "업무", "출근", "퇴사"]),
    ("학업·시험", ["시험", "공부", "학교", "과제", "성적", "수업", "자격증"]),
    ("진로·미래", ["진로", "미래", "꿈", "앞으로 뭐", "적성"]),
    ("자기 이해·자존감", ["나는 누구", "난 누구", "누구지", "어떤 사람", "어떤사람", "정체성", "자존감", "자신감", "나 자신"]),
    ("대처 방법", ["어떻게 행동", "어떻게 해야", "어떻게 하면", "어떡하", "방법"]),
    ("가족", ["가족", "엄마", "아빠", "부모", "언니", "오빠", "형", "누나", "동생"]),
    ("친구 관계", ["친구", "동기", "인간관계", "사람들"]),
    ("연애", ["연애", "남자친구", "여자친구", "남친", "여친", "애인", "이별", "헤어"]),
    ("수면·피로", ["잠이", "불면", "피곤", "못 자", "못자"]),
    ("건강", ["건강", "아파", "병원", "몸이"]),
    ("돈 걱정", ["돈", "월세", "빚", "대출", "생활비"]),
]

# 감정 단어 → (감정 이름, 이어 쓰는 꼴, 꾸미는 꼴)  예: 답답하고 / 답답한
FEELINGS = [
    ("답답", "답답함", "답답하고", "답답한"),
    ("속상", "속상함", "속상하고", "속상한"),
    ("불안", "불안", "불안하고", "불안한"),
    ("걱정", "걱정", "걱정되고", "걱정되는"),
    ("외로", "외로움", "외롭고", "외로운"),
    ("우울", "우울함", "우울하고", "우울한"),
    ("화나", "화남", "화가 나고", "화나는"),
    ("화가", "화남", "화가 나고", "화나는"),
    ("슬프", "슬픔", "슬프고", "슬픈"),
    ("슬퍼", "슬픔", "슬프고", "슬픈"),
    ("무기력", "무기력", "무기력하고", "무기력한"),
    ("자책", "자책감", "자책하게 되고", "자책하는"),
    ("막막", "막막함", "막막하고", "막막한"),
    ("힘들", "힘듦", "힘들고", "힘든"),
    ("지쳐", "지침", "지치고", "지친"),
    ("지쳤", "지침", "지치고", "지친"),
    ("기뻐", "기쁨", "기쁘고", "기쁜"),
    ("기쁘", "기쁨", "기쁘고", "기쁜"),
    ("설레", "설렘", "설레고", "설레는"),
    ("행복", "행복", "행복하고", "행복한"),
]
FEELING_FORMS = {name: (conn, adj) for _, name, conn, adj in FEELINGS}

# 감정 점수 기준 대표 감정 문장
EMO_PAST = {
    "sadness": "속상해하셨죠",
    "anger": "답답하고 화가 나셨죠",
    "anxiety": "걱정이 많으셨죠",
    "joy": "기분 좋은 이야기를 들려주셨죠",
}
EMO_ONGOING = {"sadness": "속상한 마음", "anger": "답답한 마음", "anxiety": "불안한 마음"}

RECALL_ASK = re.compile(r"(지난번|저번|전에|예전에|지난 상담|기억)")
RECALL_WHAT = re.compile(r"(무슨|뭐|뭘|기억나|했었|했던|말했|얘기했|이야기했)")
FUTURE_STRONG = re.compile(r"(다음 ?주|내일|모레|이번 ?주|다음 ?달|주말에|예정|하기로)")


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?。])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def _short(text: str, limit: int = 40) -> str:
    text = text.strip().rstrip(".!?")
    return text if len(text) <= limit else text[:limit].rstrip() + "…"


def find_topics(text: str) -> list[str]:
    hits = []
    for name, words in TOPIC_RULES:
        pos = [text.find(w) for w in words if w in text]
        if pos:
            hits.append((min(pos), name))
    return [name for _, name in sorted(hits)]


def find_feelings(text: str) -> list[str]:
    hits = []
    for stem, name, _, _ in FEELINGS:
        i = text.find(stem)
        if i >= 0 and name not in [n for _, n in hits]:
            hits.append((i, name))
    return [name for _, name in sorted(hits)]


def feeling_phrase(feelings: list[str]) -> str:
    """['답답함', '속상함'] → '답답하고 속상한 마음'"""
    feelings = [f for f in feelings if f in FEELING_FORMS][:2]
    if not feelings:
        return ""
    if len(feelings) == 1:
        return f"{FEELING_FORMS[feelings[0]][1]} 마음"
    return f"{FEELING_FORMS[feelings[0]][0]} {FEELING_FORMS[feelings[1]][1]} 마음"


def is_recall_question(text: str) -> bool:
    return bool(RECALL_ASK.search(text) and RECALL_WHAT.search(text))


def fact_question(fact: str) -> str:
    """'다음 주에 면담하기로 했어요' → '다음 주에 면담하기로 하신 일은 어떻게 됐어요?'"""
    fact = fact.rstrip(".!?… ")
    # 문장이 이미 '다음 주', '금요일에'처럼 때를 말하면 '지난번에'를 붙이지 않는다
    when = "" if re.match(r"(다음|내일|모레|이번|주말|[월화수목금토일]요일)", fact) else "지난번에 "
    m = re.match(r"(.+?하기로) ?(했어요|했어|했다|했습니다|해요)$", fact)
    if m:
        return f"{when}{m.group(1)} 하신 일은 어떻게 됐어요?"
    m = re.match(r"(.+?)(있어요|있어|있다|있습니다)$", fact)
    if m:
        return f"{when}{m.group(1)}있다고 하셨던 일은 어떻게 됐어요?"
    m = re.match(r"(.+?)(예정이에요|예정이야|예정이다|예정)$", fact)
    if m:
        return f"말씀하신 {m.group(1).strip()} 예정은 어떻게 됐어요?"
    return f"지난번에 \"{fact}\"라고 하셨는데, 그 일은 어떻게 됐어요?"


# ── 요약 ──────────────────────────────────────────────
def summarize(messages: list[dict]) -> dict:
    user_msgs = [m["content"] for m in messages if m["role"] == "user"]
    # "지난번에 무슨 얘기 했죠?" 같은 질문은 요약 재료에서 뺀다
    content_msgs = [u for u in user_msgs if not is_recall_question(u)] or user_msgs
    all_text = " ".join(content_msgs)

    topics = find_topics(all_text)
    feelings = find_feelings(all_text)

    # 핵심 한마디: 주제·감정 단어가 가장 많이 들어간 문장
    def weight(s: str) -> int:
        return 2 * len(find_topics(s)) + len(find_feelings(s)) + (1 if len(s) > 12 else 0)

    sentences = [s for u in content_msgs for s in _sentences(u)]
    quote = _short(max(sentences, key=weight)) if sentences else ""

    facts = []
    for s in sentences:
        if FUTURE_STRONG.search(s) and _short(s) not in facts:
            facts.append(_short(s))

    parts = []
    if quote:
        parts.append(f'"{quote}"라고 이야기함.')
    if topics:
        parts.append(f"주제: {', '.join(topics[:3])}.")
    if feelings:
        parts.append(f"느낀 감정: {', '.join(feelings[:3])}.")
    summary = " ".join(parts) or "짧게 안부를 나눔."

    if facts:
        follow_up = fact_question(facts[0])
    elif topics:
        follow_up = f"지난번에 이야기한 {topics[0]} 고민은 그 뒤로 좀 어떠세요?"
    elif feelings:
        follow_up = f"그때 느끼셨던 {feeling_phrase(feelings)}은 지금은 좀 어떠세요?"
    else:
        follow_up = "그 뒤로 어떻게 지내셨어요?"

    return {
        "summary": summary,
        "key_topics": (topics[:3] + feelings[:2]) or ["일상 대화"],
        "notable_facts": facts[:3],
        "key_quote": quote,
        "follow_up": follow_up,
    }


# ── 기억을 말로 풀기 ──────────────────────────────────────
def _date_ko(date: str) -> str:
    try:
        _, month, day = date.split("-")
        return f"{int(month)}월 {int(day)}일"
    except ValueError:
        return date


def _feelings_of(memory: dict) -> list[str]:
    return [t for t in memory.get("key_topics", []) if t in FEELING_FORMS]


def _plain_topics(memory: dict) -> list[str]:
    return [t for t in memory.get("key_topics", []) if t not in FEELING_FORMS]


def describe_memory(memory: dict) -> str:
    """기억 하나를 '지난번에는 ~라고 하시면서 ~한 마음이 컸었죠.' 문장으로."""
    trend = memory.get("emotion_trend") or {}
    quote = memory.get("key_quote") or ""
    topics = _plain_topics(memory)
    feel = feeling_phrase(_feelings_of(memory))

    if quote:
        what = f'"{quote}"라고 하시면서'
    elif topics:
        what = f"{topics[0]} 이야기를 하시면서"
    else:
        what = "이야기를 나누면서"

    if feel:
        emotion = f"{feel}이 크셨죠."
    elif trend.get("dominant") in EMO_PAST:
        strong = "많이 " if trend.get("level", 0) >= 0.5 else ""
        emotion = f"{strong}{EMO_PAST[trend['dominant']]}."
    else:
        emotion = "차분하게 마음을 들려주셨죠."
    return f"{what} {emotion}"


def change_phrase(memory: dict) -> str:
    change = (memory.get("emotion_trend") or {}).get("change")
    if change == "better":
        return "그래도 이야기를 나누면서 조금은 마음이 풀리신 것 같았어요."
    if change == "worse":
        return "이야기를 나눌수록 더 힘들어 보이셔서 마음이 쓰였어요."
    return ""


def continuity_phrase(memories: list[dict]) -> str:
    """최근 상담 여러 번에 같은 감정이 이어지면 짚어 준다."""
    recent = [(m.get("emotion_trend") or {}).get("dominant") for m in memories[:3]]
    first = recent[0] if recent else None
    if first in EMO_ONGOING and recent.count(first) >= 2:
        return f"요즘 {EMO_ONGOING[first]}이 계속 이어지고 있는 것 같아요."
    return ""


def closing(memories: list[dict]) -> list[str]:
    """마무리 질문. 같은 감정 말을 반복하지 않도록 상황에 맞게 고른다."""
    latest = memories[0]
    ongoing = continuity_phrase(memories)
    follow_up = latest.get("follow_up") or ""
    if ongoing:
        return [ongoing, "오늘은 그 마음이 좀 어떠세요?"]
    if not follow_up or follow_up.startswith("그때 느끼셨던"):
        return ["그 마음은 지금은 좀 어떠세요?"]
    return [follow_up]


def greeting(memories: list[dict]) -> str:
    """memories 는 최신순."""
    latest = memories[0]
    lines = [
        "다시 와 주셨네요.",
        f"지난번({_date_ko(latest['date'])})에는 {describe_memory(latest)}",
        change_phrase(latest),
        *closing(memories),
    ]
    return " ".join(line for line in lines if line)


# ── 상담 중 답변 ────────────────────────────────────────
EMPATHETIC_BODIES = [
    "그런 일이 있으면 마음이 무너질 만큼 힘들 수 있어요. 지금 그렇게 느끼시는 건 당연해요. "
    "괜찮다면, 가장 힘들었던 순간이 언제였는지 하나만 이야기해 줄래요?",
    "혼자 감당하기에는 정말 버거웠을 것 같아요. 여기서는 천천히 이야기해도 괜찮아요. "
    "지금 이 순간 마음은 어떤 상태인지 조금 더 들려줄 수 있을까요?",
    "이렇게 털어놓아 주셔서 고마워요. 그 마음을 조금 더 들여다보고 싶어요. "
    "그때 가장 먼저 떠올랐던 생각은 무엇이었나요?",
]
DEFAULT_BODIES = [
    "이야기해 주셔서 고마워요. 그 상황에서 어떤 마음이 가장 크게 들었는지 조금 더 들려줄 수 있을까요?",
    "그렇군요. 그 일이 요즘 일상에는 어떤 영향을 주고 있는지 궁금해요.",
    "조금씩 정리해 보면 좋겠어요. 지금 가장 마음에 걸리는 건 어떤 부분인가요?",
]


POSITIVE = re.compile(r"(다행|괜찮아|좋아|기뻐|기쁘|행복|나아졌|편해|편안|합격|설레|뿌듯|고마)")
POSITIVE_BODIES = [
    "그 말을 들으니 저도 마음이 놓여요. 어떤 점이 가장 힘이 됐는지 들려줄 수 있을까요?",
    "좋은 변화네요. 그 좋은 기분을 오래 간직하려면 어떤 게 도움이 될까요?",
    "스스로를 잘 돌보고 계신 것 같아요. 요즘 나를 편하게 해 주는 건 또 어떤 게 있나요?",
]


def reply(user_text: str, persona: str, memories: list[dict], turn: int,
          negativity: float) -> str:
    latest_first = sorted(memories, key=lambda m: m["id"], reverse=True)

    # 1) "지난번에 무슨 얘기 했죠?" → 기억을 그대로 들려준다
    if is_recall_question(user_text):
        if not latest_first:
            return "아직 저장된 지난 상담이 없어요. 오늘 이야기부터 차근차근 기억해 둘게요."
        lines = [f"네, 기억하고 있어요. 지난번({_date_ko(latest_first[0]['date'])})에는 "
                 f"{describe_memory(latest_first[0])}"]
        if len(latest_first) > 1:
            older = latest_first[1]
            topics = _plain_topics(older) or _feelings_of(older)
            if topics:
                lines.append(f"그 전({_date_ko(older['date'])})에는 {', '.join(topics[:2])} 이야기를 나눴고요.")
        if turn <= 1:
            lines.extend(closing(latest_first))
        else:  # 첫 인사에서 이미 물어봤으니 같은 질문을 반복하지 않는다
            lines.append(continuity_phrase(latest_first))
            lines.append("오늘 나눈 이야기도 잘 기억해 둘게요.")
        return " ".join(line for line in lines if line)

    parts = []
    # 2) 지금 느끼는 감정을 그대로 받아 준다
    current_feelings = find_feelings(user_text)
    feel = feeling_phrase(current_feelings)
    if feel:
        parts.append(f"{feel}이 드셨군요.")

    # 3) 관련된 지난 기억이 있으면 이어서 언급한다
    related = [m for m in memories if m.get("relevance", 0) > 0.15]
    if related and turn <= 3:
        m = related[0]
        when = f"지난번({_date_ko(m['date'])})"
        past_feelings, plain = _feelings_of(m), _plain_topics(m)
        same = [f for f in current_feelings if f in past_feelings]
        if same:
            parts.append(f"{when}에도 {feeling_phrase(same)}을 이야기하셨는데, 그 마음이 아직 이어지고 있나 봐요.")
        elif plain and past_feelings:
            parts.append(f"{when}에도 {plain[0]} 이야기를 하시면서 {feeling_phrase(past_feelings)}이 크셨던 게 기억나요.")
        elif plain:
            parts.append(f"{when}에도 {plain[0]} 이야기를 나눴던 게 기억나요.")
        elif past_feelings:
            parts.append(f"{when}에는 {feeling_phrase(past_feelings)}을 이야기하셨죠.")

    # 4) 지난 상담과 오늘 감정을 비교한다 (처음 두 턴만)
    if latest_first and turn <= 2:
        before = float(latest_first[0].get("sentiment_avg", {}).get("negativity", 0))
        if negativity - before >= 0.2:
            parts.append("지난번보다 오늘 더 힘들어 보여요.")
        elif before - negativity >= 0.2:
            parts.append("지난번보다는 조금 편안해 보여서 다행이에요.")

    if persona == "empathetic":
        bodies = EMPATHETIC_BODIES
    elif POSITIVE.search(user_text):
        bodies = POSITIVE_BODIES
    else:
        bodies = DEFAULT_BODIES
    parts.append(bodies[(turn - 1) % len(bodies)])
    return " ".join(parts)
