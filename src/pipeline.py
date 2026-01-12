from __future__ import annotations

import datetime as dt
import difflib
import base64
import os
import re
from pathlib import Path
from typing import Dict, Optional, List, Tuple

from dotenv import load_dotenv

from . import agents
from .image_generator import generate_images_from_notes
from .publisher import publish_article
from .web_search_mcp import clear_search_references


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
    patterns = [
        r"\[STATUS\]\s*(PASS|NEED_FIX)",
        r"STATUS\s*[:：]?\s*(PASS|NEED_FIX)",
        r"状态\s*[:：]\s*(PASS|NEED_FIX)",
    ]
    for pattern in patterns:
        match = re.search(pattern, text, flags=re.IGNORECASE)
        if match:
            return match.group(1).upper()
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
    title: str,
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
    search_engines: Optional[str] = None,
    enable_diagram: bool = True,
    enable_image_gen: bool = False,
    image_mcp_path: Path | None = None,
    progress: Optional[callable] = None,
) -> PipelineResult:
    def log(msg: str) -> None:
        if progress:
            progress(msg)
        else:
            print(msg)

    output_root = output_dir or Path(__file__).resolve().parent.parent / "output"
    timestamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    run_dir = output_root / f"run-{timestamp}"
    seed_context = read_source(source_path, prompt)
    if enable_search:
        clear_search_references()
    artifacts: List[Dict[str, str]] = []
    if source_path:
        artifacts = extract_artifacts_from_source(seed_context, Path(source_path).parent)

    log("🧭 1/7 Planner: 生成大纲...")
    outline = agents.plan_agent(topic, seed_context, lang=lang)
    log("✍️  2/7 Writer: 生成首稿...")
    draft = agents.writer_agent(
        topic,
        outline,
        seed_context,
        lang=lang,
        target_words=target_words,
        enable_search=enable_search,
        search_engines=search_engines,
    )
    log("🔍 3/7 Critic(Plan): 生成任务单...")
    critique_plan = agents.critic_agent(
        draft,
        source=seed_context,
        lang=lang,
        target_words=target_words,
        mode="plan",
        enable_search=enable_search,
        search_engines=search_engines,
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

    for iter_idx in range(1, max_iters + 1):
        log(f"🧹 4/7 Refiner(Iter {iter_idx}): 执行任务单...")
        refined, refiner_report = agents.refiner_agent(
            refined,
            critique_latest,
            lang=lang,
            target_words=target_words,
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

    log("🧭 5/7 Guided Rewriter: 重写终稿...")
    guided = agents.guided_rewriter_agent(
        refined,
        outline,
        f"{rewrite_hint}\n\n{critique_latest}",
        lang=lang,
        target_words=target_words,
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
            )
            save_output(run_dir, f"guided_length_adjust_{adjust_idx}.md", guided)
    log("🖼️ 6/7 Diagram Planner: 图示建议...")
    diagram_notes = agents.diagram_agent(guided, lang=lang) if enable_diagram else ""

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

    save_output(run_dir, "outline.md", outline)
    save_output(run_dir, "draft.md", draft)
    save_output(run_dir, "critique.md", critique_latest)
    if last_refiner_report:
        save_output(run_dir, "refiner_report.md", last_refiner_report)
    save_output(run_dir, "refined.md", refined)
    save_output(run_dir, "guided.md", guided)
    if diagram_notes:
        save_output(run_dir, "diagrams.md", diagram_notes)
    final_path = save_output(run_dir, "final.md", final_markdown)

    publish_result = {}
    if publish:
        publish_result = publish_article(final_markdown, theme_id=theme_id)
        save_output(run_dir, "publish_result.json", str(publish_result))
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
