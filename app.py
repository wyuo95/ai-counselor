"""AI 카운슬러 '마음기록' 서버.

실행: python app.py  →  브라우저에서 http://127.0.0.1:8000
화면(frontend 폴더)과 API를 한 서버(한 주소)에서 함께 제공한다.
"""
import logging
from datetime import datetime

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from counselor import auth, config, db, demo, llm, memory, pii, safety, sentiment

# ── 로그: 터미널 + data/counselor.log 파일 ────────────────
config.STORAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(config.STORAGE_PATH.parent / "counselor.log", encoding="utf-8"),
    ],
)
log = logging.getLogger("counselor")

app = FastAPI(title="AI 카운슬러 마음기록")
db.init_db()
auth.ensure_demo_account()
memory.backfill_memories()


class ChatRequest(BaseModel):
    session_id: int
    message: str


class Credentials(BaseModel):
    username: str
    password: str


def _bearer(authorization: str | None) -> str | None:
    if authorization and authorization.lower().startswith("bearer "):
        return authorization[7:].strip()
    return None


def current_user(authorization: str | None = Header(None)) -> dict:
    """요청에 실린 로그인 표로 '지금 누구인지' 알아낸다. 없거나 만료되면 401."""
    user = auth.user_from_token(_bearer(authorization))
    if not user:
        raise HTTPException(401, "로그인이 필요해요.")
    return user


def _own_session(session_id: int, user: dict) -> dict:
    """내 상담만 열 수 있다. 남의 상담 번호를 넣어도 '없음'으로 답한다."""
    session = db.get_session(session_id)
    if not session or session["user_id"] != user["user_id"]:
        raise HTTPException(404, "세션을 찾을 수 없어요.")
    return session


def _memory_card(m: dict) -> dict:
    """화면에 보여줄 기억 정보."""
    return {
        "id": m["id"], "date": m["date"], "summary": m["summary"],
        "key_topics": m["key_topics"], "score": m.get("score"),
        "key_quote": m.get("key_quote", ""), "follow_up": m.get("follow_up", ""),
        "emotion_trend": m.get("emotion_trend", {}),
    }


# ── 로그인 / 회원가입 ────────────────────────────────────
@app.post("/api/auth/register")
def register(req: Credentials):
    try:
        auth.register(req.username, req.password)
        token, user = auth.login(req.username, req.password)
    except auth.AuthError as e:
        raise HTTPException(e.status, str(e))
    log.info("[Auth] 회원가입 user=%s", user["user_id"])
    return {"token": token, "user": user}


@app.post("/api/auth/login")
def login(req: Credentials):
    try:
        token, user = auth.login(req.username, req.password)
    except auth.AuthError as e:
        raise HTTPException(e.status, str(e))
    log.info("[Auth] 로그인 user=%s", user["user_id"])
    return {"token": token, "user": user}


@app.post("/api/auth/logout")
def logout(authorization: str | None = Header(None)):
    auth.logout(_bearer(authorization))
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: dict = Depends(current_user)):
    return {"user": user}


# ── API ──────────────────────────────────────────────
@app.get("/api/status")
def status():
    return {
        "demo_mode": config.DEMO_MODE,
        "model": None if config.DEMO_MODE else config.LLM_MODEL,
        "disclaimer": safety.DISCLAIMER,
        "token_policy": {
            "recent_turns": config.RECENT_TURNS,
            "top_k_memories": config.TOP_K_MEMORIES,
            "summary_refresh_every": config.SUMMARY_REFRESH_EVERY,
        },
        "empathy_threshold": config.EMPATHY_THRESHOLD,
    }


@app.post("/api/sessions/start")
def start_session(user: dict = Depends(current_user)):
    user_id = user["user_id"]
    # 끝내지 않고 떠난 세션이 있으면 먼저 요약·저장한다
    for old_id in db.open_sessions(user_id):
        memory.end_session(old_id, user_id)

    session_id = db.create_session(user_id)
    text, memories = memory.greeting(user_id)
    db.add_message(session_id, 0, "assistant", text)
    log.info("[Session] 시작 #%d user=%s", session_id, user_id)
    log.info("[Memory] 이전 기억 로드: K=%d %s", len(memories), [m["id"] for m in memories])
    return {
        "session_id": session_id,
        "greeting": text,
        "memories_used": [_memory_card(m) for m in memories],
    }


@app.post("/api/chat")
def chat(req: ChatRequest, user: dict = Depends(current_user)):
    session = _own_session(req.session_id, user)
    if session["ended_at"]:
        raise HTTPException(400, "이미 종료된 세션이에요. 새 상담을 시작해 주세요.")
    text = req.message.strip()
    if not text:
        raise HTTPException(400, "메시지가 비어 있어요.")
    text = text[:2000]
    user_id = session["user_id"]
    sid = req.session_id

    # 1) 개인정보 마스킹 → 원문은 저장하지도, AI에 보내지도 않는다
    masked, pii_rules = pii.mask(text)
    # 2) 위기 표현 감지 (규칙)
    crisis_words = safety.detect_crisis(text)
    # 3) 저장 + 감정 분석
    turn = db.count_user_turns(sid) + 1
    db.add_message(sid, turn, "user", masked)
    scores, method = sentiment.analyze(masked)
    crisis = bool(crisis_words) or bool(scores.get("crisis_risk"))
    # 4) 페르소나: 슬픔 또는 부정 점수가 임계값을 넘으면 공감 모드
    th = config.EMPATHY_THRESHOLD
    persona = "empathetic" if (scores["sadness"] > th or scores["negativity"] > th or crisis) else "default"
    db.add_emotion(sid, turn, scores, persona, crisis, bool(pii_rules))

    # 5) 컨텍스트 = 최근 M턴 + 세션 요약 + 상위 K 기억
    system, messages, info, memories = memory.build_context(sid, user_id, masked, persona)

    # 6) 답변 생성
    usage, error = {}, None
    if crisis:
        reply = safety.SAFETY_RESPONSE
    elif config.DEMO_MODE:
        reply = demo.reply(masked, persona, memories, turn, scores["negativity"])
        reply += "\n\n(데모 모드 답변이에요. .env에 API 키를 넣으면 실제 AI가 답해요.)"
    else:
        try:
            reply, usage = llm.chat(system, messages)
        except llm.LLMError as e:
            reply, error = "", str(e)
        if not reply and not error:
            reply = "그 이야기를 들으니 마음이 쓰여요. 조금 더 자세히 들려주실 수 있을까요?"

    if error:
        log.error("[LLM] %s", error)
    else:
        reply, _ = pii.mask(reply)
        db.add_message(sid, turn, "assistant", reply)
    refreshed = memory.maybe_refresh_summary(sid, turn)

    logs = [
        f"[Memory] 이전 기억 로드: K={info['memories']} (ids={info['memory_ids']}, scores={info['memory_scores']})",
        f"[Token] context=recent_turns({info['recent_turns']}) + session_summary({info['session_summary']}) "
        f"+ memories({info['memories']}), summary_refresh_every={config.SUMMARY_REFRESH_EVERY}, "
        f"est_input_tokens={info['est_input_tokens']}"
        + (f", actual_input_tokens={usage['input_tokens']}" if usage else ""),
        f"[Sentiment] sadness={scores['sadness']:.2f}, anger={scores['anger']:.2f}, "
        f"anxiety={scores['anxiety']:.2f}, joy={scores['joy']:.2f}, "
        f"negativity={scores['negativity']:.2f} (method={method})",
        f"[Persona] mode={persona}",
        f"[Safety] crisis_flag={str(crisis).lower()}" + (f" keywords={crisis_words}" if crisis_words else ""),
        f"[PII] masked={str(bool(pii_rules)).lower()}" + (f" ({'/'.join(pii_rules)} rules)" if pii_rules else ""),
    ]
    if refreshed:
        logs.append(f"[Memory] 세션 요약 갱신 (turn={turn})")
    for line in logs:
        log.info(line)

    if error:
        raise HTTPException(502, error)

    return {
        "turn": turn,
        "reply": reply,
        "user_message_masked": masked,
        "emotion": {k: scores[k] for k in sentiment.EMOTIONS},
        "persona": persona,
        "crisis": crisis,
        "pii_rules": pii_rules,
        "summary_refreshed": refreshed,
        "logs": logs,
    }


@app.post("/api/sessions/{session_id}/end")
def end_session(session_id: int, user: dict = Depends(current_user)):
    session = _own_session(session_id, user)
    saved = memory.end_session(session_id, session["user_id"])
    return {"session_id": session_id, "memory": saved}


@app.get("/api/sessions")
def list_sessions(user: dict = Depends(current_user)):
    return db.list_sessions(user["user_id"])


@app.get("/api/sessions/{session_id}")
def session_detail(session_id: int, user: dict = Depends(current_user)):
    session = _own_session(session_id, user)
    emotions = db.get_emotions(session_id)
    return {
        "session": session,
        "messages": db.get_messages(session_id),
        "emotions": emotions,
        "stats": sentiment.stats(emotions),
    }


@app.get("/api/memories")
def list_memories(user: dict = Depends(current_user)):
    return db.list_memories(user["user_id"])


@app.get("/api/export")
def export(user: dict = Depends(current_user)):
    """저장된 기억을 과제 예시와 같은 JSON 형태로 내보낸다."""
    uid = user["user_id"]
    return {
        "user_id": uid,
        "exported_at": datetime.now().isoformat(timespec="seconds"),
        "token_policy": {
            "recent_turns": config.RECENT_TURNS,
            "top_k_memories": config.TOP_K_MEMORIES,
            "summary_refresh_every": config.SUMMARY_REFRESH_EVERY,
        },
        "sessions": [
            {
                "date": m["date"], "session_id": m["session_id"], "summary": m["summary"],
                "sentiment_avg": m["sentiment_avg"], "key_topics": m["key_topics"],
                "notable_facts": m["notable_facts"], "key_quote": m["key_quote"],
                "emotion_trend": m["emotion_trend"], "follow_up": m["follow_up"],
                "turn_count": m["turn_count"],
            }
            for m in reversed(db.list_memories(uid))
        ],
    }


# ── 화면(정적 파일) ── API 경로 뒤에 둬야 한다 ──────────────
app.mount("/", StaticFiles(directory=config.BASE_DIR / "frontend", html=True), name="frontend")


if __name__ == "__main__":
    mode = "데모 모드 (API 키 없음)" if config.DEMO_MODE else f"AI 모드 ({config.LLM_MODEL})"
    print(f"\n  마음기록 서버 시작: {mode}")
    print(f"  브라우저에서 열기 → http://{config.HOST}:{config.PORT}\n")
    uvicorn.run(app, host=config.HOST, port=config.PORT)
