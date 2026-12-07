"""설정값 모음.

모든 숫자 규칙(최근 몇 턴, 기억 몇 개, 몇 턴마다 요약 등)을 한곳에 모아 두었다.
값은 .env 파일에서 바꿀 수 있고, 없으면 아래 기본값을 쓴다.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# 프로젝트 최상위 폴더 (app.py가 있는 곳)
BASE_DIR = Path(__file__).resolve().parent.parent

# .env 파일을 읽어서 환경 변수로 등록한다 (API 키가 코드에 노출되지 않게)
load_dotenv(BASE_DIR / ".env")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


# ── AI 연결 ─────────────────────────────────────────────
# 과제 예시 이름(LLM_API_KEY)과 Anthropic 기본 이름(ANTHROPIC_API_KEY) 둘 다 받는다.
API_KEY = (os.getenv("LLM_API_KEY") or os.getenv("ANTHROPIC_API_KEY") or "").strip()
LLM_MODEL = os.getenv("LLM_MODEL", "claude-opus-5-5")
LLM_EFFORT = os.getenv("LLM_EFFORT", "low")  # low | medium | high

# 키가 없거나 DEMO_MODE=true 이면, AI 없이 규칙으로만 동작하는 데모 모드
DEMO_MODE = os.getenv("DEMO_MODE", "").lower() in ("1", "true", "yes") or not API_KEY

# ── 저장 위치 ──────────────────────────────────────────
STORAGE_PATH = Path(os.getenv("STORAGE_PATH") or BASE_DIR / "data" / "counselor.db")
if not STORAGE_PATH.is_absolute():  # 상대 경로면 프로젝트 폴더 기준으로
    STORAGE_PATH = BASE_DIR / STORAGE_PATH

# ── 서버 ──────────────────────────────────────────────
HOST = os.getenv("HOST", "127.0.0.1")
PORT = _int("PORT", 8000)

# ── 사용자 (다중 사용자는 보너스 과제라 기본 1명) ─────────────
DEFAULT_USER_ID = os.getenv("DEFAULT_USER_ID", "user_001")

# ── 토큰(기억) 정책 ────────────────────────────────────
RECENT_TURNS = _int("RECENT_TURNS", 12)            # M: 단기 기억으로 넣을 최근 턴 수
TOP_K_MEMORIES = _int("TOP_K_MEMORIES", 5)         # K: 장기 기억으로 넣을 과거 요약 수
SUMMARY_REFRESH_EVERY = _int("SUMMARY_REFRESH_EVERY", 10)  # N: 몇 턴마다 요약 갱신
MAX_MEMORY_CHARS = _int("MAX_MEMORY_CHARS", 400)   # 기억 1개당 최대 글자 수 (컨텍스트 상한)

# ── 감정/페르소나 ──────────────────────────────────────
EMPATHY_THRESHOLD = _float("EMPATHY_THRESHOLD", 0.7)  # 이 값을 넘으면 공감 모드
