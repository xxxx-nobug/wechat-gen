from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import requests


def _extract_prompts(diagram_notes: str) -> List[str]:
    prompts: List[str] = []
    for line in diagram_notes.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("-"):
            cleaned = re.sub(r"^-+\s*", "", line)
            if cleaned:
                prompts.append(cleaned)
    if not prompts and diagram_notes.strip():
        prompts.append(diagram_notes.strip())
    return prompts


def call_omni_adapter(prompt: str, ratio: str = "2:3", platform: Optional[str] = None) -> List[str]:
    """
    Call Omni-Adapter MCP (HTTP) draw_image tool.
    Requires the Omni-Adapter server running and browser plugin connected.
    """
    mcp_url = os.getenv("OMNI_MCP_URL", "http://localhost:8081/mcp")
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {
            "name": "draw_image",
            "arguments": {"prompt": prompt, "ratio": ratio},
        },
    }
    if platform:
        payload["params"]["arguments"]["platform"] = platform

    resp = requests.post(mcp_url, json=payload, timeout=300)
    resp.raise_for_status()
    data = resp.json()
    if "error" in data:
        raise RuntimeError(f"Omni-Adapter error: {data['error']}")
    result = data.get("result", {})
    if result.get("status") != "success":
        raise RuntimeError(f"Omni-Adapter status error: {result}")
    urls = result.get("image_urls") or []
    return urls


def download_image(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    r = requests.get(url, stream=True, timeout=120)
    r.raise_for_status()
    with open(dest, "wb") as f:
        for chunk in r.iter_content(chunk_size=8192):
            if chunk:
                f.write(chunk)


def generate_images_from_notes(
    diagram_notes: str,
    output_dir: Path,
    mcp_path: Optional[Path] = None,  # kept for compatibility, unused now
    ratio: str = "2:3",
    platform: Optional[str] = None,
) -> List[Dict[str, Any]]:
    output_dir.mkdir(parents=True, exist_ok=True)
    prompts = _extract_prompts(diagram_notes)
    results: List[Dict[str, Any]] = []

    for idx, prompt in enumerate(prompts, start=1):
        urls = call_omni_adapter(prompt, ratio=ratio, platform=platform)
        if not urls:
            results.append({"prompt": prompt, "save_path": "", "response": {"status": "error", "message": "no urls"}})
            continue
        first_url = urls[0]
        img_path = output_dir / f"diagram-{idx}.png"
        download_image(first_url, img_path)
        results.append(
            {
                "prompt": prompt,
                "save_path": str(img_path.resolve()),
                "response": {"status": "success", "image_urls": urls},
            }
        )
    return results
