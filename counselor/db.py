"""SQLite 저장소.

테이블 4개
- sessions : 상담 1회차 (시작/종료 시각, 진행 중 요약)
- messages : 대화 내용 (개인정보는 가려진 상태로만 저장)
- emotions : 턴별 감정 점수
- memories : 상담이 끝난 뒤 저장되는 요약(장기 기억)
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
"""

# 예전 버전 DB에 없는 칸을 추가한다 (기존 데이터는 그대로 유지)
MEMORY_EXTRA_COLUMNS = {"emotion_trend": "TEXT DEFAULT ''", "key_quote": "TEXT DEFAULT ''",
                        "follow_up": "TEXT DEFAULT ''"}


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
    allowed = {"summary", "key_topics", "notable_facts", "emotion_trend", "key_quote", "follow_up"}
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
