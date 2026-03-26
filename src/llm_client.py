"""OpenAI-compatible client wrapper with runtime model routing support."""

from __future__ import annotations

import json
import os
import time
from typing import List, Dict, Any, Optional, Callable, Tuple

from dotenv import load_dotenv
from openai import OpenAI, APIConnectionError, RateLimitError, APITimeoutError


load_dotenv(override=False)


def get_client(
    api_key: Optional[str] = None,
    base_url: Optional[str] = None,
    *,
    config_name: Optional[str] = None,
) -> OpenAI:
    resolved_api_key = (api_key or os.getenv("DEEPSEEK_API_KEY") or "").strip()
    if not resolved_api_key:
        if config_name:
            raise RuntimeError(
                f"Model config '{config_name}' missing api_key (and DEEPSEEK_API_KEY is not set)"
            )
        raise RuntimeError("DEEPSEEK_API_KEY is required to run the pipeline")
    resolved_base_url = (base_url or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")).strip()
    return OpenAI(api_key=resolved_api_key, base_url=resolved_base_url, timeout=120.0)


def _normalize_role(role: Optional[str]) -> str:
    return (role or "").strip().lower()


def _normalize_runtime_settings(
    runtime: Optional[Dict[str, Any]],
) -> Tuple[List[Dict[str, str]], Dict[str, str], Optional[str]]:
    if not isinstance(runtime, dict):
        return [], {}, None

    raw_configs = runtime.get("model_configs")
    if not isinstance(raw_configs, list):
        return [], {}, None

    configs: List[Dict[str, str]] = []
    for idx, item in enumerate(raw_configs):
        if not isinstance(item, dict):
            continue

        config_id = str(item.get("id") or f"cfg_{idx + 1}").strip()
        model = str(item.get("model") or item.get("model_name") or "").strip()
        if not config_id or not model:
            continue

        config = {
            "id": config_id,
            "name": str(item.get("name") or config_id).strip() or config_id,
            "provider": str(item.get("provider") or "").strip(),
            "base_url": str(item.get("base_url") or "").strip(),
            "api_key": str(item.get("api_key") or "").strip(),
            "model": model,
        }
        configs.append(config)

    if not configs:
        return [], {}, None

    valid_ids = {cfg["id"] for cfg in configs}
    raw_default = str(runtime.get("default_model_id") or "").strip()
    default_model_id = raw_default if raw_default in valid_ids else configs[0]["id"]

    raw_agent_models = runtime.get("agent_models")
    agent_models: Dict[str, str] = {}
    if isinstance(raw_agent_models, dict):
        for key, value in raw_agent_models.items():
            role_key = _normalize_role(str(key))
            cfg_id = str(value).strip()
            if role_key and cfg_id in valid_ids:
                agent_models[role_key] = cfg_id

    return configs, agent_models, default_model_id


def _resolve_runtime_config(
    role: Optional[str],
    runtime: Optional[Dict[str, Any]],
) -> Optional[Dict[str, str]]:
    configs, agent_models, default_model_id = _normalize_runtime_settings(runtime)
    if not configs or not default_model_id:
        return None

    role_key = _normalize_role(role)
    selected_id = agent_models.get(role_key) or default_model_id
    for cfg in configs:
        if cfg["id"] == selected_id:
            return cfg
    return configs[0]


def pick_model(
    role: Optional[str],
    override_model: Optional[str],
    runtime: Optional[Dict[str, Any]] = None,
) -> str:
    if override_model:
        return override_model
    runtime_cfg = _resolve_runtime_config(role, runtime)
    if runtime_cfg and runtime_cfg.get("model"):
        return runtime_cfg["model"]
    if role:
        env_key = f"MODEL_{role.upper()}"
        model = os.getenv(env_key)
        if model:
            return model
    return os.getenv("DEEPSEEK_MODEL", "deepseek-chat")


def _retry_with_backoff(func, max_retries: int = 3, base_delay: float = 1.0):
    """Execute function with exponential backoff retry."""
    last_error = None
    for attempt in range(max_retries):
        try:
            return func()
        except (APIConnectionError, APITimeoutError, RateLimitError) as e:
            last_error = e
            if attempt < max_retries - 1:
                delay = base_delay * (2 ** attempt)
                print(f"⚠️ API error: {e.__class__.__name__}, retrying in {delay}s... (attempt {attempt + 1}/{max_retries})")
                time.sleep(delay)
            else:
                raise
        except Exception as e:
            last_error = e
            if attempt < max_retries - 1:
                delay = base_delay * (2 ** attempt)
                print(f"⚠️ Unexpected error: {e}, retrying in {delay}s... (attempt {attempt + 1}/{max_retries})")
                time.sleep(delay)
            else:
                raise
    raise last_error


def chat_completion(
    messages: List[Dict[str, str]],
    *,
    model: Optional[str] = None,
    role: Optional[str] = None,
    runtime: Optional[Dict[str, Any]] = None,
    temperature: float = 0.6,
    max_tokens: int = 2048,
    min_chars: int = 0,
    retry: int = 2,
) -> str:
    runtime_cfg = _resolve_runtime_config(role, runtime)
    client = get_client(
        api_key=runtime_cfg.get("api_key") if runtime_cfg else None,
        base_url=runtime_cfg.get("base_url") if runtime_cfg else None,
        config_name=runtime_cfg.get("name") if runtime_cfg else None,
    )
    model_name = pick_model(role, model, runtime=runtime)
    base_messages = list(messages)
    attempts = max(1, retry + 1)
    content: str = ""

    for attempt in range(attempts):
        def _call():
            return client.chat.completions.create(
                model=model_name,
                messages=base_messages if attempt == 0 else messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )
        
        response = _retry_with_backoff(_call, max_retries=3)
        content = response.choices[0].message.content or ""
        if len(content) >= min_chars or attempt == attempts - 1:
            return content
        messages = base_messages + [
            {"role": "assistant", "content": content},
            {"role": "user", "content": "继续上文，补全剩余内容，确保连贯且不重复。"},
        ]
    return content


def chat_completion_with_tools(
    messages: List[Dict[str, Any]],
    *,
    tools: List[Dict[str, Any]],
    tool_executor: Callable[[str, Dict[str, Any]], str],
    model: Optional[str] = None,
    role: Optional[str] = None,
    runtime: Optional[Dict[str, Any]] = None,
    temperature: float = 0.6,
    max_tokens: int = 2048,
    min_chars: int = 0,
    retry: int = 2,
    max_tool_rounds: int = 2,
) -> str:
    runtime_cfg = _resolve_runtime_config(role, runtime)
    client = get_client(
        api_key=runtime_cfg.get("api_key") if runtime_cfg else None,
        base_url=runtime_cfg.get("base_url") if runtime_cfg else None,
        config_name=runtime_cfg.get("name") if runtime_cfg else None,
    )
    model_name = pick_model(role, model, runtime=runtime)
    base_messages = list(messages)
    attempts = max(1, retry + 1)
    content: str = ""

    for attempt in range(attempts):
        current_messages = list(base_messages if attempt == 0 else messages)
        content = ""
        for _ in range(max_tool_rounds + 1):
            def _call():
                return client.chat.completions.create(
                    model=model_name,
                    messages=current_messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    tool_choice="auto",
                )
            
            response = _retry_with_backoff(_call, max_retries=3)
            msg = response.choices[0].message
            tool_calls = msg.tool_calls or []
            if not tool_calls:
                content = msg.content or ""
                break

            tool_call_payloads = []
            for call in tool_calls:
                tool_call_payloads.append(
                    {
                        "id": call.id,
                        "type": call.type,
                        "function": {
                            "name": call.function.name,
                            "arguments": call.function.arguments,
                        },
                    }
                )

            current_messages.append({"role": "assistant", "tool_calls": tool_call_payloads})

            for call in tool_calls:
                name = call.function.name
                try:
                    args = json.loads(call.function.arguments or "{}")
                except json.JSONDecodeError:
                    args = {}
                try:
                    result = tool_executor(name, args)
                except Exception as exc:
                    result = f"TOOL_ERROR: {exc}"
                current_messages.append(
                    {"role": "tool", "tool_call_id": call.id, "content": result}
                )

        if not content:
            current_messages.append(
                {"role": "user", "content": "请基于已返回的工具结果输出最终回答，不再调用工具。"}
            )
            
            def _final_call():
                return client.chat.completions.create(
                    model=model_name,
                    messages=current_messages,
                    temperature=temperature,
                    max_tokens=max_tokens,
                    tools=tools,
                    tool_choice="none",
                )
            
            final_resp = _retry_with_backoff(_final_call, max_retries=3)
            content = final_resp.choices[0].message.content or ""

        if len(content) >= min_chars or attempt == attempts - 1:
            return content
        messages = base_messages + [
            {"role": "assistant", "content": content},
            {"role": "user", "content": "继续上文，补全剩余内容，确保连贯且不重复。"},
        ]

    return content
