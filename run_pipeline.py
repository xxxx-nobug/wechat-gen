from __future__ import annotations

import argparse
from pathlib import Path

from dotenv import load_dotenv

from src.pipeline import run_pipeline


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DeepSeek multi-agent pipeline for WeChat articles")
    parser.add_argument("--prompt", type=str, help="生成所需的提示语")
    parser.add_argument("--prompt-file", type=str, help="从文件读取提示语内容")
    parser.add_argument("--source", type=str, help="已有的 Markdown/文本文件路径")
    parser.add_argument("--topic", type=str, help="选题/主题，不填则自动生成")
    parser.add_argument("--title", type=str, help="frontmatter 的标题（不填则根据 prompt 自动生成）")
    parser.add_argument("--cover", type=str, help="frontmatter 的封面图（可选）")
    parser.add_argument("--theme", type=str, default="default", help="wenyan-mcp 主题 ID，默认 default")
    parser.add_argument("--publish", action="store_true", help="是否调用 wenyan-mcp 推送公众号草稿")
    parser.add_argument("--output", type=str, help="输出目录（默认 ccblog-deepseek/output）")
    parser.add_argument("--lang", type=str, default="zh", choices=["zh", "en"], help="输出语言，默认中文")
    parser.add_argument("--target-words", type=int, help="期望正文字数（约值，上下浮动 10%）")
    parser.add_argument("--max-iters", type=int, help="Critic↔Refiner 最大迭代轮数（默认 3）")
    parser.add_argument("--search", action="store_true", help="启用网页搜索（使用 Tavily API）")
    parser.add_argument("--no-diagram", action="store_true", help="跳过图示规划步骤")
    parser.add_argument("--generate-images", action="store_true", help="图片生成功能暂时停用（保留图示文本）")
    parser.add_argument("--no-progress", action="store_true", help="不打印进度")
    return parser.parse_args()


def main() -> None:
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)
    else:
        load_dotenv(override=False)

    args = parse_args()
    
    prompt_text = args.prompt
    if args.prompt_file:
        prompt_text = Path(args.prompt_file).read_text(encoding="utf-8")
    
    if not prompt_text and not args.source:
        print("Error: 必须提供 --prompt、--prompt-file 或 --source 参数")
        print("Usage: python run_pipeline.py --prompt '你的提示语' 或 --prompt-file prompt.txt")
        return
    
    output_dir = Path(args.output) if args.output else None

    def progress(msg: str) -> None:
        if args.no_progress:
            return
        print(msg)

    result = run_pipeline(
        topic=args.topic,
        title=args.title,
        prompt=prompt_text,
        source_path=args.source,
        cover=args.cover,
        publish=args.publish,
        theme_id=args.theme,
        output_dir=output_dir,
        lang=args.lang,
        target_words=args.target_words,
        max_iters=args.max_iters,
        enable_search=args.search,
        enable_diagram=not args.no_diagram,
        enable_image_gen=args.generate_images,
        progress=progress,
    )

    print("Pipeline completed.")
    print(f"Final Markdown: {result['final_path']}")
    if args.publish:
        print("Publish result:", result.get("publish_result"))
    else:
        print("Publish skipped (use --publish to enable).")


if __name__ == "__main__":
    main()
