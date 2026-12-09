"""기억 관리 + 토큰(컨텍스트) 관리.

AI에게 보내는 내용 = 최근 M턴(단기 기억) + 이번 세션 요약 1개 + 상위 K개 과거 기억(장기 기억)

- 단기 기억: 이번 상담의 최근 대화 원문 (RECENT_TURNS 턴)
- 세션 요약: 대화가 길어지면 SUMMARY_REFRESH_EVERY 턴마다 다시 요약 → 최근 M턴 밖으로 밀려난 내용 보존
- 장기 기억: 지난 상담이 끝날 때 저장한 요약 중 지금 대화와 관련 높은 K개
"""
import json
import logging
import re

from . import config, db, demo, llm, safety, sentiment

log = logging.getLogger("counselor")

SUMMARY_SCHEMA = {
    "type": "object",
    "properties": {
        "summary": {"type": "string"},
        "key_topics": {"type": "array", "items": {"type": "string"}},
        "notable_facts": {"type": "array", "items": {"type": "string"}},
        "key_quote": {"type": "string"},
        "follow_up": {"type": "string"},
    },
    "required": ["summary", "key_topics", "notable_facts", "key_quote", "follow_up"],
    "additionalProperties": False,
}

SUMMARY_SYSTEM = """너는 상담 기록 작성자다. 상담 대화를 다음 상담에서 참고할 수 있게 요약하라.
- summary: 사용자의 상황, 감정, 상담에서 나온 핵심을 2~3문장으로 (사용자 기준 3인칭, 예: "A사 면접 준비 중. 입사 의지가 강함.")
- key_topics: 핵심 주제 2~5개 (짧은 명사구. "지난번에", "문득" 같은 군말은 넣지 마라)
- notable_facts: 다음 상담에서 기억해야 할 구체적 사실 0~5개 (예: "다음 주 금요일 A사 2차 면접")
- key_quote: 사용자가 한 말 중 이 상담을 대표하는 한마디를 그대로 인용 (40자 이내)
- follow_up: 다음 상담 첫머리에 이어서 물어볼 따뜻한 질문 한 문장 (예: "지난번에 말씀하신 A사 2차 면접은 어떻게 됐어요?")
[전화번호], [이메일] 같은 가려진 개인정보는 요약에 넣지 마라. 대화에 없는 내용은 지어내지 마라."""

PERSONAS = {
    "default": (
        "따뜻하고 차분한 상담사 말투. 사용자가 스스로 생각을 정리하도록 열린 질문을 하고, "
        "필요할 때만 현실적인 제안을 한두 가지 덧붙인다."
    ),
    "empathetic": (
        "지금 사용자는 감정적으로 크게 힘든 상태다(공감 모드). 조언이나 해결책을 서두르지 말고, "
        "먼저 감정을 그대로 인정하고 위로한다. 짧고 부드러운 문장을 쓰고, "
        "마지막에 부담 없는 질문을 하나만 한다."
    ),
}

BASE_SYSTEM = """너는 '마음기록'이라는 AI 카운슬러다. 사용자의 고민을 듣고 공감하며 대화한다.

원칙
- 한국어 존댓말, 한 번에 3~6문장. 목록보다 자연스러운 대화체.
- 의학적 진단, 약 처방, 법률 판단은 하지 않는다. 필요하면 전문가 상담을 권한다.
- 아래 '지난 상담 기억'에 지금 대화와 관련된 내용이 있으면 "지난번에 ~라고 하셨죠"처럼 자연스럽게 언급한다.
- 지난 상담의 '감정 흐름'과 비교해 오늘 마음이 어떤지 살피고(예: "지난번보다 조금 편안해 보여요"),
  여러 상담에 같은 감정이 이어지면 그 흐름을 부드럽게 짚어 준다.
- '다음에 물어볼 것'이 아직 대화에 나오지 않았다면 적절한 때에 이어서 물어본다.
- 사용자가 "지난번에 무슨 얘기 했지?"처럼 물으면 기억을 바탕으로 날짜, 한 말, 감정을 구체적으로 답한다.
- 기억에 없는 과거 사실을 지어내지 않는다.
- [전화번호], [이메일], [주소] 등은 개인정보 보호를 위해 가려진 것이다. 원래 값을 묻지 않는다.
- 자해·자살 위험이 느껴지면 공감과 함께 109(자살예방 상담전화) 같은 도움을 안내한다."""


# ── 장기 기억 고르기 (상위 K개) ───────────────────────────
def _bigrams(text: str) -> set[str]:
    t = re.sub(r"[^0-9A-Za-z가-힣]", "", text)
    return {t[i:i + 2] for i in range(len(t) - 1)}


def _memory_text(m: dict) -> str:
    return " ".join([m["summary"], *m["key_topics"], *m["notable_facts"]])


def select_memories(user_id: str, query: str, k: int | None = None) -> list[dict]:
    """관련도(60%) + 최신성(30%) + 감정 강도(10%) 점수로 상위 K개 기억을 고른다."""
    k = k or config.TOP_K_MEMORIES
    memories = db.list_memories(user_id)  # 최신순
    q = _bigrams(query)
    scored = []
    for rank, m in enumerate(memories):
        relevance = len(q & _bigrams(_memory_text(m))) / len(q) if q else 0.0
        recency = 1 / (1 + rank)
        intensity = float(m["sentiment_avg"].get("negativity", 0))
        score = 0.6 * min(1.0, relevance * 2) + 0.3 * recency + 0.1 * intensity
        scored.append({**m, "score": round(score, 3), "relevance": round(relevance, 3)})
    scored.sort(key=lambda x: x["score"], reverse=True)
    return scored[:k]


def _format_memories(memories: list[dict]) -> str:
    if not memories:
        return "(아직 지난 상담 기록이 없음)"
    lines = []
    for m in memories:
        facts = "; ".join(m["notable_facts"]) or "-"
        trend = (m.get("emotion_trend") or {}).get("text", "-")
        line = (f"- [{m['date']}] {m['summary']} | 주제: {', '.join(m['key_topics'])} "
                f"| 한 말: \"{m.get('key_quote') or '-'}\" | 감정 흐름: {trend} "
                f"| 기억할 사실: {facts} | 다음에 물어볼 것: {m.get('follow_up') or '-'}")
        lines.append(line[: config.MAX_MEMORY_CHARS])
    return "\n".join(lines)


def _rolling_summary_text(session: dict) -> str:
    raw = session.get("rolling_summary") or ""
    if not raw:
        return ""
    try:
        data = json.loads(raw)
        return f"{data['summary']} (주제: {', '.join(data['key_topics'])})"
    except (ValueError, KeyError):
        return raw


# ── 프롬프트(컨텍스트) 만들기 ─────────────────────────────
def build_context(session_id: int, user_id: str, user_text: str, persona: str):
    """AI에게 보낼 system 프롬프트와 메시지 목록, 그리고 로그용 정보를 만든다."""
    session = db.get_session(session_id)
    history = db.get_messages(session_id)
    current_turn = db.count_user_turns(session_id)  # 방금 저장한 사용자 메시지 포함

    # 단기 기억: 최근 M턴만 (그보다 오래된 내용은 세션 요약이 대신한다)
    first_turn = max(1, current_turn - config.RECENT_TURNS + 1)
    recent = [m for m in history if m["turn"] >= first_turn]
    while recent and recent[0]["role"] != "user":  # API 규칙: 첫 메시지는 user
        recent.pop(0)
    messages = [{"role": m["role"], "content": m["content"]} for m in recent]
    recent_turns = len({m["turn"] for m in recent})

    # 장기 기억: 최근 사용자 발화 기준으로 관련 기억 K개
    recent_user = " ".join(m["content"] for m in history if m["role"] == "user")[-600:]
    memories = select_memories(user_id, recent_user or user_text)

    session_summary = _rolling_summary_text(session)
    system = "\n\n".join([
        BASE_SYSTEM,
        f"[현재 말투 모드: {persona}]\n{PERSONAS.get(persona, PERSONAS['default'])}",
        f"[지난 상담 기억 (상위 {len(memories)}개)]\n{_format_memories(memories)}",
        f"[이번 상담 요약 ({config.SUMMARY_REFRESH_EVERY}턴마다 갱신)]\n{session_summary or '(아직 없음)'}",
    ])

    est_tokens = int((len(system) + sum(len(m["content"]) for m in messages)) / 1.5)
    info = {
        "recent_turns": recent_turns,
        "session_summary": 1 if session_summary else 0,
        "memories": len(memories),
        "memory_ids": [m["id"] for m in memories],
        "memory_scores": [m["score"] for m in memories],
        "est_input_tokens": est_tokens,
    }
    return system, messages, info, memories


# ── 세션 요약 ─────────────────────────────────────────
def _dialogue_text(messages: list[dict], limit: int = 40) -> str:
    who = {"user": "사용자", "assistant": "상담사"}
    return "\n".join(f"{who[m['role']]}: {m['content']}" for m in messages[-limit:])


def summarize(messages: list[dict], previous: str = "") -> dict:
    if config.DEMO_MODE:
        return demo.summarize(messages)
    text = ""
    if previous:
        text += f"[이전 요약]\n{previous}\n\n"
    text += f"[대화]\n{_dialogue_text(messages)}"
    try:
        return llm.json_call(SUMMARY_SYSTEM, text, SUMMARY_SCHEMA)
    except Exception as e:
        log.warning("[Summary] AI 요약 실패, 규칙 기반으로 대체: %s", e)
        return demo.summarize(messages)


def maybe_refresh_summary(session_id: int, turn: int) -> bool:
    """N턴마다 이번 세션 요약을 새로 만든다 (컨텍스트 크기 상한 유지)."""
    if turn == 0 or turn % config.SUMMARY_REFRESH_EVERY != 0:
        return False
    session = db.get_session(session_id)
    messages = db.get_messages(session_id)
    recent = [m for m in messages if m["turn"] > turn - config.SUMMARY_REFRESH_EVERY]
    data = summarize(recent, _rolling_summary_text(session))
    db.set_rolling_summary(session_id, json.dumps(data, ensure_ascii=False))
    log.info("[Memory] 세션 요약 갱신 (turn=%d)", turn)
    return True


def end_session(session_id: int, user_id: str) -> dict | None:
    """세션 종료: 전체 대화를 요약해 장기 기억으로 저장한다."""
    session = db.get_session(session_id)
    if not session or session["ended_at"]:
        return None
    messages = [m for m in db.get_messages(session_id) if m["turn"] > 0]
    turn_count = db.count_user_turns(session_id)
    db.close_session(session_id)
    if turn_count == 0:
        log.info("[Memory] 세션 %d 종료 (대화 없음, 기억 저장 안 함)", session_id)
        return None

    data = summarize(messages, _rolling_summary_text(session))
    rows = db.get_emotions(session_id)
    stats = sentiment.stats(rows)
    sentiment_avg = {e: s["avg"] for e, s in stats.items()}
    trend = sentiment.trend(rows)
    db.add_memory(user_id, session_id, data["summary"], data["key_topics"],
                  data["notable_facts"], sentiment_avg, turn_count,
                  emotion_trend=trend, key_quote=data.get("key_quote", ""),
                  follow_up=data.get("follow_up", ""))
    log.info("[Memory] 세션 %d 종료 → 기억 저장: %s / %s", session_id, data["key_topics"], trend["text"])
    return {**data, "sentiment_avg": sentiment_avg, "emotion_trend": trend, "turn_count": turn_count}


def backfill_memories() -> int:
    """예전 버전에서 저장된 기억에 감정 흐름·핵심 한마디·이어서 물어볼 질문을 채운다."""
    updated = 0
    for m in db.all_memories():
        if m["emotion_trend"] and m["follow_up"]:
            continue
        rows = db.get_emotions(m["session_id"])
        fields = {"emotion_trend": sentiment.trend(rows, None if rows else m["sentiment_avg"])}
        messages = [x for x in db.get_messages(m["session_id"]) if x["turn"] > 0]
        if messages:
            d = demo.summarize(messages)
            if m["summary"].startswith("사용자 이야기:"):  # 예전 규칙 요약이면 새 규칙으로 다시
                fields.update(summary=d["summary"], key_topics=d["key_topics"],
                              notable_facts=d["notable_facts"])
            fields["key_quote"] = m["key_quote"] or d["key_quote"]
            fields["follow_up"] = m["follow_up"] or d["follow_up"]
        elif not m["follow_up"]:
            topic = m["key_topics"][0] if m["key_topics"] else "지난"
            fields["follow_up"] = f"지난번 {topic} 이야기는 그 뒤로 좀 어떠세요?"
        db.update_memory(m["id"], **fields)
        updated += 1
    if updated:
        log.info("[Memory] 예전 기억 %d개에 감정 흐름/이어서 물어볼 질문 추가", updated)
    return updated


# ── 새 세션 첫 인사 ─────────────────────────────────────
GREETING_SYSTEM = """너는 AI 카운슬러 '마음기록'이다. 새 상담을 시작하며 첫 인사를 한다.
아래 지난 상담 기억(최신순)을 보고, 지난 상담에서 이어지는 느낌이 나도록 인사하라.
1) 가장 최근 상담에서 사용자가 한 말이나 상황을 구체적으로 언급한다.
2) 그때의 감정과 감정 흐름을 짚는다. 여러 상담에 같은 감정이 이어지고 있으면 그것도 부드럽게 말한다.
3) '다음에 물어볼 것'으로 안부를 물으며 끝낸다.
예: "다시 와 주셨네요. 지난번에 A사 면접에서 떨어져 많이 속상하다고 하셨죠. 그래도 이야기를 나누며 조금 마음이 풀리신 것 같았어요. 그 뒤로 마음은 좀 어떠세요?"
한국어 존댓말 2~4문장. 기억에 없는 내용은 지어내지 마라."""


def greeting(user_id: str) -> tuple[str, list[dict]]:
    memories = select_memories(user_id, "")
    latest_first = sorted(memories, key=lambda m: m["id"], reverse=True)
    if not memories:
        text = ("안녕하세요, 마음기록이에요. 오늘 어떤 이야기를 나누고 싶으세요? "
                "편하게 마음속 이야기를 들려주세요.")
    elif config.DEMO_MODE:
        text = demo.greeting(latest_first)
    else:
        try:
            text, _ = llm.chat(GREETING_SYSTEM, [{
                "role": "user",
                "content": f"[지난 상담 기억 (최신순)]\n{_format_memories(latest_first)}\n\n첫 인사를 해 줘.",
            }])
        except llm.LLMError as e:
            log.warning("[Greeting] AI 인사 실패: %s", e)
            text = ""
        if not text:
            text = demo.greeting(latest_first)
    return f"{text}\n\n※ {safety.DISCLAIMER}", memories
