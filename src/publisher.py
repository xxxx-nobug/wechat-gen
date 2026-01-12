from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
from typing import Any, Dict, Optional

from dotenv import load_dotenv


def _default_mcp_path() -> Path:
    return Path(__file__).resolve().parent.parent / "mcp" / "wenyan-mcp" / "dist" / "index.js"


def _run_mcp(payload: Dict[str, Any], mcp_path: Optional[Path] = None, timeout: int = 180) -> Dict[str, Any]:
    server = mcp_path or _default_mcp_path()
    if not server.exists():
        raise FileNotFoundError(f"MCP server not found: {server}")

    proc = subprocess.Popen(
        ["node", str(server)],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    body = json.dumps(payload) + "\n"
    stdout, stderr = proc.communicate(body, timeout=timeout)

    def parse_json_stream(stream: str) -> Optional[Dict[str, Any]]:
        for line in stream.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                return json.loads(line)
            except json.JSONDecodeError:
                continue
        return None

    response = parse_json_stream(stdout) or parse_json_stream(stderr) or {}
    response["stdout"] = stdout
    response["stderr"] = stderr
    response["returncode"] = proc.returncode
    return response


def list_themes(mcp_path: Optional[Path] = None) -> Dict[str, Any]:
    payload = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    return _run_mcp(payload, mcp_path=mcp_path)


def publish_article(markdown: str, theme_id: str = "default", mcp_path: Optional[Path] = None) -> Dict[str, Any]:
    # Ensure .env is loaded (in case caller环境未加载)
    env_path = Path(__file__).resolve().parent.parent / ".env"
    if env_path.exists():
        load_dotenv(dotenv_path=env_path, override=True)
    else:
        load_dotenv(override=True)

    if not os.getenv("WECHAT_APP_ID") or not os.getenv("WECHAT_APP_SECRET"):
        raise RuntimeError("WECHAT_APP_ID and WECHAT_APP_SECRET are required for publishing")

    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "publish_article",
            "arguments": {"content": markdown, "theme_id": theme_id},
        },
    }
    return _run_mcp(payload, mcp_path=mcp_path)
