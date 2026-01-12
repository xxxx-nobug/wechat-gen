from __future__ import annotations

import json
import os
import re
from typing import Optional, Dict, Any

from .llm_client import chat_completion, chat_completion_with_tools
from .prompts import get_prompt
from .web_search_mcp import WebSearchClient, WEB_SEARCH_TOOL, record_search_results


def _max_tokens(role: str, default: int) -> int:
    env_key = f"MAXTOK_{role.upper()}"
    return int(os.getenv(env_key, os.getenv("MAXTOK_DEFAULT", default)))


def _min_chars(role: str, default: int) -> int:
    env_key = f"MINCHARS_{role.upper()}"
    return int(os.getenv(env_key, os.getenv("MINCHARS_DEFAULT", default)))


_IMAGE_URL_RE = re.compile(r"(https?://[^\s)]+?\.(?:png|jpe?g|gif|webp|svg))(?:\?[^\s)]*)?", re.IGNORECASE)


def _extract_image_context(seed_context: str) -> str:
    if not seed_context:
        return ""
    hits = []
    for line in seed_context.splitlines():
        if _IMAGE_URL_RE.search(line):
            hits.append(line.strip())
    if not hits:
        return ""
    seen = set()
    filtered = []
    for line in hits:
        if line in seen:
            continue
        seen.add(line)
        filtered.append(line)
    return "\n".join(f"- {line}" for line in filtered)


def plan_agent(topic: str, seed_context: Optional[str] = None, lang: str = "zh") -> str:
    messages = [
        {"role": "system", "content": get_prompt("planner", lang)},
        {
            "role": "user",
            "content": f"主题/Topic：{topic}\n上下文（可空）：\n{seed_context or '无'}",
        },
    ]
    return chat_completion(
        messages,
        role="planner",
        temperature=0.3,
        max_tokens=_max_tokens("planner", 1800),
        min_chars=_min_chars("planner", 300),
        retry=1,
    )


def writer_agent(
    topic: str,
    outline: str,
    seed_context: Optional[str] = None,
    lang: str = "zh",
    target_words: Optional[int] = None,
    enable_search: bool = False,
    search_engines: Optional[str] = None,
) -> str:
    image_context = _extract_image_context(seed_context or "")
    image_hint = ""
    if image_context:
        image_hint = (
            "\n\n【用户提供的图片URL与上下文】\n"
            f"{image_context}\n"
            "仅在用户提供的上下文位置插入这些图片URL，并追加斜体灰色图注；不要新造图片或配图建议。"
        )
    search_hint = ""
    if enable_search:
        search_hint = (
            "\n\n【可用工具】如需最新信息或事实核对，可调用 web_search 工具；"
            "仅在必要时使用，避免无关搜索。"
        )
    messages = [
        {"role": "system", "content": get_prompt("writer", lang)},
        {
            "role": "user",
            "content": (
                f"主题/Topic：{topic}\n"
                f"大纲/Outline：\n{outline}\n\n"
                f"参考材料（可空）：\n{seed_context or '无'}"
                f"{image_hint}{search_hint}\n\n"
                "请写出首版草稿，不要自行添加图片/配图建议（除非用户提供图片URL）。"
                + (f"\n目标字数：约 {target_words} 字，允许上下浮动 10%，如不足请补充细节、例子；如超出请精简重复。" if target_words else "")
            ),
        },
    ]
    engines = None
    if search_engines:
        engines = [e.strip() for e in search_engines.split(",") if e.strip()]

    if enable_search:
        client = WebSearchClient.from_env()

        def tool_exec(name: str, args: Dict[str, Any]) -> str:
            if name != "web_search":
                return "Unsupported tool."
            query = args.get("query", "")
            limit = int(args.get("limit", 5))
            use_engines = engines or args.get("engines")
            print(f"🔎 MCP search: query={query!r} engines={use_engines or 'default'} limit={limit}")
            try:
                results = client.search_with_fallback(query=query, limit=limit, engines=use_engines)
            except Exception as exc:
                print(f"⚠️ MCP search failed: {exc}")
                raise
            record_search_results(results)
            print(f"✅ MCP search done: {len(results)} results")
            return json.dumps(results, ensure_ascii=False)

        return chat_completion_with_tools(
            messages,
            tools=[WEB_SEARCH_TOOL],
            tool_executor=tool_exec,
            role="writer",
            temperature=0.65,
            max_tokens=_max_tokens("writer", 8000),
            min_chars=_min_chars("writer", 1200),
            retry=1,
        )

    return chat_completion(
        messages,
        role="writer",
        temperature=0.65,
        max_tokens=_max_tokens("writer", 8000),
        min_chars=_min_chars("writer", 1200),
        retry=1,
    )


def critic_agent(
    text: str,
    source: Optional[str] = None,
    lang: str = "zh",
    target_words: Optional[int] = None,
    mode: str = "plan",
    previous: Optional[str] = None,
    report: Optional[str] = None,
    enable_search: bool = False,
    search_engines: Optional[str] = None,
) -> str:
    mode_norm = "verify" if mode and mode.lower().startswith("ver") else "plan"
    sections = [
        f"【模式】{mode_norm.upper()}",
        f"【原始材料】\n{source or '无'}",
    ]
    if mode_norm == "verify":
        sections.append(f"【上一轮评审意见】\n{previous or '无'}")
        sections.append(f"【Refiner执行回执】\n{report or '无'}")
        sections.append(f"【修改后草稿】\n{text}")
    else:
        sections.append(f"【草稿】\n{text}")
    if target_words:
        sections.append(f"【目标字数】约 {target_words} 字（允许上下浮动 10%）")
    if enable_search and mode_norm == "plan":
        sections.append("【可用工具】如需最新信息或事实核对，可调用 web_search 工具。")

    messages = [
        {"role": "system", "content": get_prompt("critic", lang)},
        {"role": "user", "content": "\n\n".join(sections)},
    ]
    engines = None
    if search_engines:
        engines = [e.strip() for e in search_engines.split(",") if e.strip()]

    if enable_search and mode_norm == "plan":
        client = WebSearchClient.from_env()

        def tool_exec(name: str, args: Dict[str, Any]) -> str:
            if name != "web_search":
                return "Unsupported tool."
            query = args.get("query", "")
            limit = int(args.get("limit", 5))
            use_engines = engines or args.get("engines")
            print(f"🔎 MCP search: query={query!r} engines={use_engines or 'default'} limit={limit}")
            try:
                results = client.search_with_fallback(query=query, limit=limit, engines=use_engines)
            except Exception as exc:
                print(f"⚠️ MCP search failed: {exc}")
                raise
            record_search_results(results)
            print(f"✅ MCP search done: {len(results)} results")
            return json.dumps(results, ensure_ascii=False)

        return chat_completion_with_tools(
            messages,
            tools=[WEB_SEARCH_TOOL],
            tool_executor=tool_exec,
            role="critic",
            temperature=0.25,
            max_tokens=_max_tokens("critic", 4000),
            min_chars=_min_chars("critic", 800),
            retry=1,
        )

    return chat_completion(
        messages,
        role="critic",
        temperature=0.25,
        max_tokens=_max_tokens("critic", 4000),
        min_chars=_min_chars("critic", 800),
        retry=1,
    )


def _split_refiner_output(text: str) -> tuple[str, str]:
    report_match = re.search(r"\[REFINER_REPORT\]", text, flags=re.IGNORECASE)
    refined_match = re.search(r"\[REFINED_TEXT\]", text, flags=re.IGNORECASE)

    if report_match:
        refined_part = text[: report_match.start()]
        report_part = text[report_match.end() :]
        if refined_match:
            refined_part = text[refined_match.end() : report_match.start()]
        return refined_part.strip(), report_part.strip()

    b_match = re.search(r"^##\s*B\.", text, flags=re.IGNORECASE | re.MULTILINE)
    if b_match:
        refined_part = text[: b_match.start()]
        report_part = text[b_match.start() :]
        return refined_part.strip(), report_part.strip()

    return text.strip(), ""


def refiner_agent(draft: str, critique: str, lang: str = "zh", target_words: Optional[int] = None) -> tuple[str, str]:
    sections = [
        f"【草稿】\n{draft}",
        f"【任务单/审稿意见】\n{critique}",
    ]
    if target_words:
        sections.append(f"【目标字数】约 {target_words} 字（±10%）")

    messages = [
        {"role": "system", "content": get_prompt("refiner", lang)},
        {"role": "user", "content": "\n\n".join(sections)},
    ]
    raw = chat_completion(
        messages,
        role="refiner",
        temperature=0.35,
        max_tokens=_max_tokens("refiner", 8000),
        min_chars=_min_chars("refiner", 1200),
        retry=1,
    )
    return _split_refiner_output(raw)


def guided_rewriter_agent(
    refined: str,
    outline: str,
    critique: str,
    lang: str = "zh",
    target_words: Optional[int] = None,
) -> str:
    messages = [
        {"role": "system", "content": get_prompt("guided_rewriter", lang)},
        {
            "role": "user",
            "content": (
                f"大纲：\n{outline}\n\n"
                f"审稿要点：\n{critique}\n\n"
                f"优化后的草稿：\n{refined}\n\n"
                "请输出最终重写版（Markdown）。"
                + (f"\n目标字数约 {target_words} 字（±10%）。如不足，补充案例/比喻/解释；如超出，删除重复和冗余。" if target_words else "")
            ),
        },
    ]
    return chat_completion(
        messages,
        role="guided_rewriter",
        temperature=0.45,
        max_tokens=_max_tokens("guided_rewriter", 8100),
        min_chars=_min_chars("guided_rewriter", 1500),
        retry=1,
    )


def diagram_agent(final_markdown: str, lang: str = "zh") -> str:
    messages = [
        {"role": "system", "content": get_prompt("diagram", lang)},
        {"role": "user", "content": final_markdown},
    ]
    return chat_completion(
        messages,
        role="diagram",
        temperature=0.5,
        max_tokens=_max_tokens("diagram", 1600),
        min_chars=_min_chars("diagram", 200),
        retry=0,
    )


def add_frontmatter(title: str, body: str, cover: Optional[str] = None) -> str:
    fm_lines = [f"title: {title}"]
    if cover:
        fm_lines.append(f"cover: {cover}")
    fm = "---\n" + "\n".join(fm_lines) + "\n---\n\n"
    return fm + body.strip() + "\n"
