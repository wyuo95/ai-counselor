"""알림 스케줄링: 사용자가 정한 시각에 AI가 먼저 말을 거는 기능.

세 부분으로 되어 있다.
1) parse_request  : "내일 저녁 8시에 다시 알려줘" 같은 말에서 시각을 읽어 낸다.
2) build_message  : 시간이 되었을 때 보낼 메시지를 만든다 (지난 상담 기억 활용).
3) run_scheduler  : 서버가 켜져 있는 동안 몇 초마다 "시간이 된 알림이 있나?" 확인하고 보낸다.
"""
import asyncio
import logging
import re
from datetime import datetime, timedelta

from . import config, db, llm, pii

log = logging.getLogger("counselor")

# ── 1) 말에서 시각 읽기 ───────────────────────────────────
# "알림 요청"으로 볼 단서. 시각만 있고 이 말이 없으면 평범한 이야기로 본다
# (예: "내일 8시에 면접이 있어요" 는 알림 요청이 아님)
TRIGGER = re.compile(
    r"알림|리마인|(?:에|쯤|뒤에|후에|때)\s*(?:다시\s*)?알려|다시\s*(?:말|연락|물어|얘기|이야기)|"
    r"말\s*걸어|먼저\s*(?:말|연락)|연락\s*(?:해|줘|주)|깨워"
)
NUM_WORDS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6, "일곱": 7, "여덟": 8, "아홉": 9, "열": 10}
DAY_WORDS = {"오늘": 0, "내일모레": 2, "모레": 2, "내일": 1, "글피": 3}
PERIOD_AM = ("오전", "아침", "새벽")
PERIOD_PM = ("오후", "저녁", "밤", "낮", "점심")

REL = re.compile(r"(\d{1,3}|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열)\s*(분|시간|일)\s*(?:뒤|후)")
MD = re.compile(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일")
TIME = re.compile(
    r"(?:(오전|오후|아침|저녁|밤|낮|점심|새벽)\s*)?"
    r"(?:(\d{1,2})\s*시\s*(?:(\d{1,2})\s*분|(반))?|(\d{1,2}):(\d{2}))"
)


def _num(word: str) -> int:
    return int(word) if word.isdigit() else NUM_WORDS[word]


def _hour24(hour: int, period: str | None) -> int:
    if period in PERIOD_AM:
        return 0 if hour == 12 else hour
    if period in PERIOD_PM:
        if period == "밤" and hour == 12:
            return 0  # 밤 12시 = 자정
        return hour if hour >= 12 else hour + 12
    return hour


def parse_request(text: str, now: datetime):
    """알림 요청이면 ("ok", 시각) 또는 ("past", 시각)을 돌려준다. 아니면 None."""
    if not TRIGGER.search(text):
        return None

    rel = REL.search(text)
    if rel:  # "30분 뒤", "한 시간 뒤", "2일 뒤"
        n, unit = _num(rel.group(1)), rel.group(2)
        delta = {"분": timedelta(minutes=n), "시간": timedelta(hours=n), "일": timedelta(days=n)}[unit]
        return ("ok", (now + delta).replace(second=0, microsecond=0))

    m = TIME.search(text)
    if not m:
        return None
    period = m.group(1)
    if m.group(5):  # 20:30 형태
        hour, minute = int(m.group(5)), int(m.group(6))
    else:
        hour = int(m.group(2))
        minute = 30 if m.group(4) else int(m.group(3) or 0)
        if hour <= 12 and not period:
            # 오전/오후를 안 말했으면: 1~6시는 오후, 7~11시는 오전, 12시는 낮으로 본다 (확인 문장에 적어 줌)
            period = "오후" if hour <= 6 or hour == 12 else "오전"
        hour = _hour24(hour, period)
    if hour > 23 or minute > 59:
        return None

    base = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    md = MD.search(text)
    day_word = next((w for w in DAY_WORDS if w in text), None)  # '내일모레'가 '내일'보다 먼저 검사됨
    if md:
        month, day = int(md.group(1)), int(md.group(2))
        year = now.year
        try:
            due = base.replace(year=year, month=month, day=day)
            if due < now - timedelta(days=1):
                due = due.replace(year=year + 1)
        except ValueError:
            return None
    elif day_word:
        due = base + timedelta(days=DAY_WORDS[day_word])
    else:
        due = base if base > now else base + timedelta(days=1)  # 날짜를 안 말하면 가장 가까운 앞날
    return ("ok", due) if due > now else ("past", due)


def describe(due: datetime) -> str:
    """'12월 12일 오후 8시 30분' 처럼 사람이 읽는 글로."""
    ampm = "오전" if due.hour < 12 else "오후"
    h12 = due.hour % 12 or 12
    minute = f" {due.minute}분" if due.minute else ""
    return f"{due.month}월 {due.day}일 {ampm} {h12}시{minute}"


# ── 2) 시간이 됐을 때 보낼 메시지 ─────────────────────────────
REMINDER_SYSTEM = """너는 AI 카운슬러 '마음기록'이다. 사용자가 예약해 둔 시간이 되어, 네가 먼저 말을 거는 짧은 메시지를 쓴다.
- 2~3문장, 따뜻한 존댓말, 한국어.
- 사용자가 남긴 메모가 있으면 자연스럽게 언급한다.
- 지난 상담 기억이 있으면 그때 한 말이나 이어서 물어볼 것을 짚어 안부를 묻는다.
- 진단·약속·과한 위로는 하지 않는다. 마지막에 편할 때 '새 상담 시작'을 눌러 이야기해 달라고 권한다."""


def _demo_message(note: str, memory: dict | None) -> str:
    parts = ["⏰ 예약해 주신 시간이에요. 먼저 말을 걸어 봐요."]
    if note:
        parts.append(f"남겨 두신 메모: “{note}”")
    if memory and memory.get("follow_up"):
        parts.append(f"지난번 이야기가 마음에 남아서요. {memory['follow_up']}")
    elif memory and memory.get("key_quote"):
        parts.append(f"지난번에 “{memory['key_quote']}”라고 하셨죠. 요즘은 좀 어떠세요?")
    else:
        parts.append("요즘 마음은 좀 어떠세요?")
    parts.append("편할 때 '새 상담 시작'을 눌러 이어서 이야기해 주세요.")
    return "\n".join(parts)


def build_message(user_id: str, note: str) -> str:
    from . import memory  # 순환 import를 피하려고 여기서 불러온다

    memories = db.list_memories(user_id)
    latest = memories[0] if memories else None
    text = ""
    if not config.DEMO_MODE:
        content = f"[사용자 메모] {note or '(없음)'}\n\n[지난 상담 기억 (최신순)]\n"
        content += memory._format_memories(memories[:3]) if memories else "(아직 없음)"
        try:
            text, _ = llm.chat(REMINDER_SYSTEM, [{"role": "user", "content": content}])
        except llm.LLMError as e:
            log.warning("[Reminder] AI 메시지 실패, 기본 문구 사용: %s", e)
    if not text:
        text = _demo_message(note, latest)
    return pii.mask(text)[0]


# ── 3) 시간이 되면 보내는 감시 루프 ────────────────────────────
def tick() -> int:
    """시간이 된 알림을 모두 보낸다. 보낸 개수를 돌려준다."""
    sent = 0
    for r in db.due_reminders():
        try:
            message = build_message(r["user_id"], r["note"])
            late = datetime.now() - datetime.fromisoformat(r["due_at"]) > timedelta(minutes=10)
            if late:
                message = f"(예약 시각 {describe(datetime.fromisoformat(r['due_at']))}에 서버가 꺼져 있어 지금 전해요)\n" + message
            db.mark_reminder_sent(r["id"], message)
            log.info("[Reminder] 알림 #%d 전송 user=%s due=%s%s", r["id"], r["user_id"], r["due_at"],
                     " (늦은 전송)" if late else "")
            sent += 1
        except Exception:  # 알림 하나가 실패해도 감시 루프는 계속 돈다
            log.exception("[Reminder] 알림 #%s 전송 실패", r.get("id"))
    return sent


async def run_scheduler() -> None:
    log.info("[Reminder] 알림 감시 시작 (%d초마다 확인)", config.REMINDER_CHECK_SECONDS)
    while True:
        await asyncio.sleep(config.REMINDER_CHECK_SECONDS)
        try:
            await asyncio.to_thread(tick)
        except Exception:
            log.exception("[Reminder] 감시 루프 오류")
