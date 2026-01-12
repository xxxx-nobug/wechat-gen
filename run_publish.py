from __future__ import annotations

import argparse
import re
from pathlib import Path

from dotenv import load_dotenv

from src.publisher import publish_article


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Publish an existing Markdown file to WeChat via wenyan-mcp")
    parser.add_argument("--source", required=True, help="Markdown 文件路径（需包含 frontmatter）")
    parser.add_argument("--theme", default="default", help="wenyan-mcp 主题 ID，默认 default")
    parser.add_argument("--skip-validate", action="store_true", help="跳过 frontmatter/图片检查")
    return parser.parse_args()


def has_frontmatter(md: str) -> bool:
    stripped = md.lstrip()
    if not stripped.startswith("---"):
        return False
    parts = stripped.split("---", 2)
    if len(parts) < 3:
        return False
    return "title:" in parts[1]


def has_image(md: str) -> bool:
    return bool(re.search(r"!\[[^\]]*\]\(([^)]+)\)", md))


def main() -> None:
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)
    else:
        load_dotenv(override=False)

    args = parse_args()
    md_path = Path(args.source).expanduser()
    if not md_path.exists():
        raise FileNotFoundError(f"Markdown not found: {md_path}")

    content = md_path.read_text(encoding="utf-8")

    if not args.skip_validate:
        if not has_frontmatter(content):
            raise RuntimeError("Markdown 缺少 frontmatter（至少包含 title）。请先补充再发布。")
        if not has_image(content) and "cover:" not in content:
            raise RuntimeError("Markdown 缺少封面或正文图片。请补充 cover 或插入图片后发布。")

    result = publish_article(content, theme_id=args.theme)
    print("Publish result:", result)


if __name__ == "__main__":
    main()
