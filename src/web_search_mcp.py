from __future__ import annotations

import json
import os
import urllib.request
from typing import Any, Dict, List, Optional


DEFAULT_FALLBACK_ENGINES = ["duckduckgo", "exa", "brave"]
_SEARCH_TRACE: List[Dict[str, str]] = []

WEB_SEARCH_TOOL: Dict[str, Any] = {
    "type": "function",
    "function": {
        "name": "web_search",
        "description": (
            "Search the web for up-to-date information. "
            "Use when you need recent facts, releases, or authoritative sources."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 1},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20, "default": 5},
                "engines": {
                    "type": "array",
                    "items": {
                        "type": "string",
                        "enum": [
                            "baidu",
                            "bing",
                            "linuxdo",
                            "csdn",
                            "duckduckgo",
                            "exa",
                            "brave",
                            "juejin",
                        ],
                    },
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
}


def _parse_sse_json(payload: str) -> Dict[str, Any]:
    last = None
    for line in payload.splitlines():
        line = line.strip()
        if not line.startswith("data:"):
            continue
        data = line[len("data:") :].strip()
        if not data:
            continue
        try:
            last = json.loads(data)
        except json.JSONDecodeError:
            continue
    if last is not None:
        return last
    return json.loads(payload)


def _normalize_results(result: Any) -> List[Dict[str, Any]]:
    if isinstance(result, list):
        return result
    if isinstance(result, dict) and "content" in result:
        content = result.get("content") or []
        if isinstance(content, list) and content:
            text = content[0].get("text", "")
            try:
                parsed = json.loads(text)
            except Exception:
                return [{"content": text}]
            if isinstance(parsed, dict) and isinstance(parsed.get("results"), list):
                return parsed["results"]
            if isinstance(parsed, list):
                return parsed
            return [{"content": text}]
    return [{"content": str(result)}]


def _parse_engines(value: Optional[str]) -> List[str]:
    if value is None:
        return []
    items = [item.strip() for item in value.split(",")]
    return [item for item in items if item]


def _fallback_engines(preferred: Optional[List[str]]) -> List[str]:
    env_value = os.getenv("WEBSEARCH_FALLBACK_ENGINES")
    if env_value is not None:
        fallback = _parse_engines(env_value)
    else:
        fallback = list(DEFAULT_FALLBACK_ENGINES)
    if preferred:
        preferred_set = {item.lower() for item in preferred}
        fallback = [item for item in fallback if item.lower() not in preferred_set]
    return fallback


def record_search_results(results: List[Dict[str, Any]]) -> None:
    for item in results:
        url = str(item.get("url") or item.get("link") or "").strip()
        title = str(item.get("title") or item.get("name") or "").strip()
        if not url:
            continue
        entry = {"url": url, "title": title}
        if entry not in _SEARCH_TRACE:
            _SEARCH_TRACE.append(entry)


def get_search_references() -> List[Dict[str, str]]:
    return list(_SEARCH_TRACE)


def clear_search_references() -> None:
    _SEARCH_TRACE.clear()


class WebSearchClient:
    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.session_id: Optional[str] = None

    @classmethod
    def from_env(cls) -> "WebSearchClient":
        base_url = os.getenv("WEBSEARCH_MCP_URL", "http://localhost:3000/mcp")
        return cls(base_url)

    def _post(self, payload: Dict[str, Any], include_session: bool = True) -> Dict[str, Any]:
        headers = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if include_session and self.session_id:
            headers["mcp-session-id"] = self.session_id
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(self.base_url, data=data, headers=headers, method="POST")
        with urllib.request.urlopen(req) as resp:
            session = resp.headers.get("mcp-session-id")
            if session:
                self.session_id = session
            body = resp.read().decode("utf-8", errors="ignore")
        return _parse_sse_json(body)

    def initialize(self) -> None:
        if self.session_id:
            return
        payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "ccblog-deepseek", "version": "0.1"},
            },
        }
        self._post(payload, include_session=False)

    def search(self, query: str, limit: int = 5, engines: Optional[List[str]] = None) -> List[Dict[str, Any]]:
        self.initialize()
        args: Dict[str, Any] = {"query": query, "limit": limit}
        if engines:
            args["engines"] = engines
        payload = {
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {"name": "search", "arguments": args},
        }
        resp = self._post(payload, include_session=True)
        result = resp.get("result")
        return _normalize_results(result)

    def search_with_fallback(
        self,
        query: str,
        limit: int = 5,
        engines: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        try:
            return self.search(query=query, limit=limit, engines=engines)
        except Exception as exc:
            fallback = _fallback_engines(engines)
            if not fallback:
                raise
            print(f"↪️ MCP search fallback engines={fallback} due to error: {exc}")
            return self.search(query=query, limit=limit, engines=fallback)
