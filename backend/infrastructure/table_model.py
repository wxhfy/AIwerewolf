"""Opt-in mixed table inference. Only an explicit cloud configuration sends credentials."""

import asyncio
import os
import time
from threading import BoundedSemaphore

import httpx

from backend.core.config import simulation_mode

_slots = BoundedSemaphore(2)
_CLOUD_URL = "https://api.siliconflow.cn/v1/chat/completions"
_CLOUD_MODEL = "Qwen/Qwen2.5-7B-Instruct"


def endpoint() -> tuple[str, str] | None:
    if simulation_mode():
        return None
    provider = os.getenv("AIWEREWOLF_TABLE_MODEL_PROVIDER", "").strip().lower() or "loopback"
    model = os.getenv("AIWEREWOLF_TABLE_MODEL", "").strip()
    port = os.getenv("AIWEREWOLF_TABLE_MODEL_PORT", "").strip()
    if provider == "siliconflow":
        if not port and model == _CLOUD_MODEL and os.getenv("SILICONFLOW_API_KEY", "").strip():
            return model, _CLOUD_URL
        return None
    if (
        provider == "loopback"
        and model
        and port.isascii()
        and port.isdecimal()
        and len(port) <= 5
        and 1 <= int(port) <= 65535
    ):
        return model, f"http://127.0.0.1:{int(port)}/v1/chat/completions"
    return None


class TableModel:
    supports_tool_calling = False

    def __init__(self, model: str, url: str, deadline: float):
        self.model = model
        self.url = url
        self.provider = "siliconflow" if url == _CLOUD_URL else "loopback"
        self.supports_speech_json_schema = self.provider == "loopback"
        self.deadline = deadline
        self.calls = 0

    def complete(self, messages, *, request_timeout_seconds, thinking=False, **params):
        remaining = min(self.deadline - time.monotonic(), request_timeout_seconds)
        if remaining < 0.1 or self.calls >= 2 or not _slots.acquire(blocking=False):
            raise TimeoutError("Table inference budget exhausted")
        try:
            self.calls += 1
            payload = {**params, "model": self.model, "messages": messages}
            if self.provider == "siliconflow":
                # The sync table handler runs on a worker. Cancel slow cloud calls
                # across connect, write and all response chunks under one deadline.
                return asyncio.run(self._cloud_request(payload, remaining))
            response = httpx.post(
                self.url,
                trust_env=False,
                follow_redirects=False,
                timeout=httpx.Timeout(remaining, connect=0.4, write=0.4),
                json=payload,
            )
            response.raise_for_status()
            return response.json()
        finally:
            _slots.release()

    async def _cloud_request(self, payload, remaining):
        token = os.environ["SILICONFLOW_API_KEY"].strip()
        async with asyncio.timeout(remaining):
            async with httpx.AsyncClient(trust_env=False, follow_redirects=False, timeout=remaining) as client:
                response = await client.post(_CLOUD_URL, headers={"Authorization": f"Bearer {token}"}, json=payload)
            if (
                not response.is_success
                or token.encode() in response.content
                or b"api.siliconflow.cn" in response.content
            ):
                raise RuntimeError("Cloud inference unavailable")
            data = response.json()
            if data.get("model") != self.model:
                raise RuntimeError("Unexpected table model")
            return data
