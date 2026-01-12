from __future__ import annotations

import argparse
import os
import subprocess
import time
from urllib.parse import urlparse
from pathlib import Path

from dotenv import load_dotenv

from src.pipeline import run_pipeline
from src.web_search_mcp import WebSearchClient


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="DeepSeek multi-agent pipeline for WeChat articles")
    parser.add_argument("--prompt", type=str, help="生成所需的提示语（若未提供 source 文件）")
    parser.add_argument("--prompt-file", type=str, help="从文件读取提示语内容")
    parser.add_argument("--source", type=str, help="已有的 Markdown/文本文件路径")
    parser.add_argument("--topic", type=str, help="选题/主题，不填则等于标题")
    parser.add_argument("--title", type=str, required=True, help="frontmatter 的标题")
    parser.add_argument("--cover", type=str, help="frontmatter 的封面图（可选）")
    parser.add_argument("--theme", type=str, default="default", help="wenyan-mcp 主题 ID，默认 default")
    parser.add_argument("--publish", action="store_true", help="是否调用 wenyan-mcp 推送公众号草稿")
    parser.add_argument("--output", type=str, help="输出目录（默认 ccblog-deepseek/output）")
    parser.add_argument("--lang", type=str, default="zh", choices=["zh", "en"], help="输出语言，默认中文")
    parser.add_argument("--target-words", type=int, help="期望正文字数（约值，上下浮动 10%）")
    parser.add_argument("--max-iters", type=int, help="Critic↔Refiner 最大迭代轮数（默认 3）")
    parser.add_argument("--search", action="store_true", help="启用 MCP 网页搜索（由智能体自行决定是否调用）")
    parser.add_argument(
        "--search-engine",
        type=str,
        help="指定搜索引擎（逗号分隔）：baidu,bing,linuxdo,csdn,duckduckgo,exa,brave,juejin",
    )
    parser.add_argument("--no-diagram", action="store_true", help="跳过图示规划步骤")
    parser.add_argument("--generate-images", action="store_true", help="图片生成功能暂时停用（保留图示文本）")
    parser.add_argument("--no-progress", action="store_true", help="不打印进度")
    return parser.parse_args()


def _websearch_url() -> str:
    return os.getenv("WEBSEARCH_MCP_URL", "http://localhost:3000/mcp")


def _parse_websearch_host_port(url: str) -> tuple[str, int]:
    parsed = urlparse(url)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    return host, port


def _ensure_search_mcp(
    output_dir: Path,
    enabled: bool,
) -> tuple[subprocess.Popen | None, Path | None, object | None]:
    if not enabled:
        return None, None, None

    url = _websearch_url()
    host, port = _parse_websearch_host_port(url)
    client = WebSearchClient(url)

    try:
        client.initialize()
        print(f"🔎 MCP search server ready: {url}")
        return None, None, None
    except Exception:
        pass

    if host not in {"localhost", "127.0.0.1"}:
        raise RuntimeError(f"WEBSEARCH_MCP_URL 不可达，请先启动远程服务：{url}")

    mcp_dir = Path(__file__).resolve().parent / "mcp" / "open-webSearch-main"
    if not mcp_dir.exists():
        raise RuntimeError(f"open-webSearch 未找到：{mcp_dir}")

    build_path = mcp_dir / "build" / "index.js"
    if not build_path.exists():
        raise RuntimeError(
            "open-webSearch 未构建，请先执行："
            f"cd {mcp_dir} && npm install && npm run build"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    timestamp = time.strftime("%Y%m%d-%H%M%S")
    log_path = output_dir / f"search-mcp-{timestamp}.log"
    env = os.environ.copy()
    env["MODE"] = "http"
    env["PORT"] = str(port)
    env.setdefault("ENABLE_CORS", "true")
    print(f"🚀 Starting open-webSearch MCP (MODE=http PORT={port})...")
    log_handle = log_path.open("w", encoding="utf-8")
    log_handle = log_path.open("w", encoding="utf-8")
    process = subprocess.Popen(
        ["npm", "run", "start"],
        cwd=mcp_dir,
        env=env,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        text=True,
    )

    # Wait for server to be ready
    for _ in range(20):
        time.sleep(0.5)
        try:
            client.initialize()
            print(f"🔎 MCP search server started: {url} (log: {log_path})")
            return process, log_path, log_handle
        except Exception:
            continue

    process.terminate()
    log_handle.close()
    raise RuntimeError(f"open-webSearch 启动失败，请检查日志：{log_path}")


def _shutdown_search_mcp(process: subprocess.Popen | None, log_handle: object | None) -> None:
    if not process:
        return
    process.terminate()
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        process.kill()
    if log_handle:
        try:
            log_handle.close()
        except Exception:
            pass


def main() -> None:
    # 确保 .env 加载（发布需要微信凭证）
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=False)
    else:
        load_dotenv(override=False)

    args = parse_args()
    topic = args.topic or args.title
    output_dir = Path(args.output) if args.output else None

    prompt_text = args.prompt
    if args.prompt_file:
        prompt_text = Path(args.prompt_file).read_text(encoding="utf-8")

    def progress(msg: str) -> None:
        if args.no_progress:
            return
        print(msg)

    mcp_process = None
    mcp_log_handle = None
    if args.search:
        resolved_output = output_dir or (Path(__file__).resolve().parent / "output")
        mcp_process, _, mcp_log_handle = _ensure_search_mcp(resolved_output, enabled=True)

    try:
        result = run_pipeline(
            topic=topic,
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
            search_engines=args.search_engine,
            enable_diagram=not args.no_diagram,
            enable_image_gen=args.generate_images,
            progress=progress,
        )
    finally:
        _shutdown_search_mcp(mcp_process, mcp_log_handle)

    print("✅ Pipeline completed.")
    print(f"Final Markdown: {result['final_path']}")
    if args.publish:
        print("Publish result:", result.get("publish_result"))
    else:
        print("Publish skipped (use --publish to enable).")


if __name__ == "__main__":
    main()
