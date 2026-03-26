"""
FastAPI backend server for WeChat article generation pipeline.
Provides REST API and WebSocket endpoints for real-time progress updates.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import uuid
import signal
import inspect
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Any
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.pipeline import run_pipeline
from src.publisher import get_theme_options

running_tasks: Dict[str, asyncio.Task] = {}
active_connections: Dict[str, List[WebSocket]] = {}
pipeline_status: Dict[str, Dict[str, Any]] = {}
pipeline_requests: Dict[str, "PipelineRequest"] = {}
EXECUTION_STALE_ERROR = "PIPELINE_EXECUTION_STALE"
EXECUTION_STOPPED_ERROR = "PIPELINE_STOPPED"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.event_loop = asyncio.get_running_loop()
    print(f"[API][lifespan] event loop ready pid={os.getpid()}", flush=True)
    yield
    for task in running_tasks.values():
        task.cancel()
    for run_id in list(running_tasks.keys()):
        try:
            del running_tasks[run_id]
        except:
            pass


app = FastAPI(title="WeChat Article Generator API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class PipelineRequest(BaseModel):
    title: Optional[str] = None
    topic: Optional[str] = None
    prompt: Optional[str] = None
    source_path: Optional[str] = None
    cover: Optional[str] = None
    theme: str = "default"
    publish: bool = False
    lang: str = "zh"
    target_words: Optional[int] = None
    max_iters: int = 3
    enable_search: bool = False
    enable_diagram: bool = True
    auto_title: bool = False
    interactive: bool = False
    model_configs: List[Dict[str, Any]] = Field(default_factory=list)
    default_model_id: Optional[str] = None
    agent_models: Dict[str, str] = Field(default_factory=dict)


class PipelineResponse(BaseModel):
    run_id: str
    status: str
    message: str


class ContinueRequest(BaseModel):
    edited_content: Optional[str] = None


class ModelTestRequest(BaseModel):
    id: Optional[str] = None
    name: Optional[str] = None
    provider: Optional[str] = None
    base_url: Optional[str] = None
    api_key: Optional[str] = None
    model: str


class NodeStatus(BaseModel):
    node_id: str
    node_name: str
    status: str
    output: Optional[str] = None
    timestamp: str


interactive_states: Dict[str, Any] = {}


def _to_opt_str(value: Any) -> Optional[str]:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _to_bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off", ""}:
        return False
    return default


def _to_int(value: Any, default: int) -> int:
    if value is None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_opt_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    try:
        return int(text)
    except ValueError:
        return None


def _parse_json_field(value: Any, default: Any) -> Any:
    if value is None:
        return default
    if isinstance(value, (dict, list)):
        return value
    text = str(value).strip()
    if not text:
        return default
    try:
        return json.loads(text)
    except Exception:
        return default


def _normalize_model_configs(model_configs: Any) -> List[Dict[str, Any]]:
    if not isinstance(model_configs, list):
        return []
    normalized: List[Dict[str, Any]] = []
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


def _sanitize_model_configs(model_configs: Any) -> List[Dict[str, Any]]:
    sanitized: List[Dict[str, Any]] = []
    for item in _normalize_model_configs(model_configs):
        row = {
            "id": item["id"],
            "name": item["name"],
            "provider": item["provider"],
            "base_url": item["base_url"],
            "model": item["model"],
        }
        if item.get("api_key"):
            row["api_key_set"] = True
        sanitized.append(row)
    return sanitized


def _normalize_agent_models(agent_models: Any, valid_ids: Optional[set[str]] = None) -> Dict[str, str]:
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


def _sanitize_pipeline_request_payload(request_data: Dict[str, Any]) -> Dict[str, Any]:
    payload = dict(request_data)
    normalized_configs = _normalize_model_configs(payload.get("model_configs"))
    valid_ids = {cfg["id"] for cfg in normalized_configs}
    payload["model_configs"] = _sanitize_model_configs(normalized_configs)
    default_model_id = str(payload.get("default_model_id") or "").strip()
    if default_model_id not in valid_ids:
        default_model_id = normalized_configs[0]["id"] if normalized_configs else None
    payload["default_model_id"] = default_model_id
    payload["agent_models"] = _normalize_agent_models(payload.get("agent_models"), valid_ids=valid_ids)
    return payload


def _safe_filename(name: str, default_name: str) -> str:
    cleaned = Path(name or "").name
    return cleaned or default_name


def _is_upload_file(value: Any) -> bool:
    return value is not None and hasattr(value, "filename") and hasattr(value, "read")


async def _save_upload_file(upload: Any, directory: Path, prefix: str) -> Optional[Path]:
    filename = getattr(upload, "filename", None)
    if not filename:
        return None
    directory.mkdir(parents=True, exist_ok=True)
    safe_name = _safe_filename(str(filename), f"{prefix}.bin")
    ext = Path(safe_name).suffix
    target = directory / f"{prefix}{ext}"
    data = await upload.read()
    if not data:
        return None
    target.write_bytes(data)
    close_result = upload.close() if hasattr(upload, "close") else None
    if inspect.isawaitable(close_result):
        await close_result
    return target.resolve()


async def _build_pipeline_request(http_request: Request, run_id: str) -> tuple[PipelineRequest, Dict[str, Any]]:
    content_type = (http_request.headers.get("content-type") or "").lower()

    if "multipart/form-data" not in content_type:
        payload = await http_request.json()
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="Invalid JSON request body")
        payload["model_configs"] = _normalize_model_configs(payload.get("model_configs"))
        payload["agent_models"] = _normalize_agent_models(payload.get("agent_models"))
        payload["default_model_id"] = _to_opt_str(payload.get("default_model_id"))
        return PipelineRequest(**payload), {}

    try:
        form = await http_request.form()
    except AssertionError as exc:
        raise HTTPException(
            status_code=500,
            detail="Missing dependency: python-multipart. Please install it with `pip install python-multipart`.",
        ) from exc
    output_dir = Path(__file__).resolve().parent / "output" / f"run-{run_id}"
    uploads_dir = output_dir / "uploads"

    source_file = form.get("source_file")
    cover_file = form.get("cover_file")

    source_path = _to_opt_str(form.get("source_path"))
    cover_path = _to_opt_str(form.get("cover"))
    source_filename: Optional[str] = None
    cover_filename: Optional[str] = None

    if _is_upload_file(source_file) and getattr(source_file, "filename", None):
        source_filename = _safe_filename(str(getattr(source_file, "filename", "")), "source.md")
        saved_source = await _save_upload_file(source_file, uploads_dir, "source")
        if saved_source:
            source_path = str(saved_source)

    if _is_upload_file(cover_file) and getattr(cover_file, "filename", None):
        cover_filename = _safe_filename(str(getattr(cover_file, "filename", "")), "cover.png")
        saved_cover = await _save_upload_file(cover_file, uploads_dir, "cover")
        if saved_cover:
            cover_path = str(saved_cover)

    print(
        f"[API][upload] run_id={run_id} source={source_filename or '-'} -> {source_path or '-'} "
        f"cover={cover_filename or '-'} -> {cover_path or '-'}",
        flush=True,
    )

    payload: Dict[str, Any] = {
        "title": _to_opt_str(form.get("title")),
        "topic": _to_opt_str(form.get("topic")),
        "prompt": _to_opt_str(form.get("prompt")),
        "source_path": source_path,
        "cover": cover_path,
        "theme": _to_opt_str(form.get("theme")) or "default",
        "publish": _to_bool(form.get("publish"), False),
        "lang": _to_opt_str(form.get("lang")) or "zh",
        "target_words": _to_opt_int(form.get("target_words")),
        "max_iters": max(1, _to_int(form.get("max_iters"), 3)),
        "enable_search": _to_bool(form.get("enable_search"), False),
        "enable_diagram": _to_bool(form.get("enable_diagram"), True),
        "auto_title": _to_bool(form.get("auto_title"), False),
        "interactive": _to_bool(form.get("interactive"), False),
        "model_configs": _normalize_model_configs(_parse_json_field(form.get("model_configs"), [])),
        "default_model_id": _to_opt_str(form.get("default_model_id")),
        "agent_models": _normalize_agent_models(_parse_json_field(form.get("agent_models"), {})),
    }
    request_meta = {
        "source_filename": source_filename,
        "cover_filename": cover_filename,
    }
    return PipelineRequest(**payload), request_meta


def _sync_edited_content_to_state(state: Any, output_path: str, edited_content: str) -> None:
    """Keep interactive in-memory state aligned with user-edited step outputs."""
    path_obj = Path(output_path)
    filename = path_obj.name
    if filename == "outline.md":
        state.outline = edited_content
    elif filename == "draft.md":
        state.draft = edited_content
    elif filename == "critique_plan.md":
        state.critique_plan = edited_content
        state.critique_latest = edited_content
    elif filename == "refined.md":
        state.refined = edited_content
    elif re.match(r"refined_iter\d+\.md$", filename):
        state.refined = edited_content
        (path_obj.parent / "refined.md").write_text(edited_content, encoding="utf-8")
    elif filename == "critique.md":
        state.critique_latest = edited_content
    elif re.match(r"critique_verify_iter\d+\.md$", filename):
        state.critique_latest = edited_content
        (path_obj.parent / "critique.md").write_text(edited_content, encoding="utf-8")
    elif filename == "guided.md":
        state.guided = edited_content
    elif filename == "diagrams.md":
        state.diagram_notes = edited_content


def _recover_run_from_disk(run_id: str) -> bool:
    run_dir = Path(__file__).resolve().parent / "output" / f"run-{run_id}"
    if not run_dir.exists() or not run_dir.is_dir():
        return False

    recovered_request: Optional[PipelineRequest] = None

    state_file = run_dir / ".pipeline_state.json"
    if state_file.exists():
        try:
            from src.pipeline import PipelineState

            state = PipelineState.load(run_dir)
            interactive_states[run_id] = state
            recovered_request = PipelineRequest(
                title=state.title,
                topic=state.topic,
                prompt=state.seed_context,
                source_path=None,
                cover=state.cover,
                theme=state.theme_id or "default",
                publish=bool(state.publish),
                lang=state.lang or "zh",
                target_words=state.target_words,
                max_iters=max(1, int(state.max_iters or 3)),
                enable_search=bool(state.enable_search),
                enable_diagram=bool(state.enable_diagram),
                auto_title=False,
                interactive=True,
                model_configs=_normalize_model_configs(getattr(state, "model_configs", [])),
                default_model_id=_to_opt_str(getattr(state, "default_model_id", None)),
                agent_models=_normalize_agent_models(getattr(state, "agent_models", {})),
            )
        except Exception:
            recovered_request = None

    if recovered_request is None:
        meta_file = run_dir / ".pipeline_meta.json"
        if meta_file.exists():
            try:
                meta = json.loads(meta_file.read_text(encoding="utf-8"))
                if isinstance(meta, dict):
                    recovered_request = PipelineRequest(
                        title=_to_opt_str(meta.get("title")),
                        topic=_to_opt_str(meta.get("topic")),
                        prompt=_to_opt_str(meta.get("prompt")) or _to_opt_str(meta.get("seed_context")),
                        source_path=_to_opt_str(meta.get("source_path")),
                        cover=_to_opt_str(meta.get("cover")),
                        theme=_to_opt_str(meta.get("theme_id")) or _to_opt_str(meta.get("theme")) or "default",
                        publish=_to_bool(meta.get("publish"), False),
                        lang=_to_opt_str(meta.get("lang")) or "zh",
                        target_words=_to_opt_int(meta.get("target_words")),
                        max_iters=max(1, _to_int(meta.get("max_iters"), 3)),
                        enable_search=_to_bool(meta.get("enable_search"), False),
                        enable_diagram=_to_bool(meta.get("enable_diagram"), True),
                        auto_title=_to_bool(meta.get("auto_title"), False),
                        interactive=_to_bool(meta.get("interactive"), False),
                        model_configs=_normalize_model_configs(meta.get("model_configs")),
                        default_model_id=_to_opt_str(meta.get("default_model_id")),
                        agent_models=_normalize_agent_models(meta.get("agent_models")),
                    )
            except Exception:
                recovered_request = None

    if recovered_request is None:
        fallback_seed = ""
        for candidate in ["guided.md", "refined.md", "draft.md", "outline.md", "final.md"]:
            path = run_dir / candidate
            if path.exists():
                try:
                    fallback_seed = path.read_text(encoding="utf-8")[:20000]
                    break
                except Exception:
                    continue
        if fallback_seed:
            recovered_request = PipelineRequest(
                title=None,
                topic="Recovered Task",
                prompt=fallback_seed,
                source_path=None,
                cover=None,
                theme="default",
                publish=False,
                lang="zh",
                target_words=None,
                max_iters=3,
                enable_search=False,
                enable_diagram=(run_dir / "diagrams.md").exists(),
                auto_title=False,
                interactive=False,
                model_configs=[],
                default_model_id=None,
                agent_models={},
            )

    if recovered_request is None:
        return False

    request_payload = recovered_request.model_dump()
    request_payload = _sanitize_pipeline_request_payload(request_payload)
    nodes_snapshot = _build_nodes_snapshot_from_run_dir(run_dir, request_payload)

    pipeline_status[run_id] = {
        "status": "stopped",
        "nodes": nodes_snapshot,
        "created_at": datetime.now().isoformat(),
        "request": request_payload,
        "server_pid": os.getpid(),
        "recovered_from_disk": True,
        "execution_id": None,
    }
    pipeline_requests[run_id] = recovered_request
    return True


def _new_execution_id() -> str:
    return uuid.uuid4().hex[:12]


def _collect_iteration_indices(run_dir: Path, prefix: str) -> List[int]:
    values: List[int] = []
    pattern = re.compile(rf"{re.escape(prefix)}(\d+)\.md$")
    for path in run_dir.glob(f"{prefix}*.md"):
        match = pattern.match(path.name)
        if match:
            values.append(int(match.group(1)))
    return sorted(set(values))


def _file_timestamp(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).isoformat()
    except Exception:
        return datetime.now().isoformat()


def _build_nodes_snapshot_from_run_dir(run_dir: Path, request_data: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    nodes: List[Dict[str, Any]] = []
    seen: set[str] = set()
    enable_diagram = True
    if isinstance(request_data, dict):
        enable_diagram = _to_bool(request_data.get("enable_diagram"), True)

    def add_node(
        node_id: str,
        node_name: str,
        order: int,
        message: str,
        *,
        iteration: Optional[int] = None,
        path: Optional[Path] = None,
    ) -> None:
        if node_id in seen:
            return
        seen.add(node_id)
        node: Dict[str, Any] = {
            "node_id": node_id,
            "node_name": node_name,
            "order": order,
            "status": "completed",
            "message": message,
            "timestamp": _file_timestamp(path) if path else datetime.now().isoformat(),
        }
        if iteration is not None:
            node["iteration"] = iteration
        nodes.append(node)

    outline = run_dir / "outline.md"
    if outline.exists():
        add_node("planner", "策划大纲", 1, "执行完成", path=outline)
    draft = run_dir / "draft.md"
    if draft.exists():
        add_node("writer", "生成首稿", 2, "执行完成", path=draft)
    critique_plan = run_dir / "critique_plan.md"
    if critique_plan.exists():
        add_node("critic_plan", "审稿任务单", 3, "执行完成", path=critique_plan)

    for idx in _collect_iteration_indices(run_dir, "refined_iter"):
        path = run_dir / f"refined_iter{idx}.md"
        add_node(f"refiner_iter{idx}", f"执行修改(第{idx}轮)", 4, "执行完成", iteration=idx, path=path)

    for idx in _collect_iteration_indices(run_dir, "critique_verify_iter"):
        path = run_dir / f"critique_verify_iter{idx}.md"
        add_node(f"critic_verify_iter{idx}", f"验收修改(第{idx}轮)", 5, "执行完成", iteration=idx, path=path)

    guided = run_dir / "guided.md"
    if guided.exists():
        add_node("guided", "终稿改写", 6, "执行完成", path=guided)
    diagrams = run_dir / "diagrams.md"
    if enable_diagram and diagrams.exists():
        add_node("diagram", "图示规划", 7, "执行完成", path=diagrams)
    final = run_dir / "final.md"
    if final.exists():
        add_node("final", "最终输出", 8, "执行完成", path=final)

    def _node_sort_key(item: Dict[str, Any]) -> tuple[int, int]:
        node_id = str(item.get("node_id", ""))
        iteration = int(item.get("iteration", 0) or 0)
        if node_id == "planner":
            return (10, iteration)
        if node_id == "writer":
            return (20, iteration)
        if node_id == "critic_plan":
            return (30, iteration)
        if node_id.startswith("refiner_iter"):
            return (40 + iteration * 2, iteration)
        if node_id.startswith("critic_verify_iter"):
            return (41 + iteration * 2, iteration)
        if node_id == "guided":
            return (100, iteration)
        if node_id == "diagram":
            return (110, iteration)
        if node_id == "final":
            return (120, iteration)
        return (int(item.get("order", 999) or 999), iteration)

    nodes.sort(key=_node_sort_key)
    return nodes


def _get_main_loop() -> Optional[asyncio.AbstractEventLoop]:
    return getattr(app.state, "event_loop", None)


def _remove_connection(run_id: str, websocket: WebSocket) -> None:
    if run_id not in active_connections:
        return
    if websocket in active_connections[run_id]:
        active_connections[run_id].remove(websocket)
    if not active_connections[run_id]:
        del active_connections[run_id]


def broadcast_message(run_id: str, message: dict):
    async def _send_all() -> None:
        if run_id not in active_connections:
            return
        stale: List[WebSocket] = []
        for connection in list(active_connections[run_id]):
            try:
                await connection.send_json(message)
            except Exception:
                stale.append(connection)
        for connection in stale:
            _remove_connection(run_id, connection)

    try:
        loop = asyncio.get_running_loop()
        loop.create_task(_send_all())
    except RuntimeError:
        loop = _get_main_loop()
        if loop and loop.is_running():
            asyncio.run_coroutine_threadsafe(_send_all(), loop)


def create_progress_callback(run_id: str, execution_id: Optional[str] = None):
    loop = _get_main_loop()

    def progress_callback(msg: str):
        run_state = pipeline_status.get(run_id, {})
        current_exec_id = run_state.get("execution_id")
        if execution_id and current_exec_id != execution_id:
            raise RuntimeError(EXECUTION_STALE_ERROR)
        if run_state.get("status") == "stopped":
            raise RuntimeError(EXECUTION_STOPPED_ERROR)

        log_info = parse_log_message(msg)
        node_info = parse_progress_message(msg)

        def _dispatch():
            if pipeline_status.get(run_id, {}).get("status") == "stopped":
                return

            if log_info:
                broadcast_message(run_id, {
                    "type": "log",
                    "run_id": run_id,
                    "message": log_info["message"],
                    "level": log_info["level"]
                })

            if node_info:
                if run_id in pipeline_status:
                    nodes = pipeline_status[run_id].setdefault("nodes", [])
                    if not nodes or (
                        nodes[-1].get("node_id") != node_info["node_id"]
                        or nodes[-1].get("message") != node_info["message"]
                    ):
                        nodes.append(node_info)
                    pipeline_status[run_id]["last_node_at"] = datetime.now().isoformat()

                print(
                    f"[PIPE][node] run_id={run_id} node={node_info['node_id']} status={node_info['status']}",
                    flush=True,
                )
                broadcast_message(run_id, {
                    "type": "node_update",
                    "run_id": run_id,
                    "node": node_info
                })
            elif "/7" in msg or "Iter" in msg:
                print(f"[PIPE][unparsed] run_id={run_id} msg={msg.strip()}", flush=True)

        if loop and loop.is_running():
            loop.call_soon_threadsafe(_dispatch)
        else:
            _dispatch()

    return progress_callback


def parse_log_message(msg: str) -> Optional[Dict[str, Any]]:
    if "✅" in msg:
        return {"message": msg.strip(), "level": "success"}
    elif "⚠️" in msg or "跳过" in msg:
        return {"message": msg.strip(), "level": "warning"}
    elif "❌" in msg or "错误" in msg or "失败" in msg:
        return {"message": msg.strip(), "level": "error"}
    elif "🔍" in msg or "🔎" in msg or "🧹" in msg:
        return {"message": msg.strip(), "level": "running"}
    elif "⏳" in msg or "..." in msg:
        return {"message": msg.strip(), "level": "running"}
    elif "publish" in msg.lower() or "发布" in msg or "推送" in msg or "草稿箱" in msg:
        return {"message": msg.strip(), "level": "info"}
    elif "search" in msg.lower() or "搜索" in msg:
        return {"message": msg.strip(), "level": "info"}
    return None


def parse_progress_message(msg: str) -> Optional[Dict[str, Any]]:
    def _status_from_message(text: str) -> str:
        if "✅" in text or "完成" in text:
            return "completed"
        if "⚠️" in text or "跳过" in text:
            return "skipped"
        return "running"

    if ("Diagram/Image" in msg or "Diagram Planner" in msg) and "未启用图示规划" in msg:
        return None

    # 搜索/发布等业务说明日志只进日志面板，不应驱动画布节点状态，避免节点被误判为完成。
    info_only_markers = [
        "网页搜索",
        "配图搜索",
        "检索",
        "参考信息",
        "Publish:",
        "推送到公众号草稿箱",
        "草稿箱",
    ]
    if any(marker in msg for marker in info_only_markers):
        return None

    refiner_match = re.search(r"Refiner\(Iter\s+(\d+)\)", msg, flags=re.IGNORECASE)
    if refiner_match:
        iteration = int(refiner_match.group(1))
        return {
            "node_id": f"refiner_iter{iteration}",
            "node_name": f"执行修改(第{iteration}轮)",
            "order": 4,
            "status": _status_from_message(msg),
            "message": msg.strip(),
            "iteration": iteration,
            "timestamp": datetime.now().isoformat()
        }

    verify_match = re.search(r"Critic\(Verify\s+Iter\s+(\d+)\)", msg, flags=re.IGNORECASE)
    if verify_match:
        iteration = int(verify_match.group(1))
        return {
            "node_id": f"critic_verify_iter{iteration}",
            "node_name": f"验收修改(第{iteration}轮)",
            "order": 5,
            "status": _status_from_message(msg),
            "message": msg.strip(),
            "iteration": iteration,
            "timestamp": datetime.now().isoformat()
        }

    step_pattern = re.search(r'(\d+)/(\d+)\s+([^:]+):', msg)
    if step_pattern:
        step_num = int(step_pattern.group(1))
        total = int(step_pattern.group(2))
        agent_name = step_pattern.group(3).strip()

        node_rules = [
            ("Critic(Plan)", {"id": "critic_plan", "name": "审稿任务单", "order": 3}),
            ("Guided", {"id": "guided", "name": "终稿改写", "order": 5}),
            ("Diagram", {"id": "diagram", "name": "图示规划", "order": 6}),
            ("Final", {"id": "final", "name": "最终输出", "order": 7}),
            ("Writer", {"id": "writer", "name": "生成首稿", "order": 2}),
            ("Planner", {"id": "planner", "name": "策划大纲", "order": 1}),
        ]

        node_info = None
        for key, val in node_rules:
            if key in agent_name:
                node_info = val
                break

        if node_info is None and "Writer" in msg:
            node_info = {"id": "writer", "name": "生成首稿", "order": 2}

        if node_info:
            status = _status_from_message(msg)

            iter_match = re.search(r'Iter (\d+)', msg)
            iteration = int(iter_match.group(1)) if iter_match else None

            node_id = node_info["id"]
            if iteration and node_id in ["refiner", "critic"]:
                node_id = f"refiner_iter{iteration}"

            return {
                "node_id": node_id,
                "node_name": node_info["name"],
                "order": step_num,
                "status": status,
                "message": msg.strip(),
                "iteration": iteration,
                "timestamp": datetime.now().isoformat()
            }

    if "生成标题" in msg or "Generating title" in msg:
        return {"node_id": "planner", "node_name": "生成标题", "order": 0, "status": "running", "message": msg.strip(), "timestamp": datetime.now().isoformat()}
    elif "Planner" in msg or "生成大纲" in msg:
        return {"node_id": "planner", "node_name": "策划大纲", "order": 1, "status": _status_from_message(msg), "message": msg.strip(), "timestamp": datetime.now().isoformat()}
    elif "Writer" in msg or ("首稿" in msg and "生成" in msg):
        return {"node_id": "writer", "node_name": "生成首稿", "order": 2, "status": _status_from_message(msg), "message": msg.strip(), "timestamp": datetime.now().isoformat()}
    elif "Critic(Plan)" in msg or ("Critic" in msg and "Plan" in msg):
        return {"node_id": "critic_plan", "node_name": "审稿任务单", "order": 3, "status": _status_from_message(msg), "message": msg.strip(), "timestamp": datetime.now().isoformat()}
    elif "Refiner" in msg:
        iter_match = re.search(r'Iter (\d+)', msg)
        iteration = int(iter_match.group(1)) if iter_match else 1
        return {"node_id": f"refiner_iter{iteration}", "node_name": f"执行修改(第{iteration}轮)", "order": 4, "status": _status_from_message(msg), "message": msg.strip(), "iteration": iteration, "timestamp": datetime.now().isoformat()}
    elif "Critic" in msg and "Verify" in msg:
        iter_match = re.search(r'Iter (\d+)', msg)
        iteration = int(iter_match.group(1)) if iter_match else 1
        return {"node_id": f"critic_verify_iter{iteration}", "node_name": f"验收修改(第{iteration}轮)", "order": 5, "status": _status_from_message(msg), "message": msg.strip(), "iteration": iteration, "timestamp": datetime.now().isoformat()}
    elif "Guided" in msg or "重写" in msg:
        return {"node_id": "guided", "node_name": "终稿改写", "order": 5, "status": _status_from_message(msg), "message": msg.strip(), "timestamp": datetime.now().isoformat()}
    elif (
        "Diagram Planner" in msg
        or re.search(r"\b\d+/\d+\s+Diagram\b", msg)
        or ("图示规划" in msg and "/7" in msg)
    ):
        return {"node_id": "diagram", "node_name": "图示规划", "order": 6, "status": _status_from_message(msg), "message": msg.strip(), "timestamp": datetime.now().isoformat()}
    elif "Final" in msg or "最终输出" in msg:
        return {"node_id": "final", "node_name": "最终输出", "order": 7, "status": _status_from_message(msg), "message": msg.strip(), "timestamp": datetime.now().isoformat()}

    return None


@app.get("/")
async def root():
    return {"message": "WeChat Article Generator API", "version": "1.0.0"}


@app.get("/api/publisher/themes")
async def list_publisher_themes():
    try:
        themes = get_theme_options()
        return {"themes": themes}
    except Exception as exc:
        fallback = [{"id": "default", "name": "Default", "description": "Default theme"}]
        return JSONResponse(
            status_code=200,
            content={
                "themes": fallback,
                "warning": f"Failed to load themes from wenyan-mcp: {exc}",
            },
        )


@app.post("/api/models/test")
async def test_model_config(request: ModelTestRequest):
    normalized_configs = _normalize_model_configs([request.model_dump()])
    if not normalized_configs:
        raise HTTPException(status_code=400, detail="Invalid model config: `model` is required")

    cfg = normalized_configs[0]
    runtime = {
        "model_configs": [cfg],
        "default_model_id": cfg["id"],
        "agent_models": {},
    }

    def _probe_model() -> str:
        from src.llm_client import chat_completion

        return chat_completion(
            messages=[
                {"role": "system", "content": "You are a connectivity probe."},
                {"role": "user", "content": "Reply with OK"},
            ],
            role="planner",
            runtime=runtime,
            temperature=0.0,
            max_tokens=16,
            retry=0,
        )

    try:
        raw_reply = await asyncio.to_thread(_probe_model)
    except Exception as exc:
        return JSONResponse(
            status_code=400,
            content={
                "ok": False,
                "message": str(exc),
            },
        )

    return {
        "ok": True,
        "message": "模型配置可用",
        "reply": (raw_reply or "").strip()[:80],
        "model": cfg["model"],
        "base_url": cfg.get("base_url") or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com"),
    }


@app.post("/api/pipeline/start", response_model=PipelineResponse)
async def start_pipeline(http_request: Request):
    run_id = str(uuid.uuid4())[:8]
    execution_id = _new_execution_id()
    server_pid = os.getpid()
    request, request_meta = await _build_pipeline_request(http_request, run_id)

    request_data = _sanitize_pipeline_request_payload(request.model_dump())
    request_data.update({k: v for k, v in request_meta.items() if v})
    pipeline_status[run_id] = {
        "status": "initialized",
        "execution_id": execution_id,
        "nodes": [],
        "created_at": datetime.now().isoformat(),
        "request": request_data,
        "server_pid": server_pid,
    }
    pipeline_requests[run_id] = request

    print(
        f"[API][start] pid={server_pid} run_id={run_id} interactive={request.interactive} "
        f"active_runs={len(pipeline_status)}",
        flush=True,
    )

    task = asyncio.create_task(run_pipeline_async(run_id, request, execution_id=execution_id))
    running_tasks[run_id] = task
    task.add_done_callback(lambda t: running_tasks.pop(run_id, None))

    return PipelineResponse(
        run_id=run_id,
        status="started",
        message="Pipeline started successfully"
    )


@app.post("/api/pipeline/{run_id}/stop")
async def stop_pipeline(run_id: str):
    if run_id not in running_tasks:
        raise HTTPException(status_code=404, detail="Pipeline not found or already completed")

    task = running_tasks[run_id]
    task.cancel()

    pipeline_status[run_id]["status"] = "stopped"
    broadcast_message(run_id, {
        "type": "status_update",
        "run_id": run_id,
        "status": "stopped"
    })
    broadcast_message(run_id, {
        "type": "log",
        "run_id": run_id,
        "message": "⚠️ 用户停止生成",
        "level": "warning"
    })

    return {"status": "stopped", "run_id": run_id}


@app.post("/api/pipeline/{run_id}/resume")
async def resume_stopped_pipeline(run_id: str):
    if run_id not in pipeline_status:
        if not _recover_run_from_disk(run_id):
            raise HTTPException(status_code=404, detail="Run ID not found")

    current_status = pipeline_status[run_id].get("status")
    if current_status != "stopped":
        raise HTTPException(status_code=400, detail="Only stopped pipeline can be resumed")

    if run_id in running_tasks:
        raise HTTPException(status_code=400, detail="Pipeline is already running")

    request = pipeline_requests.get(run_id)
    if request is None:
        request_data = pipeline_status[run_id].get("request")
        if not isinstance(request_data, dict):
            raise HTTPException(status_code=400, detail="Pipeline request metadata not found")
        try:
            request = PipelineRequest(**request_data)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid pipeline request metadata: {exc}") from exc
        pipeline_requests[run_id] = request

    execution_id = _new_execution_id()
    pipeline_status[run_id]["status"] = "running"
    pipeline_status[run_id]["execution_id"] = execution_id
    pipeline_status[run_id].pop("error", None)

    broadcast_message(run_id, {
        "type": "status_update",
        "run_id": run_id,
        "status": "running"
    })
    broadcast_message(run_id, {
        "type": "log",
        "run_id": run_id,
        "message": "♻️ 正在从中断点恢复执行...",
        "level": "info"
    })

    task = asyncio.create_task(run_pipeline_async(run_id, request, resume=True, execution_id=execution_id))
    running_tasks[run_id] = task
    task.add_done_callback(lambda t: running_tasks.pop(run_id, None))

    return {"status": "resuming", "run_id": run_id}


async def run_pipeline_async(
    run_id: str,
    request: PipelineRequest,
    resume: bool = False,
    execution_id: Optional[str] = None,
):
    if execution_id is None:
        execution_id = _new_execution_id()

    def is_current_execution() -> bool:
        return pipeline_status.get(run_id, {}).get("execution_id") == execution_id

    try:
        if not is_current_execution():
            return
        pipeline_status[run_id]["status"] = "running"
        broadcast_message(run_id, {
            "type": "status_update",
            "run_id": run_id,
            "status": "running"
        })

        output_dir = Path(__file__).resolve().parent / "output" / f"run-{run_id}"
        output_dir.mkdir(parents=True, exist_ok=True)

        broadcast_message(run_id, {
            "type": "log",
            "run_id": run_id,
            "message": "开始初始化工作流...",
            "level": "info"
        })

        if request.interactive:
            from src.pipeline import PipelineState, run_pipeline_interactive

            recovered_state = None
            if resume:
                recovered_state = interactive_states.get(run_id)
                if not recovered_state:
                    try:
                        recovered_state = PipelineState.load(output_dir)
                        interactive_states[run_id] = recovered_state
                        broadcast_message(run_id, {
                            "type": "log",
                            "run_id": run_id,
                            "message": "♻️ 已恢复交互模式状态，继续执行。",
                            "level": "info"
                        })
                    except Exception:
                        recovered_state = None

            if recovered_state:
                result = await asyncio.to_thread(
                    run_pipeline_interactive,
                    topic=recovered_state.topic,
                    title=recovered_state.title,
                    initial_state=recovered_state,
                    progress=create_progress_callback(run_id, execution_id),
                )
            else:
                if resume:
                    broadcast_message(run_id, {
                        "type": "log",
                        "run_id": run_id,
                        "message": "⚠️ 未找到可恢复状态，将从当前配置重新运行。",
                        "level": "warning"
                    })
                result = await asyncio.to_thread(
                    run_pipeline_interactive,
                    topic=request.topic or request.title,
                    title=request.title,
                    prompt=request.prompt,
                    source_path=request.source_path,
                    cover=request.cover,
                    publish=request.publish,
                    theme_id=request.theme,
                    output_dir=output_dir,
                    lang=request.lang,
                    target_words=request.target_words,
                    max_iters=request.max_iters,
                    enable_search=request.enable_search,
                    enable_diagram=request.enable_diagram,
                    model_configs=request.model_configs,
                    default_model_id=request.default_model_id,
                    agent_models=request.agent_models,
                    progress=create_progress_callback(run_id, execution_id),
                )

            if not is_current_execution():
                return
            if result["status"] == "waiting_for_input":
                pipeline_status[run_id]["status"] = "waiting_for_input"
                pipeline_status[run_id]["step_name"] = result["step_name"]
                pipeline_status[run_id]["step_output"] = result["step_output"]
                pipeline_status[run_id]["output_path"] = result["output_path"]
                pipeline_status[run_id]["node_id"] = result.get("node_id")
                interactive_states[run_id] = result.get("state")

                broadcast_message(run_id, {
                    "type": "waiting_for_input",
                    "run_id": run_id,
                    "step_name": result["step_name"],
                    "step_output": result["step_output"],
                    "output_path": result["output_path"],
                    "node_id": result.get("node_id"),
                })
            elif result["status"] == "completed":
                if pipeline_status.get(run_id, {}).get("status") == "stopped":
                    return
                pipeline_status[run_id]["status"] = "completed"
                pipeline_status[run_id]["result"] = {
                    "final_path": result["final_path"],
                    "publish_result": result.get("publish_result"),
                }
                broadcast_message(run_id, {
                    "type": "status_update",
                    "run_id": run_id,
                    "status": "completed",
                    "result": pipeline_status[run_id]["result"]
                })
                broadcast_message(run_id, {
                    "type": "log",
                    "run_id": run_id,
                    "message": "✅ 文章生成完成！",
                    "level": "success"
                })
                pipeline_requests.pop(run_id, None)
            else:
                raise Exception(result.get("error", "Unknown error"))
        else:
            result = await asyncio.to_thread(
                run_pipeline,
                topic=request.topic or request.title,
                title=request.title,
                prompt=request.prompt,
                source_path=request.source_path,
                cover=request.cover,
                publish=request.publish,
                theme_id=request.theme,
                output_dir=output_dir,
                lang=request.lang,
                target_words=request.target_words,
                max_iters=request.max_iters,
                enable_search=request.enable_search,
                enable_diagram=request.enable_diagram,
                model_configs=request.model_configs,
                default_model_id=request.default_model_id,
                agent_models=request.agent_models,
                progress=create_progress_callback(run_id, execution_id),
                resume=resume,
            )

            if not is_current_execution():
                return
            if pipeline_status.get(run_id, {}).get("status") == "stopped":
                return
            pipeline_status[run_id]["status"] = "completed"
            pipeline_status[run_id]["result"] = {
                "final_path": result.get("final_path"),
                "outline": result.get("outline", "")[:500],
                "final_markdown": result.get("final_markdown", "")[:1000],
                "publish_result": result.get("publish_result"),
            }

            broadcast_message(run_id, {
                "type": "status_update",
                "run_id": run_id,
                "status": "completed",
                "result": pipeline_status[run_id]["result"]
            })
            broadcast_message(run_id, {
                "type": "log",
                "run_id": run_id,
                "message": "✅ 文章生成完成！",
                "level": "success"
            })
            pipeline_requests.pop(run_id, None)

    except asyncio.CancelledError:
        if is_current_execution():
            pipeline_status[run_id]["status"] = "stopped"
            broadcast_message(run_id, {
                "type": "status_update",
                "run_id": run_id,
                "status": "stopped"
            })
        raise
    except Exception as e:
        message = str(e)
        if message in {EXECUTION_STALE_ERROR, EXECUTION_STOPPED_ERROR}:
            return
        if not is_current_execution():
            return

        pipeline_status[run_id]["status"] = "failed"
        pipeline_status[run_id]["error"] = message
        pipeline_requests.pop(run_id, None)

        broadcast_message(run_id, {
            "type": "status_update",
            "run_id": run_id,
            "status": "failed",
            "error": message
        })
        broadcast_message(run_id, {
            "type": "log",
            "run_id": run_id,
            "message": f"❌ 生成失败: {message}",
            "level": "error"
        })


@app.post("/api/pipeline/{run_id}/continue")
async def continue_pipeline(run_id: str, request: ContinueRequest):
    if run_id not in pipeline_status:
        raise HTTPException(status_code=404, detail="Run ID not found")

    if pipeline_status[run_id]["status"] != "waiting_for_input":
        raise HTTPException(status_code=400, detail="Pipeline is not waiting for input")

    state = interactive_states.get(run_id)
    if not state:
        raise HTTPException(status_code=400, detail="Interactive state not found")

    if request.edited_content:
        output_path = pipeline_status[run_id]["output_path"]
        Path(output_path).write_text(request.edited_content, encoding="utf-8")
        _sync_edited_content_to_state(state, output_path, request.edited_content)
    # Do NOT increment step here.
    # run_pipeline_interactive() is responsible for step advancement after each executed step.
    # Incrementing here would skip one step (e.g. planner -> critic_plan), causing missing files.

    execution_id = _new_execution_id()
    pipeline_status[run_id]["status"] = "running"
    pipeline_status[run_id]["execution_id"] = execution_id
    broadcast_message(run_id, {
        "type": "status_update",
        "run_id": run_id,
        "status": "running"
    })
    broadcast_message(run_id, {
        "type": "log",
        "run_id": run_id,
        "message": "继续执行工作流...",
        "level": "info"
    })

    task = asyncio.create_task(continue_pipeline_async(run_id, state, execution_id))
    running_tasks[run_id] = task
    task.add_done_callback(lambda t: running_tasks.pop(run_id, None))

    return {"status": "continuing"}


async def continue_pipeline_async(run_id: str, state, execution_id: Optional[str] = None):
    from src.pipeline import run_pipeline_interactive

    if execution_id is None:
        execution_id = _new_execution_id()

    def is_current_execution() -> bool:
        return pipeline_status.get(run_id, {}).get("execution_id") == execution_id

    try:
        if not is_current_execution():
            return
        result = await asyncio.to_thread(
            run_pipeline_interactive,
            topic=state.topic,
            title=state.title,
            initial_state=state,
            progress=create_progress_callback(run_id, execution_id),
        )

        if not is_current_execution():
            return
        if result["status"] == "waiting_for_input":
            pipeline_status[run_id]["status"] = "waiting_for_input"
            pipeline_status[run_id]["step_name"] = result["step_name"]
            pipeline_status[run_id]["step_output"] = result["step_output"]
            pipeline_status[run_id]["output_path"] = result["output_path"]
            pipeline_status[run_id]["node_id"] = result.get("node_id")
            interactive_states[run_id] = result.get("state")

            broadcast_message(run_id, {
                "type": "waiting_for_input",
                "run_id": run_id,
                "step_name": result["step_name"],
                "step_output": result["step_output"],
                "output_path": result["output_path"],
                "node_id": result.get("node_id"),
            })
        elif result["status"] == "completed":
            if pipeline_status.get(run_id, {}).get("status") == "stopped":
                return
            pipeline_status[run_id]["status"] = "completed"
            pipeline_status[run_id]["result"] = {
                "final_path": result["final_path"],
                "publish_result": result.get("publish_result"),
            }
            broadcast_message(run_id, {
                "type": "status_update",
                "run_id": run_id,
                "status": "completed",
                "result": pipeline_status[run_id]["result"]
            })
            broadcast_message(run_id, {
                "type": "log",
                "run_id": run_id,
                "message": "✅ 文章生成完成！",
                "level": "success"
            })
            pipeline_requests.pop(run_id, None)
        else:
            raise Exception(result.get("error", "Unknown error"))

    except asyncio.CancelledError:
        if is_current_execution():
            pipeline_status[run_id]["status"] = "stopped"
            broadcast_message(run_id, {
                "type": "status_update",
                "run_id": run_id,
                "status": "stopped"
            })
        raise
    except Exception as e:
        message = str(e)
        if message in {EXECUTION_STALE_ERROR, EXECUTION_STOPPED_ERROR}:
            return
        if not is_current_execution():
            return

        pipeline_status[run_id]["status"] = "failed"
        pipeline_status[run_id]["error"] = message
        pipeline_requests.pop(run_id, None)
        broadcast_message(run_id, {
            "type": "status_update",
            "run_id": run_id,
            "status": "failed",
            "error": message
        })
        broadcast_message(run_id, {
            "type": "log",
            "run_id": run_id,
            "message": f"❌ 生成失败: {message}",
            "level": "error"
        })


@app.get("/api/pipeline/active")
async def get_active_pipelines():
    running = [rid for rid, status in pipeline_status.items()
               if status.get("status") in ["running", "waiting_for_input"]]
    return {"running": running}


@app.get("/api/pipeline/{run_id}/status")
async def get_pipeline_status(run_id: str):
    if run_id not in pipeline_status:
        if not _recover_run_from_disk(run_id):
            raise HTTPException(status_code=404, detail="Run ID not found")

    status = dict(pipeline_status[run_id])
    status["nodes_count"] = len(status.get("nodes", []))
    status["server_pid"] = os.getpid()
    return status


@app.get("/api/pipeline/{run_id}/nodes")
async def get_pipeline_nodes(run_id: str):
    if run_id not in pipeline_status:
        if not _recover_run_from_disk(run_id):
            raise HTTPException(status_code=404, detail="Run ID not found")

    return {"nodes": pipeline_status[run_id].get("nodes", [])}


@app.get("/api/pipeline/{run_id}/output/{node_type}")
async def get_node_output(run_id: str, node_type: str, node_id: Optional[str] = None):
    if run_id not in pipeline_status:
        if not _recover_run_from_disk(run_id):
            raise HTTPException(status_code=404, detail="Run ID not found")

    output_dir = Path(__file__).resolve().parent / "output" / f"run-{run_id}"

    file_mapping = {
        "outline": "outline.md",
        "draft": "draft.md",
        "critique_plan": "critique_plan.md",
        "critique": "critique.md",
        "refined": "refined.md",
        "guided": "guided.md",
        "diagrams": "diagrams.md",
        "final": "final.md",
        "refiner_report": "refiner_report.md"
    }

    if node_type not in file_mapping:
        raise HTTPException(status_code=400, detail="Invalid node type")

    def pick_latest_for_pattern(pattern: str) -> Optional[Path]:
        candidates = [path for path in output_dir.rglob(pattern) if path.is_file()]
        if not candidates:
            return None
        return max(candidates, key=lambda path: path.stat().st_mtime)

    def pick_by_priority(patterns: List[str]) -> Optional[Path]:
        # IMPORTANT:
        # Iterate patterns by priority and return the first pattern that has a match.
        # This avoids iterative nodes falling back to a newer summary file
        # (e.g. refined.md) and overwriting each round with identical content.
        for pattern in patterns:
            selected = pick_latest_for_pattern(pattern)
            if selected:
                return selected
        return None

    patterns: List[str]
    refiner_match = re.match(r"refiner_iter(\d+)$", node_id or "")
    verify_match = re.match(r"critic_verify_iter(\d+)$", node_id or "")
    if refiner_match:
        iter_idx = refiner_match.group(1)
        patterns = [f"refined_iter{iter_idx}.md", "refined.md"]
    elif verify_match:
        iter_idx = verify_match.group(1)
        patterns = [f"critique_verify_iter{iter_idx}.md", "critique.md"]
    elif node_type == "refined":
        patterns = ["refined.md", "refined_iter*.md"]
    elif node_type == "critique":
        patterns = ["critique.md", "critique_verify_iter*.md"]
    else:
        patterns = [file_mapping[node_type]]

    file_path = pick_by_priority(patterns)

    if not file_path:
        raise HTTPException(status_code=404, detail="Output file not found")

    content = file_path.read_text(encoding="utf-8")

    return {
        "node_type": node_type,
        "content": content,
        "path": str(file_path)
    }


@app.websocket("/ws/{run_id}")
async def websocket_endpoint(websocket: WebSocket, run_id: str):
    server_pid = os.getpid()
    await websocket.accept()

    if run_id not in active_connections:
        active_connections[run_id] = []
    active_connections[run_id].append(websocket)

    has_status = run_id in pipeline_status
    print(
        f"[WS][connect] pid={server_pid} run_id={run_id} has_status={has_status} "
        f"connections_for_run={len(active_connections.get(run_id, []))} total_runs={len(pipeline_status)}",
        flush=True,
    )

    try:
        await websocket.send_json({
            "type": "diagnostic",
            "run_id": run_id,
            "server_pid": server_pid,
            "status_found": has_status,
            "active_connections": len(active_connections.get(run_id, [])),
            "known_runs": len(pipeline_status),
        })

        if run_id in pipeline_status:
            status_data = pipeline_status[run_id]
            await websocket.send_json({
                "type": "init",
                "run_id": run_id,
                "status": status_data["status"],
                "nodes": status_data.get("nodes", [])
            })

            if status_data["status"] == "waiting_for_input":
                await websocket.send_json({
                    "type": "waiting_for_input",
                    "run_id": run_id,
                    "step_name": status_data.get("step_name", ""),
                    "step_output": status_data.get("step_output", ""),
                    "output_path": status_data.get("output_path", ""),
                    "node_id": status_data.get("node_id"),
                })

        while True:
            data = await websocket.receive_text()
            try:
                message = json.loads(data)
                if message.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
            except json.JSONDecodeError:
                pass

    except WebSocketDisconnect:
        print(f"[WS][disconnect] pid={server_pid} run_id={run_id}", flush=True)
    except Exception as exc:
        print(f"[WS][error] pid={server_pid} run_id={run_id} error={exc}", flush=True)
    finally:
        _remove_connection(run_id, websocket)


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="0.0.0.0", port=8000, ws_ping_interval=30, ws_ping_timeout=30)
