#!/usr/bin/env python3
"""
Interactive mode runner for WeChat article generation pipeline.
Allows user to review and edit each step's output before continuing.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import subprocess
from pathlib import Path
from typing import Optional

from dotenv import load_dotenv

from src.pipeline import run_pipeline_interactive, PipelineState


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Interactive mode for WeChat article generation")
    parser.add_argument("--prompt", type=str, help="生成所需的提示语")
    parser.add_argument("--prompt-file", type=str, help="从文件读取提示语内容")
    parser.add_argument("--source", type=str, help="已有的 Markdown/文本文件路径")
    parser.add_argument("--topic", type=str, help="选题/主题，不填则自动生成")
    parser.add_argument("--title", type=str, help="frontmatter 的标题（不填则根据 prompt 自动生成）")
    parser.add_argument("--cover", type=str, help="frontmatter 的封面图")
    parser.add_argument("--theme", type=str, default="default", help="wenyan-mcp 主题 ID")
    parser.add_argument("--publish", action="store_true", help="是否调用 wenyan-mcp 推送公众号草稿")
    parser.add_argument("--output", type=str, help="输出目录")
    parser.add_argument("--lang", type=str, default="zh", choices=["zh", "en"], help="输出语言")
    parser.add_argument("--target-words", type=int, help="期望正文字数")
    parser.add_argument("--max-iters", type=int, help="Critic↔Refiner 最大迭代轮数（默认 3）")
    parser.add_argument("--search", action="store_true", help="启用网页搜索")
    parser.add_argument("--no-diagram", action="store_true", help="跳过图示规划步骤")
    parser.add_argument("--resume", type=str, help="恢复中断的会话（传入会话目录路径）")
    return parser.parse_args()


def edit_content(content: str, editor: Optional[str] = None) -> str:
    """Open editor for user to edit content."""
    editor_cmd = editor or os.environ.get("EDITOR", "vim")
    
    with tempfile.NamedTemporaryFile(mode="w", suffix=".md", delete=False) as f:
        f.write(content)
        f.flush()
        temp_path = f.name
    
    try:
        subprocess.run([editor_cmd, temp_path], check=True)
        with open(temp_path, "r", encoding="utf-8") as rf:
            return rf.read()
    except Exception as e:
        print(f"Failed to open editor: {e}")
        print("Falling back to stdin input...")
        print("--- 编辑内容 (输入 :wq 保存并继续) ---")
        print(content)
        print("--- 编辑内容结束 ---")
        edited = []
        try:
            while True:
                line = input()
                if line.strip() == ":wq":
                    break
                edited.append(line)
        except EOFError:
            pass
        return "\n".join(edited) if edited else content
    finally:
        try:
            os.unlink(temp_path)
        except Exception:
            pass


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
    
    if not prompt_text and not args.source and not args.resume:
        print("Error: 必须提供 --prompt、--prompt-file、--source 或 --resume 参数")
        print("Usage: python run_interactive.py --prompt '你的提示语' 或 --prompt-file prompt.txt")
        sys.exit(1)
    
    output_dir = Path(args.output) if args.output else None

    def progress(msg: str) -> None:
        print(msg)

    state = None
    if args.resume:
        resume_dir = Path(args.resume)
        if not resume_dir.exists():
            print(f"Error: Resume directory not found: {resume_dir}")
            sys.exit(1)
        print(f"Resuming from: {resume_dir}")
        state = PipelineState.load(resume_dir)

    while True:
        result = run_pipeline_interactive(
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
            progress=progress,
            initial_state=state,
        )

        if result["status"] == "completed":
            print("\n" + "=" * 60)
            print("Pipeline completed!")
            print("=" * 60)
            print(f"Final Markdown: {result['final_path']}")
            if args.publish:
                print("Publish result:", result.get("publish_result"))
            break

        if result["status"] == "waiting_for_input":
            step_name = result["step_name"]
            step_output = result["step_output"]
            output_path = result["output_path"]

            print("\n" + "=" * 60)
            print(f"Step completed: {step_name}")
            print("=" * 60)
            print(f"Output file: {output_path}")
            print("\n--- Preview ---")
            print(step_output[:500] + "..." if len(step_output) > 500 else step_output)
            print("--- End of preview ---\n")

            print("\nOptions:")
            print("  [c] Continue - Use current output and continue")
            print("  [e] Edit - Edit current output")
            print("  [v] View - View full output")
            print("  [q] Quit - Save state and exit")

            choice = input("\nSelect [c/e/v/q]: ").strip().lower()

            if choice == "c":
                print("Continuing to next step...")
                state = result.get("state")
                continue

            elif choice == "e":
                print("\nOpening editor...")
                edited = edit_content(step_output)
                Path(output_path).write_text(edited, encoding="utf-8")
                print(f"Saved edited content to: {output_path}")
                state = result.get("state")
                if state:
                    state.outline = edited if "planner" in step_name.lower() else state.outline
                    state.draft = edited if "writer" in step_name.lower() else state.draft
                continue

            elif choice == "v":
                print("\n" + "=" * 60)
                print("Full output:")
                print("=" * 60)
                print(step_output)
                print("\n" + "=" * 60)
                continue

            elif choice == "q":
                print("\nSaving current state...")
                print(f"State saved to: {result['state_dir']}")
                print(f"To resume, run:")
                print(f"   python run_interactive.py --resume {result['state_dir']} --title \"{args.title}\"")
                break

            else:
                print("Invalid choice, please try again")
                continue

        if result["status"] == "error":
            print(f"\nError: {result.get('error')}")
            break


if __name__ == "__main__":
    main()
