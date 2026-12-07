"""Claude API 연결.

- API 키는 .env 에서만 읽는다 (코드에 직접 쓰지 않음)
- 정책상 답변이 거절되면 다른 모델로 이어서 답하도록 서버 측 fallback 을 켠다
"""
import json
import logging

import anthropic

from . import config

log = logging.getLogger("counselor")

_client = None


class LLMError(Exception):
    """사용자에게 보여줄 수 있는 쉬운 에러 메시지를 담는다."""


def _get_client() -> anthropic.Anthropic:
    global _client
    if _client is None:
        _client = anthropic.Anthropic(api_key=config.API_KEY, timeout=120.0)
    return _client


def _create(**kwargs):
    client = _get_client()
    try:
        try:
            # 정책상 거절(refusal)되면 서버가 다른 모델로 자동으로 이어서 답한다
            return client.beta.messages.create(
                betas=["server-side-fallback-2026-07-01"], fallbacks="default", **kwargs
            )
        except anthropic.BadRequestError as e:
            log.warning("[LLM] fallback 옵션 없이 다시 요청: %s", e.message)
            return client.messages.create(**kwargs)
    except anthropic.AuthenticationError:
        raise LLMError("API 키가 올바르지 않아요. .env 파일의 LLM_API_KEY 값을 확인해 주세요.")
    except anthropic.PermissionDeniedError:
        raise LLMError("이 API 키로는 해당 모델을 쓸 수 없어요. 키 권한이나 LLM_MODEL 값을 확인해 주세요.")
    except anthropic.NotFoundError:
        raise LLMError(f"모델 이름({config.LLM_MODEL})을 찾을 수 없어요. .env의 LLM_MODEL 값을 확인해 주세요.")
    except anthropic.RateLimitError:
        raise LLMError("요청이 너무 많거나 크레딧이 부족해요. 잠시 후 다시 시도해 주세요.")
    except anthropic.APIConnectionError:
        raise LLMError("AI 서버에 연결할 수 없어요. 인터넷 연결을 확인해 주세요.")
    except anthropic.APIStatusError as e:
        raise LLMError(f"AI 서버 오류가 발생했어요 ({e.status_code}). 잠시 후 다시 시도해 주세요.")


def _text_of(response) -> str:
    return "".join(b.text for b in response.content if b.type == "text").strip()


def chat(system: str, messages: list[dict]) -> tuple[str, dict]:
    """상담 답변 생성. (답변 텍스트, 토큰 사용량)을 돌려준다."""
    response = _create(
        model=config.LLM_MODEL,
        max_tokens=16000,
        system=system,
        messages=messages,
        output_config={"effort": config.LLM_EFFORT},
    )
    usage = {"input_tokens": response.usage.input_tokens,
             "output_tokens": response.usage.output_tokens}
    if response.stop_reason == "refusal":
        return "", usage
    return _text_of(response), usage


def json_call(system: str, user_text: str, schema: dict) -> dict:
    """정해진 JSON 형식(schema)으로만 답하게 한다. 감정 분석·요약에 사용."""
    response = _create(
        model=config.LLM_MODEL,
        max_tokens=16000,
        system=system,
        messages=[{"role": "user", "content": user_text}],
        output_config={"effort": "low", "format": {"type": "json_schema", "schema": schema}},
    )
    if response.stop_reason == "refusal":
        raise LLMError("AI가 이 요청을 처리하지 않았어요.")
    return json.loads(_text_of(response))
