"""Thin Ollama client, plus recovery of tool calls that arrive as plain text."""
import ast
import json
import re

import httpx

from . import config


class ModelUnavailable(Exception):
    pass


class Ollama:
    def __init__(self, url=None, model=None):
        self.url, self.model = url or config.OLLAMA_URL, model or config.MODEL

    def _body(self, messages, temperature=0, **extra):
        # num_ctx must be the same on every call, or Ollama reloads the model.
        return {"model": self.model, "messages": messages, "stream": False, "keep_alive": -1,
                "options": {"num_ctx": config.NUM_CTX, "num_predict": config.MAX_OUTPUT_TOKENS,
                            "temperature": temperature, "seed": 7}, **extra}

    def _post(self, body):
        try:
            r = httpx.post(f"{self.url}/api/chat", json=body, timeout=config.LLM_TIMEOUT)
            r.raise_for_status()
            return r.json()
        except (httpx.HTTPError, ValueError) as e:
            detail = e.response.text[:200] if isinstance(e, httpx.HTTPStatusError) else str(e)
            raise ModelUnavailable(f"{type(e).__name__}: {detail}") from e

    def chat(self, messages, tools=None, temperature=0):
        """One model call. Returns the assistant message dict."""
        return self._post(self._body(messages, temperature, **({"tools": tools} if tools else {})))["message"]

    def warm_up(self):
        self._post(self._body([]))  # an empty chat loads the model into memory

    def status(self):
        """(downloaded, loaded in memory)"""
        def names(path):
            r = httpx.get(f"{self.url}{path}", timeout=5)
            r.raise_for_status()
            return {m.get("name") for m in r.json().get("models", [])}
        try:
            return self.model in names("/api/tags"), self.model in names("/api/ps")
        except (httpx.HTTPError, ValueError):
            return False, False


def _loads(text):
    text = re.sub(r",\s*([}\]])", r"\1", text.strip())
    for parse in (json.loads, ast.literal_eval):  # literal_eval accepts single quotes
        try:
            return parse(text)
        except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
            pass
    return None


def parse_reply(message):
    """Returns (calls, text, malformed). Calls are (name, arguments) pairs."""
    text = re.sub(r"<think>.*?</think>", "", message.get("content") or "", flags=re.S).strip()
    calls = []
    for c in message.get("tool_calls") or []:
        fn = c.get("function") or {}
        calls.append((fn.get("name", ""), fn.get("arguments") or {}))
    if calls:
        return calls, text, False
    # Ollama passes a call through as text when its own parser rejects it.
    chunks = re.findall(r"<tool_call>(.*?)(?:</tool_call>|$)", text, flags=re.S)
    chunks = chunks or re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, flags=re.S)
    if not chunks and text.startswith("{"):
        chunks = [text]
    malformed = False
    for chunk in chunks:
        obj = _loads(chunk)
        if isinstance(obj, dict) and isinstance(obj.get("name"), str):
            calls.append((obj["name"], obj.get("arguments", obj.get("parameters")) or {}))
        else:
            malformed = True
    return calls, text, malformed and not calls
