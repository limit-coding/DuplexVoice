"""DeepSeek Chat Completions streaming for the voice conversation."""

import json
from collections.abc import AsyncIterator

import httpx

MODEL = "deepseek-flash"
_URL = "https://api.deepseek.com/chat/completions"
_PROMPT = (
    "你正在和用户进行实时语音对话。默认用自然的中文口语回答，先说重点，"
    "通常一两句就好。按需展开，使用简短、适合朗读的句子，不用 Markdown 或表情符号。"
)


class CloudError(RuntimeError):
    """Safe to display without exposing credentials, transcripts or response bodies."""


def _content(data: str) -> str:
    try:
        event = json.loads(data)
        if "error" in event:
            raise CloudError("DeepSeek 在生成回复时出错。")
        choices = event["choices"]
        if choices == []:
            return ""
        choice = choices[0]
        if choice.get("finish_reason") not in (None, "stop"):
            raise CloudError("DeepSeek 未能完整生成回复。")
        content = choice["delta"].get("content")
        if content is None:
            return ""
        if isinstance(content, str):
            return content
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        pass
    raise CloudError("无法解析 DeepSeek 的流式回复。")


async def stream_reply(api_key: str, messages: list[dict]) -> AsyncIterator[str]:
    """Yield only speakable content. Cancellation closes the in-flight HTTP stream."""
    key = api_key.strip()
    if not key or not key.isascii() or not key.isprintable() or " " in key:
        raise CloudError("请检查 DeepSeek API 密钥。")
    history = [{"role": "system", "content": _PROMPT}]
    for message in messages:
        role, content = message.get("role"), message.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            raise CloudError("对话记录格式有误。")
        history.append({"role": role, "content": content})
    body = {
        "model": MODEL,
        "messages": history,
        "stream": True,
        "thinking": {"type": "disabled"},
        "max_tokens": 512,
    }
    headers = {"Authorization": f"Bearer {key}", "Accept": "text/event-stream"}
    try:
        async with (
            httpx.AsyncClient(timeout=httpx.Timeout(30, connect=8)) as client,
            client.stream("POST", _URL, headers=headers, json=body) as response,
        ):
            if not response.is_success:
                raise CloudError(f"DeepSeek 请求失败（HTTP {response.status_code}）。")
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue  # Empty lines and SSE keep-alive comments.
                data = line[5:].strip()
                if data == "[DONE]":
                    return
                if data and (text := _content(data)):
                    yield text
    except httpx.TimeoutException:
        raise CloudError("DeepSeek 连接或回复超时。") from None
    except (httpx.HTTPError, UnicodeError, OSError):
        raise CloudError("无法连接 DeepSeek 或连接已中断。") from None
    raise CloudError("DeepSeek 回复流提前结束。")
