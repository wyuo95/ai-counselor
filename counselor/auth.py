"""회원가입 / 로그인 (다중 사용자).

- 비밀번호는 원문으로 저장하지 않고 scrypt로 암호화(해시)해서 저장한다.
- 로그인하면 "로그인 표(토큰)"를 만들어 브라우저에 주고, DB에는 그 표의 해시만 둔다.
- 사용자마다 user_id 가 따로 있어서 상담·기억·알림이 서로 섞이지 않는다.
"""
import hashlib
import hmac
import re
import secrets
import time
from datetime import datetime, timedelta

from . import config, db

USERNAME_RE = re.compile(r"^[A-Za-z0-9_가-힣]{2,20}$")
MIN_PASSWORD = 8
TOKEN_DAYS = 7

# 로그인 연속 실패 제한 (같은 아이디로 5번 틀리면 60초 쉬기)
_FAILS: dict[str, list[float]] = {}
MAX_FAILS, LOCK_SECONDS = 5, 60


class AuthError(Exception):
    """사용자에게 그대로 보여줄 수 있는 한국어 오류."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, salt_hex, digest_hex = stored.split("$")
        digest = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1)
    except ValueError:
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _public(user: dict) -> dict:
    return {"username": user["username"], "user_id": user["user_id"]}


def register(username: str, password: str) -> dict:
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise AuthError("아이디는 2~20자의 한글·영문·숫자·밑줄(_)만 쓸 수 있어요.")
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(f"비밀번호는 {MIN_PASSWORD}자 이상으로 만들어 주세요.")
    if db.get_user_by_name(username):
        raise AuthError("이미 사용 중인 아이디예요. 다른 아이디를 써 주세요.", 409)
    user = db.create_user(username, hash_password(password), f"u_{secrets.token_hex(6)}")
    return _public(user)


def _check_lock(username: str) -> None:
    key = username.lower()
    recent = [t for t in _FAILS.get(key, []) if time.time() - t < LOCK_SECONDS]
    _FAILS[key] = recent
    if len(recent) >= MAX_FAILS:
        raise AuthError("로그인에 여러 번 실패했어요. 1분 뒤에 다시 시도해 주세요.", 429)


def login(username: str, password: str) -> tuple[str, dict]:
    username = (username or "").strip()
    _check_lock(username)
    user = db.get_user_by_name(username)
    if not user or not verify_password(password or "", user["password_hash"]):
        _FAILS.setdefault(username.lower(), []).append(time.time())
        raise AuthError("아이디 또는 비밀번호가 맞지 않아요.", 401)
    _FAILS.pop(username.lower(), None)
    token = secrets.token_urlsafe(32)
    expires = (datetime.now() + timedelta(days=TOKEN_DAYS)).isoformat(timespec="seconds")
    db.save_token(_token_hash(token), user["user_id"], expires)
    return token, _public(user)


def user_from_token(token: str | None) -> dict | None:
    if not token:
        return None
    user = db.get_token_user(_token_hash(token))
    return _public(user) if user else None


def logout(token: str | None) -> None:
    if token:
        db.delete_token(_token_hash(token))


def ensure_demo_account() -> None:
    """샘플 계정을 만든다. 예전(로그인 기능 전)에 쌓인 상담 기록이 이 계정으로 이어진다."""
    if db.get_user_by_name(config.DEMO_USERNAME) or db.get_user_by_user_id(config.DEFAULT_USER_ID):
        return
    db.create_user(config.DEMO_USERNAME, hash_password(config.DEMO_PASSWORD), config.DEFAULT_USER_ID)
