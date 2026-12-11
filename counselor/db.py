"""SQLite 저장소.

테이블 7개
- sessions : 상담 1회차 (시작/종료 시각, 진행 중 요약)
- messages : 대화 내용 (개인정보는 가려진 상태로만 저장)
- emotions : 턴별 감정 점수
- memories : 상담이 끝난 뒤 저장되는 요약(장기 기억)
- users    : 회원 (비밀번호는 암호화해서 저장)
- auth_tokens : 로그인 표(해시로만 저장, 7일 뒤 만료)
- reminders: 알림 예약 (시간이 되면 AI가 먼저 보내는 메시지)
"""
import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS sessions (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id         TEXT NOT NULL,
    started_at      TEXT NOT NULL,
    ended_at        TEXT,
    rolling_summary TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL,
    turn        INTEGER NOT NULL,
    role        TEXT NOT NULL,          -- user | assistant
    content     TEXT NOT NULL,          -- 개인정보 마스킹된 텍스트
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS emotions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    session_id  INTEGER NOT NULL,
    turn        INTEGER NOT NULL,
    sadness     REAL, anger REAL, anxiety REAL, joy REAL, negativity REAL,
    persona     TEXT,
    crisis      INTEGER DEFAULT 0,
    pii_masked  INTEGER DEFAULT 0,
    created_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS memories (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id        TEXT NOT NULL,
    session_id     INTEGER NOT NULL,
    date           TEXT NOT NULL,
    summary        TEXT NOT NULL,
    key_topics     TEXT NOT NULL,       -- JSON 리스트
    notable_facts  TEXT NOT NULL,       -- JSON 리스트
    sentiment_avg  TEXT NOT NULL,       -- JSON 객체
    turn_count     INTEGER DEFAULT 0,
    created_at     TEXT NOT NULL,
    emotion_trend  TEXT DEFAULT '',     -- JSON: 가장 큰 감정, 시작→끝 변화
    key_quote      TEXT DEFAULT '',     -- 사용자가 한 핵심 한마디 (마스킹됨)
    follow_up      TEXT DEFAULT ''      -- 다음 상담에서 이어서 물어볼 질문
);
CREATE TABLE IF NOT EXISTS users (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    username       TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash  TEXT NOT NULL,       -- 비밀번호 원문이 아니라 암호화(해시)한 값
    user_id        TEXT NOT NULL UNIQUE, -- sessions/memories 가 가리키는 사용자 번호표
    created_at     TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_tokens (
    token_hash  TEXT PRIMARY KEY,       -- 로그인 표(토큰)의 해시. 원문은 사용자 브라우저에만 있다
    user_id     TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    expires_at  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS reminders (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     TEXT NOT NULL,
    due_at      TEXT NOT NULL,          -- 알림 시각 (서버 현지 시간, YYYY-MM-DDTHH:MM:SS)
    note        TEXT DEFAULT '',        -- 사용자가 남긴 메모 (개인정보 마스킹됨)
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending | sent | cancelled
    message     TEXT DEFAULT '',        -- 시간이 되어 AI가 먼저 보낸 메시지
    seen        INTEGER DEFAULT 0,      -- 사용자가 화면에서 확인했는지
    created_at  TEXT NOT NULL,
    sent_at     TEXT
);
"""

# 예전 버전 DB에 없는 칸을 추가한다 (기존 데이터는 그대로 유지)
MEMORY_EXTRA_COLUMNS = {"emotion_trend": "TEXT DEFAULT ''", "key_quote": "TEXT DEFAULT ''",
                        "follow_up": "TEXT DEFAULT ''", "edited_at": "TEXT DEFAULT ''"}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


@contextmanager
def connect():
    config.STORAGE_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(config.STORAGE_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)
        existing = {r["name"] for r in conn.execute("PRAGMA table_info(memories)")}
        for name, kind in MEMORY_EXTRA_COLUMNS.items():
            if name not in existing:
                conn.execute(f"ALTER TABLE memories ADD COLUMN {name} {kind}")


# ── 세션 ──────────────────────────────────────────────
def create_session(user_id: str) -> int:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO sessions (user_id, started_at) VALUES (?, ?)", (user_id, now())
        )
        return cur.lastrowid


def get_session(session_id: int):
    with connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE id = ?", (session_id,)).fetchone()
        return dict(row) if row else None


def open_sessions(user_id: str) -> list[int]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT id FROM sessions WHERE user_id = ? AND ended_at IS NULL", (user_id,)
        ).fetchall()
        return [r["id"] for r in rows]


def close_session(session_id: int) -> None:
    with connect() as conn:
        conn.execute("UPDATE sessions SET ended_at = ? WHERE id = ?", (now(), session_id))


def set_rolling_summary(session_id: int, text: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE sessions SET rolling_summary = ? WHERE id = ?", (text, session_id))


def list_sessions(user_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            """SELECT s.*, (SELECT COUNT(*) FROM messages m
                            WHERE m.session_id = s.id AND m.role = 'user') AS turn_count
               FROM sessions s WHERE user_id = ? ORDER BY id DESC""",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


# ── 메시지 ────────────────────────────────────────────
def add_message(session_id: int, turn: int, role: str, content: str) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO messages (session_id, turn, role, content, created_at) VALUES (?,?,?,?,?)",
            (session_id, turn, role, content, now()),
        )


def get_messages(session_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY id", (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]


def count_user_turns(session_id: int) -> int:
    with connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM messages WHERE session_id = ? AND role = 'user'", (session_id,)
        ).fetchone()[0]


# ── 감정 ──────────────────────────────────────────────
def add_emotion(session_id: int, turn: int, scores: dict, persona: str, crisis: bool, pii: bool):
    with connect() as conn:
        conn.execute(
            """INSERT INTO emotions (session_id, turn, sadness, anger, anxiety, joy, negativity,
                                     persona, crisis, pii_masked, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (session_id, turn, scores["sadness"], scores["anger"], scores["anxiety"],
             scores["joy"], scores["negativity"], persona, int(crisis), int(pii), now()),
        )


def get_emotions(session_id: int) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM emotions WHERE session_id = ? ORDER BY turn", (session_id,)
        ).fetchall()
        return [dict(r) for r in rows]


# ── 장기 기억 ──────────────────────────────────────────
def add_memory(user_id: str, session_id: int, summary: str, key_topics: list,
               notable_facts: list, sentiment_avg: dict, turn_count: int,
               emotion_trend: dict | None = None, key_quote: str = "",
               follow_up: str = "", date: str | None = None) -> None:
    with connect() as conn:
        conn.execute(
            """INSERT INTO memories (user_id, session_id, date, summary, key_topics,
                                     notable_facts, sentiment_avg, turn_count, created_at,
                                     emotion_trend, key_quote, follow_up)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (user_id, session_id, date or datetime.now().strftime("%Y-%m-%d"), summary,
             json.dumps(key_topics, ensure_ascii=False),
             json.dumps(notable_facts, ensure_ascii=False),
             json.dumps(sentiment_avg, ensure_ascii=False), turn_count, now(),
             json.dumps(emotion_trend or {}, ensure_ascii=False), key_quote, follow_up),
        )


def update_memory(memory_id: int, **fields) -> None:
    """기억의 일부 칸만 고친다 (리스트/딕셔너리는 JSON으로 저장)."""
    allowed = {"summary", "key_topics", "notable_facts", "emotion_trend", "key_quote", "follow_up",
               "edited_at"}
    sets, values = [], []
    for key, value in fields.items():
        if key not in allowed:
            continue
        sets.append(f"{key} = ?")
        values.append(json.dumps(value, ensure_ascii=False) if isinstance(value, (list, dict)) else value)
    if sets:
        with connect() as conn:
            conn.execute(f"UPDATE memories SET {', '.join(sets)} WHERE id = ?", (*values, memory_id))


def _memory_row(row) -> dict:
    d = dict(row)
    for key in ("key_topics", "notable_facts", "sentiment_avg"):
        d[key] = json.loads(d[key])
    d["emotion_trend"] = json.loads(d.get("emotion_trend") or "{}")
    d["key_quote"] = d.get("key_quote") or ""
    d["follow_up"] = d.get("follow_up") or ""
    d["edited_at"] = d.get("edited_at") or ""
    return d


def all_memories() -> list[dict]:
    with connect() as conn:
        return [_memory_row(r) for r in conn.execute("SELECT * FROM memories ORDER BY id")]


def list_memories(user_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM memories WHERE user_id = ? ORDER BY id DESC", (user_id,)
        ).fetchall()
        return [_memory_row(r) for r in rows]


def get_memory(memory_id: int, user_id: str):
    """내 기억만 돌려준다 (남의 기억 번호를 넣어도 None)."""
    with connect() as conn:
        row = conn.execute(
            "SELECT * FROM memories WHERE id = ? AND user_id = ?", (memory_id, user_id)
        ).fetchone()
        return _memory_row(row) if row else None


def delete_memory(memory_id: int, user_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute("DELETE FROM memories WHERE id = ? AND user_id = ?", (memory_id, user_id))
        return cur.rowcount > 0


# ── 사용자 / 로그인 ─────────────────────────────────────
def create_user(username: str, password_hash: str, user_id: str) -> dict:
    with connect() as conn:
        conn.execute(
            "INSERT INTO users (username, password_hash, user_id, created_at) VALUES (?,?,?,?)",
            (username, password_hash, user_id, now()),
        )
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row)


def get_user_by_name(username: str):
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE username = ?", (username,)).fetchone()
        return dict(row) if row else None


def get_user_by_user_id(user_id: str):
    with connect() as conn:
        row = conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
        return dict(row) if row else None


def save_token(token_hash: str, user_id: str, expires_at: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM auth_tokens WHERE expires_at < ?", (now(),))  # 지난 표는 정리
        conn.execute(
            "INSERT INTO auth_tokens (token_hash, user_id, created_at, expires_at) VALUES (?,?,?,?)",
            (token_hash, user_id, now(), expires_at),
        )


def get_token_user(token_hash: str):
    """유효한(만료 안 된) 로그인 표라면 사용자 정보를 돌려준다."""
    with connect() as conn:
        row = conn.execute(
            """SELECT u.* FROM auth_tokens t JOIN users u ON u.user_id = t.user_id
               WHERE t.token_hash = ? AND t.expires_at > ?""",
            (token_hash, now()),
        ).fetchone()
        return dict(row) if row else None


def delete_token(token_hash: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM auth_tokens WHERE token_hash = ?", (token_hash,))


# ── 알림 예약 ───────────────────────────────────────────
def add_reminder(user_id: str, due_at: str, note: str) -> dict:
    with connect() as conn:
        cur = conn.execute(
            "INSERT INTO reminders (user_id, due_at, note, created_at) VALUES (?,?,?,?)",
            (user_id, due_at, note, now()),
        )
        return dict(conn.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone())


def list_reminders(user_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM reminders WHERE user_id = ? AND status != 'cancelled' ORDER BY due_at DESC LIMIT 50",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def count_pending_reminders(user_id: str) -> int:
    with connect() as conn:
        return conn.execute(
            "SELECT COUNT(*) FROM reminders WHERE user_id = ? AND status = 'pending'", (user_id,)
        ).fetchone()[0]


def due_reminders() -> list[dict]:
    """시간이 된(또는 지난) 아직 안 보낸 알림 — 모든 사용자 것."""
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM reminders WHERE status = 'pending' AND due_at <= ? ORDER BY due_at", (now(),)
        ).fetchall()
        return [dict(r) for r in rows]


def mark_reminder_sent(reminder_id: int, message: str) -> None:
    with connect() as conn:
        conn.execute(
            "UPDATE reminders SET status = 'sent', message = ?, sent_at = ? WHERE id = ? AND status = 'pending'",
            (message, now(), reminder_id),
        )


def cancel_reminder(reminder_id: int, user_id: str) -> bool:
    with connect() as conn:
        cur = conn.execute(
            "UPDATE reminders SET status = 'cancelled' WHERE id = ? AND user_id = ? AND status = 'pending'",
            (reminder_id, user_id),
        )
        return cur.rowcount > 0


def unseen_reminders(user_id: str) -> list[dict]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM reminders WHERE user_id = ? AND status = 'sent' AND seen = 0 ORDER BY sent_at",
            (user_id,),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_reminder_seen(reminder_id: int, user_id: str) -> None:
    with connect() as conn:
        conn.execute("UPDATE reminders SET seen = 1 WHERE id = ? AND user_id = ?", (reminder_id, user_id))
