"""AI 카운슬러 '마음기록' 서버.

실행: python app.py  →  브라우저에서 http://127.0.0.1:8000
화면(frontend 폴더)과 API를 한 서버(한 주소)에서 함께 제공한다.
"""
import asyncio
import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import uvicorn
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from counselor import auth, config, db, demo, llm, memory, pii, reminders, safety, sentiment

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

@asynccontextmanager
async def lifespan(_app: FastAPI):
    """서버가 켜져 있는 동안 '시간이 된 알림'을 확인하는 감시 루프를 함께 돌린다."""
    watcher = asyncio.create_task(reminders.run_scheduler())
    yield
    watcher.cancel()


app = FastAPI(title="AI 카운슬러 마음기록", lifespan=lifespan)
db.init_db()
auth.ensure_demo_account()
memory.backfill_memories()


class ChatRequest(BaseModel):
    session_id: int
    message: str


class MemoryEdit(BaseModel):
    """고칠 칸만 보내면 된다 (안 보낸 칸은 그대로)."""
    summary: str | None = None
    key_topics: list[str] | None = None
    notable_facts: list[str] | None = None
    key_quote: str | None = None
    follow_up: str | None = None


class ReminderRequest(BaseModel):
    due_at: str          # "2026-12-12T20:00" (브라우저 시간 = 서버 시간)
    note: str = ""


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
def _reminder_from_chat(user_id: str, masked: str, parsed: tuple) -> tuple[str, dict | None]:
    """채팅 속 알림 요청을 예약하고, 사용자에게 보여줄 확인 문장을 만든다."""
    kind, due = parsed
    if kind == "past":
        return ("그 시간은 이미 지나 버렸어요. 앞으로의 시간으로 다시 알려 주세요. "
                "예: '내일 저녁 8시에 다시 알려줘', '30분 뒤에 알려줘'"), None
    if db.count_pending_reminders(user_id) >= config.MAX_PENDING_REMINDERS:
        return f"예약해 둔 알림이 이미 {config.MAX_PENDING_REMINDERS}개예요. 오른쪽 '알림 예약'에서 몇 개를 취소한 뒤 다시 말씀해 주세요.", None
    if due > datetime.now() + timedelta(days=60):
        return "알림은 60일 안에서만 예약할 수 있어요.", None
    row = db.add_reminder(user_id, due.isoformat(timespec="seconds"), masked[:100])
    log.info("[Reminder] 채팅으로 알림 #%d 예약 due=%s", row["id"], row["due_at"])
    return (f"⏰ 알겠어요. {reminders.describe(due)}에 제가 먼저 말을 걸게요. "
            "서버(이 프로그램)가 켜져 있고 이 화면이 열려 있으면 바로 알려 드려요. "
            "오른쪽 '알림 예약'에서 확인하거나 취소할 수 있어요."), row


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
    # 2-b) "내일 저녁 8시에 다시 알려줘" 같은 알림 요청 감지 (위기 상황이면 알림보다 안전 응답이 먼저)
    reminder_req = None if crisis_words else reminders.parse_request(masked, datetime.now())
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
    usage, error, reminder = {}, None, None
    if crisis:
        reply = safety.SAFETY_RESPONSE
    elif reminder_req:
        reply, reminder = _reminder_from_chat(user_id, masked, reminder_req)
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
        "reminder": reminder,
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


def _memory_haystack(m: dict) -> str:
    """검색 대상 글자를 한 줄로 합친다."""
    parts = [m["date"], m["summary"], m["key_quote"], m["follow_up"],
             " ".join(m["key_topics"]), " ".join(m["notable_facts"]),
             (m.get("emotion_trend") or {}).get("text", "")]
    return " ".join(parts).lower()


# ── 알림 예약 ────────────────────────────────────────────
@app.post("/api/reminders")
def create_reminder(req: ReminderRequest, user: dict = Depends(current_user)):
    try:
        due = datetime.fromisoformat(req.due_at)
    except ValueError:
        raise HTTPException(400, "알림 시각 형식이 올바르지 않아요.")
    if due.tzinfo is not None:
        due = due.astimezone().replace(tzinfo=None)
    due = due.replace(second=0, microsecond=0)
    if due <= datetime.now():
        raise HTTPException(400, "지나간 시각에는 예약할 수 없어요. 앞으로의 시각을 골라 주세요.")
    if due > datetime.now() + timedelta(days=60):
        raise HTTPException(400, "알림은 60일 안에서만 예약할 수 있어요.")
    if db.count_pending_reminders(user["user_id"]) >= config.MAX_PENDING_REMINDERS:
        raise HTTPException(400, f"예약해 둔 알림이 이미 {config.MAX_PENDING_REMINDERS}개예요. 몇 개를 취소해 주세요.")
    note = pii.mask(req.note.strip())[0][:100]  # 메모에도 개인정보 마스킹
    row = db.add_reminder(user["user_id"], due.isoformat(timespec="seconds"), note)
    log.info("[Reminder] 알림 #%d 예약 user=%s due=%s", row["id"], user["user_id"], row["due_at"])
    return row


@app.get("/api/reminders")
def list_reminders(user: dict = Depends(current_user)):
    return db.list_reminders(user["user_id"])


@app.get("/api/reminders/inbox")
def reminder_inbox(user: dict = Depends(current_user)):
    """시간이 되어 도착했지만 아직 화면에서 확인하지 않은 알림."""
    return db.unseen_reminders(user["user_id"])


@app.post("/api/reminders/{reminder_id}/seen")
def reminder_seen(reminder_id: int, user: dict = Depends(current_user)):
    db.mark_reminder_seen(reminder_id, user["user_id"])
    return {"ok": True}


@app.delete("/api/reminders/{reminder_id}")
def cancel_reminder(reminder_id: int, user: dict = Depends(current_user)):
    if not db.cancel_reminder(reminder_id, user["user_id"]):
        raise HTTPException(404, "취소할 수 있는 알림이 없어요. (이미 도착했거나 없는 알림)")
    log.info("[Reminder] 알림 #%d 취소", reminder_id)
    return {"ok": True}


@app.get("/api/memories")
def list_memories(q: str | None = None, user: dict = Depends(current_user)):
    """내 기억 목록. q 에 키워드를 넣으면 요약·주제·사실·한마디 등에서 찾는다 (띄어쓰기로 나눈 단어가 모두 들어 있어야 함)."""
    memories = db.list_memories(user["user_id"])
    terms = (q or "").lower().split()
    if terms:
        memories = [m for m in memories if all(t in _memory_haystack(m) for t in terms)]
    return memories


def _clean_text(value: str, limit: int, rules: set) -> str:
    masked, applied = pii.mask(value.strip())
    rules.update(applied)
    return masked[:limit].strip()


def _clean_list(values: list[str], max_items: int, limit: int, rules: set) -> list[str]:
    cleaned = [_clean_text(v, limit, rules) for v in values]
    return [v for v in cleaned if v][:max_items]


@app.patch("/api/memories/{memory_id}")
def edit_memory(memory_id: int, req: MemoryEdit, user: dict = Depends(current_user)):
    """잘못 저장된 기억을 고친다. 고친 글에도 개인정보 마스킹을 똑같이 적용한다."""
    memory_row = db.get_memory(memory_id, user["user_id"])
    if not memory_row:
        raise HTTPException(404, "기억을 찾을 수 없어요.")
    rules: set = set()
    fields: dict = {}
    if req.summary is not None:
        summary = _clean_text(req.summary, 600, rules)
        if not summary:
            raise HTTPException(400, "요약은 비워 둘 수 없어요.")
        fields["summary"] = summary
    if req.key_topics is not None:
        fields["key_topics"] = _clean_list(req.key_topics, 10, 30, rules)
    if req.notable_facts is not None:
        fields["notable_facts"] = _clean_list(req.notable_facts, 10, 120, rules)
    if req.key_quote is not None:
        fields["key_quote"] = _clean_text(req.key_quote, 200, rules)
    if req.follow_up is not None:
        fields["follow_up"] = _clean_text(req.follow_up, 200, rules)
    if not fields:
        raise HTTPException(400, "고칠 내용이 없어요.")
    fields["edited_at"] = db.now()
    db.update_memory(memory_id, **fields)
    log.info("[Memory] 기억 #%d 수정: %s%s", memory_id, "/".join(k for k in fields if k != "edited_at"),
             f" (PII {'/'.join(sorted(rules))} 가림)" if rules else "")
    return {"memory": db.get_memory(memory_id, user["user_id"]), "pii_rules": sorted(rules)}


@app.delete("/api/memories/{memory_id}")
def delete_memory(memory_id: int, user: dict = Depends(current_user)):
    if not db.delete_memory(memory_id, user["user_id"]):
        raise HTTPException(404, "기억을 찾을 수 없어요.")
    log.info("[Memory] 기억 #%d 삭제", memory_id)
    return {"ok": True}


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
