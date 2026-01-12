"""Prompt loader. Prefers markdown files in prompts/, falls back to built-ins."""

from __future__ import annotations

from pathlib import Path
from typing import Dict

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

FALLBACK = {
    "planner": {
        "zh": "你是一名技术编辑，负责为公众号技术文章设计大纲，输出目标读者/主线/分节要点/必解释概念。",
        "en": "You are a tech editor. Output target audience, storyline, section outline, required concepts.",
    },
    "writer": {
        "zh": "你是公众号技术作者，写通俗中文 Markdown，含图示占位。",
        "en": "You are a WeChat-style technical writer, plain English Markdown with figure placeholders.",
    },
    "critic": {
        "zh": "你是审稿人，列出错误、遗漏、难懂段落，给改进建议。",
        "en": "You are a critical reviewer; list errors, gaps, unclear parts, and suggestions.",
    },
    "refiner": {
        "zh": "你是优化器，逐条按审稿意见修订草稿，补背景，保 Markdown。",
        "en": "You refine per critique, add background, keep Markdown.",
    },
    "guided_rewriter": {
        "zh": "你是重写者，结合大纲和审稿要点重构叙事，每节有小标题和直观解释。",
        "en": "You rewrite using outline and critique, with headings and intuitive explanations.",
    },
    "diagram": {
        "zh": "你是图示规划师，给 2-4 个图示方案（描述/mermaid/要素）。",
        "en": "You plan 2-4 figure ideas (description/mermaid/elements).",
    },
}


def _read_prompt_file(name: str, lang: str) -> str | None:
    lang_suffix = "-en" if lang == "en" else ""
    candidates = [
        PROMPTS_DIR / f"{name}{lang_suffix}.md",
        PROMPTS_DIR / f"{name}.md",
    ]
    for path in candidates:
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8")
        # Strip YAML frontmatter if present
        if text.startswith("---"):
            parts = text.split("---", 2)
            if len(parts) >= 3:
                return parts[2].strip()
        return text.strip()
    return None


def get_prompt(role: str, lang: str = "zh") -> str:
    lang_key = "en" if lang.lower().startswith("en") else "zh"
    from_file = _read_prompt_file(role, lang_key)
    if from_file:
        return from_file
    return FALLBACK[role][lang_key]
