from __future__ import annotations

import datetime as dt
import difflib
import base64
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, Optional, List, Tuple

from dotenv import load_dotenv

from . import agents
from .image_generator import generate_images_from_notes
from .publisher import publish_article


load_dotenv(override=False)

DEFAULT_PLACEHOLDER_B64 = (
    "iVBORw0KGgoAAAANSUhEUgAABLAAAAKjCAIAAACC0WGXAAAO8klEQVR4nO3XMQEAIAzAMMC/2ElAxo4mCvr2zswBAACg520HAAAAsMMQAgAARBlCAACAKEMI"
)


class PipelineResult(Dict[str, str]):
    pass


def read_source(source_path: Optional[str], prompt: Optional[str]) -> str:
    if source_path:
        path = Path(source_path)
        if not path.exists():
            raise FileNotFoundError(f"Source file not found: {source_path}")
        return path.read_text(encoding="utf-8")
    if prompt:
        return prompt.strip()
    return "请围绕该主题生成一篇公众号技术文章。"


def save_output(directory: Path, name: str, content: str) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(content, encoding="utf-8")
    return path


def _normalize_model_configs(model_configs: Optional[List[Dict[str, Any]]]) -> List[Dict[str, str]]:
    if not isinstance(model_configs, list):
        return []

    normalized: List[Dict[str, str]] = []
    for idx, item in enumerate(model_configs):
        if not isinstance(item, dict):
            continue
        config_id = str(item.get("id") or f"cfg_{idx + 1}").strip()
        model = str(item.get("model") or item.get("model_name") or "").strip()
        if not config_id or not model:
            continue
        normalized.append(
            {
                "id": config_id,
                "name": str(item.get("name") or config_id).strip() or config_id,
                "provider": str(item.get("provider") or "").strip(),
                "base_url": str(item.get("base_url") or "").strip(),
                "api_key": str(item.get("api_key") or "").strip(),
                "model": model,
            }
        )
    return normalized


def _sanitize_model_configs(model_configs: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    sanitized: List[Dict[str, Any]] = []
    for cfg in _normalize_model_configs(model_configs):
        item = {
            "id": cfg["id"],
            "name": cfg["name"],
            "provider": cfg["provider"],
            "base_url": cfg["base_url"],
            "model": cfg["model"],
        }
        if cfg.get("api_key"):
            item["api_key_set"] = True
        sanitized.append(item)
    return sanitized


def _normalize_agent_models(
    agent_models: Optional[Dict[str, str]],
    valid_ids: Optional[set[str]] = None,
) -> Dict[str, str]:
    if not isinstance(agent_models, dict):
        return {}
    normalized: Dict[str, str] = {}
    for key, value in agent_models.items():
        role_key = str(key or "").strip().lower()
        cfg_id = str(value or "").strip()
        if not role_key or not cfg_id:
            continue
        if valid_ids is not None and cfg_id not in valid_ids:
            continue
        normalized[role_key] = cfg_id
    return normalized


def _build_llm_runtime(
    model_configs: Optional[List[Dict[str, Any]]],
    default_model_id: Optional[str],
    agent_models: Optional[Dict[str, str]],
) -> Optional[Dict[str, Any]]:
    normalized_configs = _normalize_model_configs(model_configs)
    if not normalized_configs:
        return None

    valid_ids = {item["id"] for item in normalized_configs}
    selected_default = (default_model_id or "").strip()
    if selected_default not in valid_ids:
        selected_default = normalized_configs[0]["id"]

    normalized_agent_models = _normalize_agent_models(agent_models, valid_ids=valid_ids)
    return {
        "model_configs": normalized_configs,
        "default_model_id": selected_default,
        "agent_models": normalized_agent_models,
    }


def get_placeholder_path(run_dir: Path) -> Path:
    """Create or reuse a placeholder image and return absolute path."""
    candidate = os.getenv("PLACEHOLDER_IMAGE_PATH")
    source_path: Optional[Path] = None
    if candidate:
        candidate_path = Path(candidate).expanduser()
        if candidate_path.exists():
            source_path = candidate_path
    else:
        assets_dir = Path(__file__).resolve().parent.parent / "assets"
        if assets_dir.exists():
            for name in ["placeholder.png", "placeholder.jpg", "placeholder.jpeg"]:
                maybe = assets_dir / name
                if maybe.exists():
                    source_path = maybe
                    break
            if source_path is None:
                for ext in ("png", "jpg", "jpeg"):
                    candidates = list(assets_dir.glob(f"*.{ext}"))
                    if candidates:
                        source_path = candidates[0]
                        break

    placeholder_dir = run_dir / "images"
    placeholder_dir.mkdir(parents=True, exist_ok=True)
    placeholder_path = placeholder_dir / "placeholder.png"

    if source_path and source_path.exists():
        placeholder_path.write_bytes(source_path.read_bytes())
    else:
        placeholder_path.write_bytes(base64.b64decode(DEFAULT_PLACEHOLDER_B64))

    return placeholder_path.resolve()


def sanitize_image_paths(markdown: str, run_dir: Path) -> Tuple[str, int]:
    """Replace missing image paths with placeholder and normalize to absolute paths."""
    placeholder_path = get_placeholder_path(run_dir)
    replaced = 0

    def repl(match: re.Match) -> str:
        nonlocal replaced
        alt = match.group(1)
        raw_path = match.group(2).strip()
        # Skip remote/data URLs
        if raw_path.startswith(("http://", "https://", "data:")):
            return match.group(0)
        candidate = Path(raw_path)
        if candidate.is_absolute() and candidate.exists():
            return f"![{alt}]({candidate.resolve()})"
        # Try resolve relative to run_dir
        resolved = (run_dir / raw_path).resolve()
        if resolved.exists():
            return f"![{alt}]({resolved})"
        replaced += 1
        return f"![{alt}]({placeholder_path})"

    pattern = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
    return pattern.sub(repl, markdown), replaced


def has_image(markdown: str) -> bool:
    return bool(re.search(r"!\[[^\]]*\]\(([^)]+)\)", markdown))



def parse_critic_status(text: str) -> str:
    if not text:
        return "NEED_FIX"

    # Critic 输出经常是 Markdown（如 **状态**: `PASS`），先去掉常见装饰符再解析。
    normalized = text.replace("`", "")
    normalized = re.sub(r"\*\*", "", normalized)
    normalized = re.sub(r"__", "", normalized)

    def _map_status(value: str) -> Optional[str]:
        token = value.strip().upper()
        if token == "PASS":
            return "PASS"
        if token == "NEED_FIX":
            return "NEED_FIX"
        zh = value.strip()
        if zh in {"通过", "已通过", "验收通过"}:
            return "PASS"
        if zh in {"未通过", "不通过", "需修改", "需要修改", "待修改", "未验收通过"}:
            return "NEED_FIX"
        return None

    # 仅在“状态/结论”语义上下文中取值，避免误读任务表格里的局部 PASS。
    line_patterns = [
        r"(?:\[STATUS\]|STATUS|状态|验收结论|结论)\s*[:：]?\s*(PASS|NEED_FIX)\b",
        r"(?:状态|验收结论|结论)\s*[:：]?\s*(通过|已通过|验收通过|未通过|不通过|需修改|需要修改|待修改|未验收通过)",
    ]
    for line in normalized.splitlines():
        line = line.strip()
        if not line:
            continue
        for pattern in line_patterns:
            match = re.search(pattern, line, flags=re.IGNORECASE)
            if match:
                mapped = _map_status(match.group(1))
                if mapped:
                    return mapped

    # 回退：在前部内容里按上下文抓取，兼容少量格式漂移。
    head = "\n".join(normalized.splitlines()[:80])
    block_patterns = [
        r"(?:\[STATUS\]|STATUS|状态|验收结论|结论)[^\n]{0,40}(PASS|NEED_FIX)\b",
        r"(?:状态|验收结论|结论)[^\n]{0,40}(通过|已通过|验收通过|未通过|不通过|需修改|需要修改|待修改|未验收通过)",
    ]
    for pattern in block_patterns:
        match = re.search(pattern, head, flags=re.IGNORECASE)
        if match:
            mapped = _map_status(match.group(1))
            if mapped:
                return mapped
    return "NEED_FIX"


def _extract_stop_reason(text: str) -> str:
    match = re.search(r"\[STOP_REASON\]\s*(.*)", text, flags=re.IGNORECASE)
    return match.group(1).strip() if match else ""


def _has_must_fix(text: str) -> bool:
    match = re.search(r"\[MUST_FIX\](.*?)(?:\n\[|$)", text, flags=re.IGNORECASE | re.DOTALL)
    if not match:
        return False
    block = match.group(1)
    return bool(re.search(r"^\s*-\s*\(", block, flags=re.MULTILINE))


def diff_ratio(a: str, b: Optional[str]) -> float:
    if not a or not b:
        return 1.0
    return 1.0 - difflib.SequenceMatcher(None, a, b).ratio()


def should_stop_early(critique_latest: str, refined: str, prev_refined: Optional[str]) -> bool:
    if not prev_refined:
        return False
    if "diminishing" in _extract_stop_reason(critique_latest).lower():
        return True
    if parse_critic_status(critique_latest) != "PASS" and diff_ratio(refined, prev_refined) < 0.01:
        return not _has_must_fix(critique_latest)
    return False


def _summarize_publish_result(publish_result: Dict[str, Any]) -> Tuple[str, str]:
    if not isinstance(publish_result, dict):
        return "warning", "发布结果为空，请在输出目录中确认是否已推送。"

    returncode = publish_result.get("returncode")
    content = publish_result.get("result", {}).get("content", [])

    texts: List[str] = []
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict):
                text = item.get("text")
                if isinstance(text, str) and text.strip():
                    texts.append(text.strip())

    summary = " ".join(texts).strip()
    lower = summary.lower()

    media_id = ""
    if summary:
        media_match = re.search(r"media[_\s-]?id(?:\s+is)?\s*[:：]?\s*([A-Za-z0-9_\-]+)", summary, flags=re.IGNORECASE)
        if media_match:
            media_id = media_match.group(1)

    has_error = (
        "失败" in summary
        or "错误" in summary
        or any(token in lower for token in ["error", "failed", "exception", "unauthorized", "invalid"])
    )
    has_success = (
        "成功" in summary
        or "草稿箱" in summary
        or any(token in lower for token in ["successfully", "published"])
    )

    if returncode == 0 and has_success and not has_error:
        msg = "已推送到公众号草稿箱。"
        if media_id:
            msg += f" 媒体ID：{media_id}"
        return "success", msg

    if (returncode not in (None, 0)) or has_error:
        if summary:
            return "error", summary[:220]
        return "error", "推送失败，请检查公众号配置或稍后重试。"

    if summary:
        return "info", summary[:220]

    return "warning", "已执行发布请求，但未返回明确结果，请在草稿箱或输出目录中确认。"


def _word_tolerance() -> float:
    try:
        return float(os.getenv("WORD_TOLERANCE", "0.1"))
    except ValueError:
        return 0.1


def count_words(text: str, lang: str = "zh") -> int:
    if not text:
        return 0
    # Strip code blocks and inline code to reduce noise.
    cleaned = re.sub(r"```.*?```", "", text, flags=re.DOTALL)
    cleaned = re.sub(r"`[^`]*`", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned)
    cjk = len(re.findall(r"[\u4e00-\u9fff]", cleaned))
    words = len(re.findall(r"[A-Za-z0-9']+", cleaned))
    return cjk + words


def word_bounds(target_words: int, tolerance: float) -> tuple[int, int]:
    min_words = max(1, int(target_words * (1 - tolerance)))
    max_words = int(target_words * (1 + tolerance))
    return min_words, max_words


def extract_artifacts_from_source(source_md: str, source_base: Path) -> List[Dict[str, str]]:
    """Extract images and tables with nearby context to help reinsertion."""
    artifacts: List[Dict[str, str]] = []
    lines = source_md.splitlines()
    n = len(lines)
    i = 0

    def prev_context(idx: int) -> str:
        # get previous non-empty paragraph snippet
        j = idx - 1
        buf: List[str] = []
        while j >= 0 and lines[j].strip() == "":
            j -= 1
        while j >= 0 and lines[j].strip() != "":
            buf.append(lines[j].strip())
            j -= 1
            if len(" ".join(buf)) > 200:
                break
        return " ".join(reversed(buf))[:200]

    while i < n:
        line = lines[i]
        # image pattern
        if "![" in line and "](" in line:
            try:
                alt = line.split("![", 1)[1].split("]", 1)[0].strip()
                path_part = line.split("](", 1)[1].rsplit(")", 1)[0].strip()
            except Exception:
                alt, path_part = "", ""
            ctx = prev_context(i)
            artifacts.append(
                {
                    "type": "image",
                    "alt": alt or "图片",
                    "path": str((source_base / path_part).resolve()) if path_part else path_part,
                    "context": ctx,
                }
            )
        # table detection (simple Markdown table)
        if "|" in line and i + 1 < n and set(lines[i + 1].strip()) <= {"|", ":", "-", " "}:
            start = i
            j = i
            table_lines = [lines[j]]
            j += 1
            table_lines.append(lines[j])
            j += 1
            while j < n and "|" in lines[j]:
                table_lines.append(lines[j])
                j += 1
            table_md = "\n".join(table_lines).strip()
            ctx = prev_context(start)
            artifacts.append(
                {"type": "table", "content": table_md, "context": ctx}
            )
            i = j
            continue
        i += 1
    return artifacts


def insert_artifacts(final_body: str, artifacts: List[Dict[str, str]]) -> Tuple[str, List[str]]:
    """Insert artifacts after matching context; return new body and list of image paths."""
    paragraphs = final_body.split("\n\n")
    inserted_images: List[str] = []

    def make_block(art: Dict[str, str]) -> str:
        if art["type"] == "image":
            path = art.get("path", "")
            alt = art.get("alt", "图片")
            return f"![{alt}]({path})"
        return art.get("content", "")

    for art in artifacts:
        block = make_block(art)
        ctx = (art.get("context") or "").strip()
        placed = False
        if ctx:
            for idx, para in enumerate(paragraphs):
                if ctx and ctx in para:
                    paragraphs.insert(idx + 1, block)
                    placed = True
                    break
        if not placed:
            paragraphs.append(block)
        if art["type"] == "image":
            inserted_images.append(art.get("path", ""))

    return "\n\n".join(paragraphs), inserted_images


def run_pipeline(
    *,
    topic: str,
    title: Optional[str] = None,
    prompt: Optional[str] = None,
    source_path: Optional[str] = None,
    cover: Optional[str] = None,
    publish: bool = False,
    theme_id: str = "default",
    output_dir: Path | None = None,
    lang: str = "zh",
    target_words: Optional[int] = None,
    max_iters: Optional[int] = None,
    enable_search: bool = False,
    enable_diagram: bool = True,
    model_configs: Optional[List[Dict[str, Any]]] = None,
    default_model_id: Optional[str] = None,
    agent_models: Optional[Dict[str, str]] = None,
    enable_image_gen: bool = False,
    image_mcp_path: Path | None = None,
    progress: Optional[callable] = None,
    resume: bool = False,
) -> PipelineResult:
    def log(msg: str) -> None:
        if progress:
            progress(msg)
        else:
            print(msg)

    def _read_text_if_exists(path: Path) -> Optional[str]:
        if not path.exists():
            return None
        return path.read_text(encoding="utf-8")

    def _max_iter_from_files(pattern: str, regex: str) -> int:
        values: List[int] = []
        for path in run_dir.glob(pattern):
            match = re.match(regex, path.name)
            if match:
                values.append(int(match.group(1)))
        return max(values) if values else 0

    default_output_root = Path(__file__).resolve().parent.parent / "output"
    output_root = Path(output_dir) if output_dir else default_output_root

    if resume and output_dir:
        run_dir = output_root
        nested_runs = [path for path in run_dir.glob("run-*") if path.is_dir()]
        if nested_runs:
            run_dir = max(nested_runs, key=lambda path: path.stat().st_mtime)
    else:
        timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
        run_dir = output_root / f"run-{timestamp}"

    run_dir.mkdir(parents=True, exist_ok=True)

    meta_path = run_dir / ".pipeline_meta.json"
    meta: Dict[str, Any] = {}
    if resume and meta_path.exists():
        try:
            loaded_meta = json.loads(meta_path.read_text(encoding="utf-8"))
            if isinstance(loaded_meta, dict):
                meta = loaded_meta
        except Exception:
            meta = {}

    if resume and not title:
        saved_title = meta.get("title")
        if isinstance(saved_title, str) and saved_title.strip():
            title = saved_title.strip()
    if resume and not topic:
        saved_topic = meta.get("topic")
        if isinstance(saved_topic, str) and saved_topic.strip():
            topic = saved_topic.strip()
    if resume and not model_configs:
        maybe_model_configs = meta.get("model_configs")
        if isinstance(maybe_model_configs, list):
            model_configs = maybe_model_configs
    if resume and not default_model_id:
        maybe_default_model_id = meta.get("default_model_id")
        if isinstance(maybe_default_model_id, str):
            default_model_id = maybe_default_model_id
    if resume and not agent_models:
        maybe_agent_models = meta.get("agent_models")
        if isinstance(maybe_agent_models, dict):
            agent_models = {str(k): str(v) for k, v in maybe_agent_models.items()}

    llm_runtime = _build_llm_runtime(model_configs, default_model_id, agent_models)
    effective_model_configs = llm_runtime["model_configs"] if llm_runtime else []
    effective_default_model_id = llm_runtime["default_model_id"] if llm_runtime else None
    effective_agent_models = llm_runtime["agent_models"] if llm_runtime else {}

    seed_context = read_source(source_path, prompt)

    if not title:
        log("Generating title from prompt...")
        title = agents.generate_title(seed_context or prompt or topic or "Untitled", lang=lang, llm_runtime=llm_runtime)
        log(f"Generated title: {title}")

    if not topic:
        topic = title or "Untitled"

    try:
        meta_payload = {
            "title": title,
            "topic": topic,
            "prompt": prompt,
            "source_path": source_path,
            "cover": cover,
            "lang": lang,
            "target_words": target_words,
            "max_iters": max_iters,
            "enable_search": enable_search,
            "enable_diagram": enable_diagram,
            "publish": publish,
            "theme_id": theme_id,
            "interactive": False,
            "seed_context": seed_context,
            "model_configs": _sanitize_model_configs(effective_model_configs),
            "default_model_id": effective_default_model_id,
            "agent_models": effective_agent_models,
        }
        meta_path.write_text(json.dumps(meta_payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass

    artifacts: List[Dict[str, str]] = []
    if source_path:
        artifacts = extract_artifacts_from_source(seed_context, Path(source_path).parent)

    outline_path = run_dir / "outline.md"
    if resume and outline_path.exists():
        log("1/7 Planner: 使用已保存大纲继续")
        outline = outline_path.read_text(encoding="utf-8")
    else:
        log("1/7 Planner: 生成大纲...")
        outline = agents.plan_agent(
            topic,
            seed_context,
            lang=lang,
            target_words=target_words,
            llm_runtime=llm_runtime,
        )
        save_output(run_dir, "outline.md", outline)

    draft_path = run_dir / "draft.md"
    if resume and draft_path.exists():
        log("2/7 Writer: 使用已保存首稿继续")
        draft = draft_path.read_text(encoding="utf-8")
    else:
        log("2/7 Writer: 生成首稿...")
        if enable_search:
            log("🔎 Writer: 已启用网页搜索，将按需补充最新信息。")
        draft = agents.writer_agent(
            topic,
            outline,
            seed_context,
            lang=lang,
            target_words=target_words,
            enable_search=enable_search,
            event_logger=log,
            llm_runtime=llm_runtime,
        )
        save_output(run_dir, "draft.md", draft)

    critique_plan_path = run_dir / "critique_plan.md"
    if resume and critique_plan_path.exists():
        log("3/7 Critic(Plan): 使用已保存任务单继续")
        critique_plan = critique_plan_path.read_text(encoding="utf-8")
    else:
        log("3/7 Critic(Plan): 生成任务单...")
        if enable_search:
            log("🔎 Critic(Plan): 已启用网页搜索，将按需进行事实核查。")
        critique_plan = agents.critic_agent(
            draft,
            source=seed_context,
            lang=lang,
            target_words=target_words,
            mode="plan",
            enable_search=enable_search,
            event_logger=log,
            llm_runtime=llm_runtime,
            role_key="critic_plan",
        )
        save_output(run_dir, "critique_plan.md", critique_plan)

    if max_iters is None:
        max_iters = max(1, int(os.getenv("MAX_REFINER_ITERS", "3")))
    else:
        max_iters = max(1, max_iters)

    critique_latest = critique_plan
    refined = draft
    prev_refined: Optional[str] = draft
    last_refiner_report = ""
    start_iter = 1

    if resume:
        refined_latest = _read_text_if_exists(run_dir / "refined.md")
        critique_latest_saved = _read_text_if_exists(run_dir / "critique.md")
        last_refiner_saved = _read_text_if_exists(run_dir / "refiner_report.md")
        if refined_latest is not None:
            refined = refined_latest
            prev_refined = refined_latest
        if critique_latest_saved is not None:
            critique_latest = critique_latest_saved
        if last_refiner_saved is not None:
            last_refiner_report = last_refiner_saved

        verified_iter = _max_iter_from_files(r"critique_verify_iter*.md", r"critique_verify_iter(\d+)\.md")
        if verified_iter > 0:
            start_iter = verified_iter + 1
            prev_refined_path = run_dir / f"refined_iter{verified_iter}.md"
            if prev_refined_path.exists():
                prev_refined = prev_refined_path.read_text(encoding="utf-8")
            log(f"♻️ 4/7 Refiner: 从第 {start_iter} 轮继续")

        if parse_critic_status(critique_latest) == "PASS":
            start_iter = max_iters + 1
            log("✅ Critic 已通过，跳过剩余迭代。")

    for iter_idx in range(start_iter, max_iters + 1):
        log(f"🧹 4/7 Refiner(Iter {iter_idx}): 执行任务单...")
        refined, refiner_report = agents.refiner_agent(
            refined,
            critique_latest,
            lang=lang,
            target_words=target_words,
            llm_runtime=llm_runtime,
        )
        last_refiner_report = refiner_report
        save_output(run_dir, f"refined_iter{iter_idx}.md", refined)
        if refiner_report:
            save_output(run_dir, f"refiner_report_iter{iter_idx}.md", refiner_report)

        log(f"🔍 4/7 Critic(Verify Iter {iter_idx}): 验收与最小任务单...")
        critique_latest = agents.critic_agent(
            refined,
            source=seed_context,
            lang=lang,
            target_words=target_words,
            mode="verify",
            previous=critique_latest,
            report=refiner_report,
            llm_runtime=llm_runtime,
            role_key="critic_verify",
        )
        save_output(run_dir, f"critique_verify_iter{iter_idx}.md", critique_latest)

        status = parse_critic_status(critique_latest)
        delta = diff_ratio(refined, prev_refined)
        log(f"ℹ️  Iter {iter_idx}: status={status} diff_ratio={delta:.3f}")

        if status == "PASS":
            log("✅ Critic 验收通过，结束迭代。")
            break
        if should_stop_early(critique_latest, refined, prev_refined):
            log("⚠️ 迭代收益递减或任务不明确，提前停止。")
            break
        prev_refined = refined

    status = parse_critic_status(critique_latest)
    rewrite_hint = (
        "评审状态 PASS：以轻微润色为主，不做结构性调整或大幅重写。"
        if status == "PASS"
        else "评审状态 NEED_FIX：保持结构的前提下优先修复关键问题。"
    )

    guided_path = run_dir / "guided.md"
    if resume and guided_path.exists():
        log("🧭 5/7 Guided Rewriter: 使用已保存终稿继续")
        guided = guided_path.read_text(encoding="utf-8")
    else:
        log("🧭 5/7 Guided Rewriter: 重写终稿...")
        guided = agents.guided_rewriter_agent(
            refined,
            outline,
            f"{rewrite_hint}\n\n{critique_latest}",
            lang=lang,
            target_words=target_words,
            llm_runtime=llm_runtime,
        )

        if target_words:
            tolerance = _word_tolerance()
            min_words, max_words = word_bounds(target_words, tolerance)
            max_adjust_iters = 2
            for adjust_idx in range(1, max_adjust_iters + 1):
                wc = count_words(guided, lang=lang)
                if min_words <= wc <= max_words:
                    log(f"✅ 字数达标：{wc}（目标 {target_words}，范围 {min_words}-{max_words}）")
                    break
                direction = "扩写" if wc < min_words else "压缩"
                log(f"⚠️ 字数偏离：{wc}（目标 {target_words}，范围 {min_words}-{max_words}），执行长度{direction}修正...")
                length_hint = (
                    f"当前字数 {wc}，目标 {target_words}，允许范围 {min_words}-{max_words}。"
                    f"请仅做长度{direction}微调，不改变结构与事实，不删除关键观点与案例。"
                )
                guided = agents.guided_rewriter_agent(
                    guided,
                    outline,
                    f"{length_hint}\n\n{critique_latest}",
                    lang=lang,
                    target_words=target_words,
                    llm_runtime=llm_runtime,
                )
                save_output(run_dir, f"guided_length_adjust_{adjust_idx}.md", guided)

    diagram_notes = ""
    diagrams_path = run_dir / "diagrams.md"
    if enable_diagram:
        if resume and diagrams_path.exists():
            log("🖼️ 6/7 Diagram Planner: 使用已保存图示建议继续")
            diagram_notes = diagrams_path.read_text(encoding="utf-8")
        else:
            log("🖼️ 6/7 Diagram Planner: 图示建议...")
            diagram_notes = agents.diagram_agent(guided, lang=lang, llm_runtime=llm_runtime)
    else:
        log("🎨 6/7 Diagram Planner: 跳过（未启用图示规划）")

    body_parts = [guided]
    generated_images = []
    inserted_images: List[str] = []
    # 图示建议保留，图片生成暂时停用
    if enable_diagram and not enable_image_gen:
        log("🎨 7/7 Image Gen: 跳过（未开启 --generate-images）")
    elif enable_image_gen:
        log("🎨 7/7 Image Gen: 功能暂时停用，已跳过。")
    else:
        log("🎨 7/7 Diagram/Image: 跳过（未启用图示规划）")

    save_output(run_dir, "outline.md", outline)
    save_output(run_dir, "draft.md", draft)
    save_output(run_dir, "critique.md", critique_latest)
    if last_refiner_report:
        save_output(run_dir, "refiner_report.md", last_refiner_report)
    save_output(run_dir, "refined.md", refined)
    save_output(run_dir, "guided.md", guided)
    if diagram_notes:
        save_output(run_dir, "diagrams.md", diagram_notes)

    final_output_path = run_dir / "final.md"
    if resume and final_output_path.exists():
        log("7/7 Final: 使用已保存最终输出继续")
        final_markdown = final_output_path.read_text(encoding="utf-8")
        final_path = final_output_path
    else:
        final_body = "\n\n".join(body_parts)
        if artifacts:
            final_body, inserted_images = insert_artifacts(final_body, artifacts)
        # Sanitize image paths: replace missing local images with placeholder
        final_body, _replaced = sanitize_image_paths(final_body, run_dir)

        # If still no image and no cover, append a placeholder image and use it as cover
        if not cover and not has_image(final_body):
            placeholder_img = get_placeholder_path(run_dir)
            final_body = final_body + f"\n\n## 占位图\n![占位图]({placeholder_img})"
            cover = str(placeholder_img)

        final_markdown = agents.add_frontmatter(title=title, cover=cover, body=final_body)
        final_path = save_output(run_dir, "final.md", final_markdown)

    publish_result = {}
    publish_result_path = run_dir / "publish_result.json"
    if publish:
        if resume and publish_result_path.exists():
            log("📤 Publish: 使用已保存发布结果。")
            try:
                loaded_publish_result = json.loads(publish_result_path.read_text(encoding="utf-8"))
                if isinstance(loaded_publish_result, dict):
                    publish_result = loaded_publish_result
            except Exception:
                publish_result = {}
        else:
            log(f"📤 Publish: 开始推送到公众号草稿箱（主题 {theme_id}）...")
            publish_result = publish_article(final_markdown, theme_id=theme_id)
            save_output(run_dir, "publish_result.json", json.dumps(publish_result, ensure_ascii=False, indent=2))
            level, summary = _summarize_publish_result(publish_result)
            if level == "success":
                log(f"✅ Publish: {summary}")
            elif level == "error":
                log(f"❌ Publish: {summary}")
            elif level == "warning":
                log(f"⚠️ Publish: {summary}")
            else:
                log(f"ℹ️ Publish: {summary}")
    if generated_images:
        save_output(run_dir, "generated_images.json", str(generated_images))

    return PipelineResult(
        outline=outline,
        draft=draft,
        critique=critique_latest,
        refined=refined,
        guided=guided,
        diagrams=diagram_notes,
        final_markdown=final_markdown,
        final_path=str(final_path),
        publish_result=str(publish_result),
        images=str(generated_images),
    )


class PipelineState:
    """保存交互模式下的Pipeline状态，用于暂停和恢复。"""
    
    def __init__(self, run_dir: Path):
        self.run_dir = run_dir
        self.current_step = 0
        self.outline: Optional[str] = None
        self.draft: Optional[str] = None
        self.critique_plan: Optional[str] = None
        self.refined: Optional[str] = None
        self.critique_latest: Optional[str] = None
        self.refiner_report: Optional[str] = None
        self.guided: Optional[str] = None
        self.diagram_notes: Optional[str] = None
        self.iteration = 0
        self.topic: Optional[str] = None
        self.title: Optional[str] = None
        self.seed_context: Optional[str] = None
        self.target_words: Optional[int] = None
        self.lang: str = "zh"
        self.enable_search: bool = False
        self.enable_diagram: bool = True
        self.max_iters: int = 3
        self.cover: Optional[str] = None
        self.publish: bool = False
        self.theme_id: str = "default"
        self.model_configs: List[Dict[str, str]] = []
        self.default_model_id: Optional[str] = None
        self.agent_models: Dict[str, str] = {}
        self.publish_result: Dict[str, any] = {}
        self.refinement_finished: bool = False
        self.refinement_stop_reason: Optional[str] = None
        self.prev_refined: Optional[str] = None
        self.artifacts: List[Dict[str, str]] = []
    
    def save(self) -> None:
        """保存状态到文件"""
        state_file = self.run_dir / ".pipeline_state.json"
        state = {
            "current_step": self.current_step,
            "outline": self.outline,
            "draft": self.draft,
            "critique_plan": self.critique_plan,
            "refined": self.refined,
            "critique_latest": self.critique_latest,
            "refiner_report": self.refiner_report,
            "guided": self.guided,
            "diagram_notes": self.diagram_notes,
            "iteration": self.iteration,
            "topic": self.topic,
            "title": self.title,
            "seed_context": self.seed_context,
            "target_words": self.target_words,
            "lang": self.lang,
            "enable_search": self.enable_search,
            "enable_diagram": self.enable_diagram,
            "max_iters": self.max_iters,
            "cover": self.cover,
            "publish": self.publish,
            "theme_id": self.theme_id,
            "model_configs": _sanitize_model_configs(self.model_configs),
            "default_model_id": self.default_model_id,
            "agent_models": self.agent_models,
            "publish_result": self.publish_result,
            "refinement_finished": self.refinement_finished,
            "refinement_stop_reason": self.refinement_stop_reason,
            "prev_refined": self.prev_refined,
            "artifacts": self.artifacts,
        }
        state_file.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    
    @classmethod
    def load(cls, run_dir: Path) -> "PipelineState":
        """从文件加载状态"""
        state_file = Path(run_dir) / ".pipeline_state.json"
        if not state_file.exists():
            raise FileNotFoundError(f"State file not found: {state_file}")
        
        state = json.loads(state_file.read_text(encoding="utf-8"))
        instance = cls(Path(run_dir))
        instance.current_step = state.get("current_step", 0)
        instance.outline = state.get("outline")
        instance.draft = state.get("draft")
        instance.critique_plan = state.get("critique_plan")
        instance.refined = state.get("refined")
        instance.critique_latest = state.get("critique_latest")
        instance.refiner_report = state.get("refiner_report")
        instance.guided = state.get("guided")
        instance.diagram_notes = state.get("diagram_notes")
        instance.iteration = state.get("iteration", 0)
        instance.topic = state.get("topic")
        instance.title = state.get("title")
        instance.seed_context = state.get("seed_context")
        instance.target_words = state.get("target_words")
        instance.lang = state.get("lang", "zh")
        instance.enable_search = state.get("enable_search", False)
        instance.enable_diagram = state.get("enable_diagram", True)
        instance.max_iters = state.get("max_iters", 3)
        instance.cover = state.get("cover")
        instance.publish = state.get("publish", False)
        instance.theme_id = state.get("theme_id", "default")
        instance.model_configs = _normalize_model_configs(state.get("model_configs"))
        instance.default_model_id = state.get("default_model_id")
        instance.agent_models = _normalize_agent_models(state.get("agent_models"))
        instance.publish_result = state.get("publish_result", {}) or {}
        instance.refinement_finished = state.get("refinement_finished", False)
        instance.refinement_stop_reason = state.get("refinement_stop_reason")
        instance.prev_refined = state.get("prev_refined")
        instance.artifacts = state.get("artifacts", [])
        return instance

    def llm_runtime(self) -> Optional[Dict[str, Any]]:
        return _build_llm_runtime(self.model_configs, self.default_model_id, self.agent_models)


def run_pipeline_interactive(
    *,
    topic: Optional[str] = None,
    title: Optional[str] = None,
    prompt: Optional[str] = None,
    source_path: Optional[str] = None,
    cover: Optional[str] = None,
    publish: bool = False,
    theme_id: str = "default",
    output_dir: Path | None = None,
    lang: str = "zh",
    target_words: Optional[int] = None,
    max_iters: Optional[int] = None,
    enable_search: bool = False,
    enable_diagram: bool = True,
    model_configs: Optional[List[Dict[str, Any]]] = None,
    default_model_id: Optional[str] = None,
    agent_models: Optional[Dict[str, str]] = None,
    progress: Optional[callable] = None,
    initial_state: Optional[PipelineState] = None,
) -> Dict[str, any]:
    """
    交互模式的Pipeline，每一步完成后暂停等待用户确认。
    
    返回值包含:
    - status: "completed" | "waiting_for_input" | "error"
    - step_name: 当前步骤名称
    - step_output: 当前步骤输出内容
    - output_path: 输出文件路径
    - state_dir: 状态保存目录（用于恢复）
    """
    def log(msg: str) -> None:
        if progress:
            progress(msg)
        else:
            print(msg)

    if initial_state:
        state = initial_state
        run_dir = state.run_dir
    else:
        if output_dir:
            run_dir = Path(output_dir)
        else:
            output_root = Path(__file__).resolve().parent.parent / "output"
            timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
            run_dir = output_root / f"run-{timestamp}"
        run_dir.mkdir(parents=True, exist_ok=True)
        
        seed_context = read_source(source_path, prompt)
        llm_runtime = _build_llm_runtime(model_configs, default_model_id, agent_models)
        
        if not title:
            log("Generating title from prompt...")
            title = agents.generate_title(seed_context or prompt or topic or "Untitled", lang=lang, llm_runtime=llm_runtime)
            log(f"Generated title: {title}")
        
        if not topic:
            topic = title
        
        state = PipelineState(run_dir)
        state.topic = topic
        state.title = title
        state.seed_context = seed_context
        state.target_words = target_words
        state.lang = lang
        state.enable_search = enable_search
        state.enable_diagram = enable_diagram
        state.max_iters = max_iters or 3
        state.cover = cover
        state.publish = publish
        state.theme_id = theme_id or "default"
        state.model_configs = llm_runtime["model_configs"] if llm_runtime else []
        state.default_model_id = llm_runtime["default_model_id"] if llm_runtime else None
        state.agent_models = llm_runtime["agent_models"] if llm_runtime else {}
        if source_path:
            state.artifacts = extract_artifacts_from_source(state.seed_context, Path(source_path).parent)
        state.save()

    steps = [
        ("planner", "策划大纲", _step_planner),
        ("writer", "生成首稿", _step_writer),
        ("critic_plan", "审稿任务单", _step_critic_plan),
    ]
    for iter_idx in range(1, state.max_iters + 1):
        steps.append(
            (
                f"refiner_iter{iter_idx}",
                f"执行修改(第{iter_idx}轮)",
                lambda s, l, idx=iter_idx: _step_refiner_iter(s, l, idx),
            )
        )
        steps.append(
            (
                f"critic_verify_iter{iter_idx}",
                f"验收修改(第{iter_idx}轮)",
                lambda s, l, idx=iter_idx: _step_critic_verify_iter(s, l, idx),
            )
        )
    steps.extend([
        ("guided_rewriter", "终稿改写", _step_guided_rewriter),
        ("diagram", "图示规划", _step_diagram),
        ("final", "最终输出", _step_final),
    ])
    guided_step_index = next((idx for idx, (sid, _, _) in enumerate(steps) if sid == "guided_rewriter"), len(steps))

    while state.current_step < len(steps):
        step_id, step_name, step_func = steps[state.current_step]

        # 一旦迭代验收通过或判定提前停止，直接跳到 Guided，不再消耗后续迭代步。
        if state.refinement_finished and (
            step_id.startswith("refiner_iter") or step_id.startswith("critic_verify_iter")
        ):
            state.current_step = guided_step_index
            continue
        
        try:
            result = step_func(state, log)
            
            state.current_step += 1
            state.save()
            
            if result.get("needs_input"):
                return {
                    "status": "waiting_for_input",
                    "step_name": step_name,
                    "step_output": result["output"],
                    "output_path": result["output_path"],
                    "node_id": result.get("node_id", step_id),
                    "state_dir": str(run_dir),
                    "state": state,
                }
            
        except Exception as e:
            state.save()
            return {
                "status": "error",
                "error": str(e),
                "state_dir": str(run_dir),
            }

    return {
        "status": "completed",
        "final_path": str(run_dir / "final.md"),
        "publish_result": state.publish_result,
        "state_dir": str(run_dir),
    }


def _step_planner(state: PipelineState, log: callable) -> Dict[str, any]:
    """Planner步骤"""
    outline_path = state.run_dir / "outline.md"
    
    if state.outline:
        log("1/7 Planner: 使用已有大纲")
        outline = state.outline
    elif outline_path.exists():
        log("1/7 Planner: 从文件加载已有大纲")
        outline = outline_path.read_text(encoding="utf-8")
        state.outline = outline
    else:
        log("1/7 Planner: 生成大纲...")
        llm_runtime = state.llm_runtime()
        outline = agents.plan_agent(
            state.topic,
            state.seed_context,
            lang=state.lang,
            target_words=state.target_words,
            llm_runtime=llm_runtime,
        )
        state.outline = outline
        save_output(state.run_dir, "outline.md", outline)
    
    return {
        "needs_input": True,
        "output": outline,
        "output_path": str(outline_path),
    }


def _step_writer(state: PipelineState, log: callable) -> Dict[str, any]:
    """Writer步骤"""
    draft_path = state.run_dir / "draft.md"
    
    if state.draft:
        log("2/7 Writer: 使用已有首稿")
        draft = state.draft
    elif draft_path.exists():
        log("2/7 Writer: 从文件加载已有首稿")
        draft = draft_path.read_text(encoding="utf-8")
        state.draft = draft
    else:
        log("2/7 Writer: 生成首稿...")
        llm_runtime = state.llm_runtime()
        if state.enable_search:
            log("🔎 Writer: 已启用网页搜索，将按需补充最新信息。")
        outline = state.outline
        if outline is None:
            outline = (state.run_dir / "outline.md").read_text(encoding="utf-8")
            state.outline = outline
        
        draft = agents.writer_agent(
            state.topic,
            outline,
            state.seed_context,
            lang=state.lang,
            target_words=state.target_words,
            enable_search=state.enable_search,
            event_logger=log,
            llm_runtime=llm_runtime,
        )
        state.draft = draft
        save_output(state.run_dir, "draft.md", draft)
    
    return {
        "needs_input": True,
        "output": draft,
        "output_path": str(draft_path),
    }


def _step_critic_plan(state: PipelineState, log: callable) -> Dict[str, any]:
    """Critic(Plan)步骤"""
    critique_plan_path = state.run_dir / "critique_plan.md"
    
    if state.critique_plan:
        log("3/7 Critic(Plan): 使用已有任务单")
        critique_plan = state.critique_plan
    elif critique_plan_path.exists():
        log("3/7 Critic(Plan): 从文件加载已有任务单")
        critique_plan = critique_plan_path.read_text(encoding="utf-8")
        state.critique_plan = critique_plan
    else:
        log("3/7 Critic(Plan): 生成任务单...")
        llm_runtime = state.llm_runtime()
        if state.enable_search:
            log("🔎 Critic(Plan): 已启用网页搜索，将按需进行事实核查。")
        draft = state.draft
        if draft is None:
            draft = (state.run_dir / "draft.md").read_text(encoding="utf-8")
            state.draft = draft
        
        critique_plan = agents.critic_agent(
            draft,
            source=state.seed_context,
            lang=state.lang,
            target_words=state.target_words,
            mode="plan",
            enable_search=state.enable_search,
            event_logger=log,
            llm_runtime=llm_runtime,
            role_key="critic_plan",
        )
        state.critique_plan = critique_plan
        save_output(state.run_dir, "critique_plan.md", critique_plan)
    
    state.critique_latest = critique_plan
    return {
        "needs_input": True,
        "output": critique_plan,
        "output_path": str(critique_plan_path),
    }


def _step_refiner_iter(state: PipelineState, log: callable, iter_idx: int) -> Dict[str, any]:
    node_id = f"refiner_iter{iter_idx}"
    if state.refinement_finished:
        reason = state.refinement_stop_reason or "已结束迭代"
        log(f"4/7 Refiner(Iter {iter_idx}): 跳过（{reason}）")
        return {"needs_input": False, "output": "", "node_id": node_id}

    refined_base = state.refined
    if refined_base is None:
        refined_path = state.run_dir / "refined.md"
        if refined_path.exists():
            refined_base = refined_path.read_text(encoding="utf-8")
        elif state.draft is not None:
            refined_base = state.draft
        else:
            refined_base = (state.run_dir / "draft.md").read_text(encoding="utf-8")

    critique_latest = state.critique_latest
    if critique_latest is None:
        critique_path = state.run_dir / "critique.md"
        if critique_path.exists():
            critique_latest = critique_path.read_text(encoding="utf-8")
        else:
            critique_latest = (state.run_dir / "critique_plan.md").read_text(encoding="utf-8")

    log(f"4/7 Refiner(Iter {iter_idx}): 执行任务单...")
    llm_runtime = state.llm_runtime()
    refined, refiner_report = agents.refiner_agent(
        refined_base,
        critique_latest,
        lang=state.lang,
        target_words=state.target_words,
        llm_runtime=llm_runtime,
    )

    output_path = save_output(state.run_dir, f"refined_iter{iter_idx}.md", refined)
    save_output(state.run_dir, "refined.md", refined)
    if refiner_report:
        save_output(state.run_dir, f"refiner_report_iter{iter_idx}.md", refiner_report)
        save_output(state.run_dir, "refiner_report.md", refiner_report)

    state.prev_refined = refined_base
    state.iteration = iter_idx
    state.refined = refined
    state.refiner_report = refiner_report

    return {
        "needs_input": True,
        "output": refined,
        "output_path": str(output_path),
        "node_id": node_id,
    }


def _step_critic_verify_iter(state: PipelineState, log: callable, iter_idx: int) -> Dict[str, any]:
    node_id = f"critic_verify_iter{iter_idx}"
    if state.refinement_finished:
        reason = state.refinement_stop_reason or "已结束迭代"
        log(f"4/7 Critic(Verify Iter {iter_idx}): 跳过（{reason}）")
        return {"needs_input": False, "output": "", "node_id": node_id}

    refined = state.refined
    if refined is None:
        refined_iter_path = state.run_dir / f"refined_iter{iter_idx}.md"
        if refined_iter_path.exists():
            refined = refined_iter_path.read_text(encoding="utf-8")
        else:
            refined = (state.run_dir / "refined.md").read_text(encoding="utf-8")

    critique_prev = state.critique_latest
    if critique_prev is None:
        critique_path = state.run_dir / "critique.md"
        if critique_path.exists():
            critique_prev = critique_path.read_text(encoding="utf-8")
        else:
            critique_prev = (state.run_dir / "critique_plan.md").read_text(encoding="utf-8")

    log(f"4/7 Critic(Verify Iter {iter_idx}): 验收...")
    llm_runtime = state.llm_runtime()
    critique_latest = agents.critic_agent(
        refined,
        source=state.seed_context,
        lang=state.lang,
        target_words=state.target_words,
        mode="verify",
        previous=critique_prev,
        report=state.refiner_report or "",
        llm_runtime=llm_runtime,
        role_key="critic_verify",
    )
    output_path = save_output(state.run_dir, f"critique_verify_iter{iter_idx}.md", critique_latest)
    save_output(state.run_dir, "critique.md", critique_latest)

    status = parse_critic_status(critique_latest)
    delta = diff_ratio(refined, state.prev_refined)
    log(f"Iter {iter_idx}: status={status} diff_ratio={delta:.3f}")

    state.iteration = iter_idx
    state.critique_latest = critique_latest

    if status == "PASS":
        state.refinement_finished = True
        state.refinement_stop_reason = "Critic 验收通过"
        log("Critic 验收通过，结束迭代。")
    elif should_stop_early(critique_latest, refined, state.prev_refined):
        state.refinement_finished = True
        state.refinement_stop_reason = "迭代收益递减或任务不明确"
        log("迭代收益递减或任务不明确，提前停止。")
    else:
        state.refinement_finished = False
        state.refinement_stop_reason = None

    return {
        "needs_input": True,
        "output": critique_latest,
        "output_path": str(output_path),
        "node_id": node_id,
    }


def _step_guided_rewriter(state: PipelineState, log: callable) -> Dict[str, any]:
    """Guided Rewriter步骤"""
    log("5/7 Guided Rewriter: 重写终稿...")
    llm_runtime = state.llm_runtime()
    
    outline = state.outline
    if outline is None:
        outline = (state.run_dir / "outline.md").read_text(encoding="utf-8")
    
    refined = state.refined
    if refined is None:
        refined = (state.run_dir / "refined.md").read_text(encoding="utf-8")
    
    critique_latest = state.critique_latest
    if critique_latest is None:
        critique_latest = (state.run_dir / "critique.md").read_text(encoding="utf-8")
    
    status = parse_critic_status(critique_latest)
    rewrite_hint = (
        "评审状态 PASS：以轻微润色为主，不做结构性调整或大幅重写。"
        if status == "PASS"
        else "评审状态 NEED_FIX：保持结构的前提下优先修复关键问题。"
    )

    guided = agents.guided_rewriter_agent(
        refined,
        outline,
        f"{rewrite_hint}\n\n{critique_latest}",
        lang=state.lang,
        target_words=state.target_words,
        llm_runtime=llm_runtime,
    )

    target_words = state.target_words
    if target_words:
        tolerance = _word_tolerance()
        min_words, max_words = word_bounds(target_words, tolerance)
        max_adjust_iters = 2
        for adjust_idx in range(1, max_adjust_iters + 1):
            wc = count_words(guided, lang=state.lang)
            if min_words <= wc <= max_words:
                log(f"字数达标：{wc}（目标 {target_words}，范围 {min_words}-{max_words}）")
                break
            direction = "扩写" if wc < min_words else "压缩"
            log(f"字数偏离：{wc}，执行长度{direction}修正...")
            length_hint = (
                f"当前字数 {wc}，目标 {target_words}，允许范围 {min_words}-{max_words}。"
                f"请仅做长度{direction}微调，不改变结构与事实。"
            )
            guided = agents.guided_rewriter_agent(
                guided,
                outline,
                f"{length_hint}\n\n{critique_latest}",
                lang=state.lang,
                target_words=target_words,
                llm_runtime=llm_runtime,
            )
            save_output(state.run_dir, f"guided_length_adjust_{adjust_idx}.md", guided)

    state.guided = guided
    output_path = save_output(state.run_dir, "guided.md", guided)
    return {
        "needs_input": True,
        "output": guided,
        "output_path": str(output_path),
        "node_id": "guided",
    }


def _step_diagram(state: PipelineState, log: callable) -> Dict[str, any]:
    """Diagram Planner步骤"""
    if not state.enable_diagram:
        return {"needs_input": False, "output": "", "node_id": "diagram"}
    
    log("6/7 Diagram Planner: 图示建议...")
    llm_runtime = state.llm_runtime()
    guided = state.guided
    if guided is None:
        guided = (state.run_dir / "guided.md").read_text(encoding="utf-8")
    
    diagram_notes = agents.diagram_agent(guided, lang=state.lang, llm_runtime=llm_runtime)
    state.diagram_notes = diagram_notes
    if diagram_notes:
        output_path = save_output(state.run_dir, "diagrams.md", diagram_notes)
        return {
            "needs_input": True,
            "output": diagram_notes,
            "output_path": str(output_path),
            "node_id": "diagram",
        }
    return {"needs_input": False, "output": "", "node_id": "diagram"}


def _step_final(state: PipelineState, log: callable) -> Dict[str, any]:
    """最终输出步骤"""
    log("7/7 Final: 生成最终输出...")
    
    guided = state.guided
    if guided is None:
        guided = (state.run_dir / "guided.md").read_text(encoding="utf-8")
    
    diagram_notes = state.diagram_notes
    if diagram_notes is None and state.enable_diagram:
        diagram_path = state.run_dir / "diagrams.md"
        if diagram_path.exists():
            diagram_notes = diagram_path.read_text(encoding="utf-8")
    
    body_parts = [guided]
    final_body = "\n\n".join(body_parts)
    
    if state.artifacts:
        final_body, _ = insert_artifacts(final_body, state.artifacts)
    
    final_body, _ = sanitize_image_paths(final_body, state.run_dir)
    
    cover = state.cover
    if not cover and not has_image(final_body):
        placeholder_img = get_placeholder_path(state.run_dir)
        final_body = final_body + f"\n\n## 占位图\n![占位图]({placeholder_img})"
        cover = str(placeholder_img)

    final_markdown = agents.add_frontmatter(title=state.title, cover=cover, body=final_body)
    final_path = save_output(state.run_dir, "final.md", final_markdown)

    publish_result: Dict[str, any] = {}
    if state.publish:
        log(f"📤 Publish: 开始推送到公众号草稿箱（主题 {state.theme_id}）...")
        publish_result = publish_article(final_markdown, theme_id=state.theme_id)
        state.publish_result = publish_result
        save_output(
            state.run_dir,
            "publish_result.json",
            json.dumps(publish_result, ensure_ascii=False, indent=2),
        )
        level, summary = _summarize_publish_result(publish_result)
        if level == "success":
            log(f"✅ Publish: {summary}")
        elif level == "error":
            log(f"❌ Publish: {summary}")
        elif level == "warning":
            log(f"⚠️ Publish: {summary}")
        else:
            log(f"ℹ️ Publish: {summary}")
    else:
        state.publish_result = {}

    return {
        "needs_input": True,
        "output": final_markdown,
        "output_path": str(final_path),
        "publish_result": publish_result,
        "node_id": "final",
    }
