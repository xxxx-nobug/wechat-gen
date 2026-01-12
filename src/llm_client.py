"""Minimal OpenAI-compatible client wrapper for DeepSeek (or any OpenAI-style API)."""

from __future__ import annotations

import json
import os
from typing import List, Dict, Any, Optional, Callable

from dotenv import load_dotenv
from openai import OpenAI


load_dotenv(override=False)


def get_client() -> OpenAI:
    api_key = os.getenv("DEEPSEEK_API_KEY")
    if not api_key:
        raise RuntimeError("DEEPSEEK_API_KEY is required to run the pipeline")
    base_url = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com")
    return OpenAI(api_key=api_key, base_url=base_url)


def pick_model(role: Optional[str], override_model: Optional[str]) -> str:
    if override_model:
        return override_model
    if role:
        env_key = f"MODEL_{role.upper()}"
        model = os.getenv(env_key)
        if model:
            return model
    return os.getenv("DEEPSEEK_MODEL", "deepseek-chat")


def chat_completion(
    messages: List[Dict[str, str]],
    *,
    model: Optional[str] = None,
    role: Optional[str] = None,
    temperature: float = 0.6,
    max_tokens: int = 2048,
    min_chars: int = 0,
    retry: int = 1,
) -> str:
    client = get_client()
    model_name = pick_model(role, model)
    base_messages = list(messages)
    attempts = max(1, retry + 1)
    content: str = ""

    for attempt in range(attempts):
        response = client.chat.completions.create(
            model=model_name,
            messages=base_messages if attempt == 0 else messages,
            temperature=temperature,
            max_tokens=max_tokens,
        )
        content = response.choices[0].message.content or ""
        if len(content) >= min_chars or attempt == attempts - 1:
            return content
        # Prepare a continuation request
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
    temperature: float = 0.6,
    max_tokens: int = 2048,
    min_chars: int = 0,
    retry: int = 1,
    max_tool_rounds: int = 2,
) -> str:
    client = get_client()
    model_name = pick_model(role, model)
    base_messages = list(messages)
    attempts = max(1, retry + 1)
    content: str = ""

    for attempt in range(attempts):
        current_messages = list(base_messages if attempt == 0 else messages)
        content = ""
        for _ in range(max_tool_rounds + 1):
            response = client.chat.completions.create(
                model=model_name,
                messages=current_messages,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tools,
                tool_choice="auto",
            )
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
            # Force a final response without tool calls if the model kept requesting tools.
            current_messages.append(
                {"role": "user", "content": "请基于已返回的工具结果输出最终回答，不再调用工具。"}
            )
            final_resp = client.chat.completions.create(
                model=model_name,
                messages=current_messages,
                temperature=temperature,
                max_tokens=max_tokens,
                tools=tools,
                tool_choice="none",
            )
            content = final_resp.choices[0].message.content or ""

        if len(content) >= min_chars or attempt == attempts - 1:
            return content
        messages = base_messages + [
            {"role": "assistant", "content": content},
            {"role": "user", "content": "继续上文，补全剩余内容，确保连贯且不重复。"},
        ]

    return content
