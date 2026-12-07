"""개인정보(PII) 마스킹.

저장하거나 AI에게 보내기 전에 민감 정보를 가린다. 규칙 5개:
카드번호, 주민등록번호, 전화번호, 이메일, 주소
"""
import re

# (규칙 이름, 정규식, 바꿀 글자) — 순서가 중요하다(긴 숫자 패턴부터)
RULES = [
    # 숫자 앞뒤 경계는 (?<!\d) (?!\d) 로 판단한다 ("5678이고"처럼 한글이 바로 붙어도 잡히게)
    ("card", re.compile(r"(?<!\d)\d{4}[- ]\d{4}[- ]\d{4}[- ]\d{4}(?!\d)"), "[카드번호]"),
    ("rrn", re.compile(r"(?<!\d)\d{6}[- ]?[1-4]\d{6}(?!\d)"), "[주민번호]"),
    ("phone", re.compile(r"(?<!\d)(01[016789]|0\d{1,2})[- .]?\d{3,4}[- .]?\d{4}(?!\d)"), "[전화번호]"),
    ("email", re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), "[이메일]"),
    # 도로명 주소(예: 테헤란로 123, 중앙로12번길 3) / 아파트 동·호수(예: 101동 1203호)
    ("address", re.compile(
        r"[가-힣]{2,}(?:대로|로|길)\s?\d{1,4}(?:번길\s?\d{1,4})?(?:-\d{1,4})?"
        r"|\d{1,4}동\s?\d{1,4}호"), "[주소]"),
]


def mask(text: str) -> tuple[str, list[str]]:
    """민감 정보를 가린 텍스트와, 적용된 규칙 이름 목록을 돌려준다."""
    applied = []
    for name, pattern, replacement in RULES:
        text, count = pattern.subn(replacement, text)
        if count:
            applied.append(name)
    return text, applied
