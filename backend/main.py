"""
HDRI Drone Render Platform - Main FastAPI Application

API routes for:
- Task management (create, list, cancel, delete)
- Real-time progress via Server-Sent Events
- Asset management (local + online browsing)
- Health checks and Blender verification
"""
import asyncio
import json
import os
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.middleware.cors import CORSMiddleware
import uvicorn

import models
import renderer as bl_renderer
from task_manager import task_manager
import asset_manager
from config import HOST, PORT, PROJECT_ROOT, OUTPUTS_DIR, BLENDER_DEFAULT_PATHS

# ── App ───────────────────────────────────────

app = FastAPI(
    title="HDRI Drone Render Platform",
    version="1.0.0",
    description="可视化无人机检测合成数据集生成平台",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── SSE Progress Manager ──────────────────────

class SSEProgressManager:
    """Manages SSE connections per task for real-time progress."""

    def __init__(self):
        self._queues: dict = {}

    def subscribe(self, task_id: int) -> asyncio.Queue:
        if task_id not in self._queues:
            self._queues[task_id] = asyncio.Queue()
            task_manager.on_progress(task_id, self._make_callback(task_id))
        return self._queues[task_id]

    def _make_callback(self, task_id: int):
        def callback(data):
            q = self._queues.get(task_id)
            if q:
                if isinstance(data, float):
                    # Progress update
                    q.put_nowait({"type": "progress", "value": data})
                elif isinstance(data, str):
                    # Log line
                    q.put_nowait({"type": "log", "line": data})
        return callback

    def unsubscribe(self, task_id: int):
        if task_id in self._queues:
            task_manager.remove_progress_callback(
                task_id, self._make_callback(task_id)
            )
            # Don't delete immediately - let SSE stream consume remaining messages
            del self._queues[task_id]


sse_manager = SSEProgressManager()


# ── Startup ───────────────────────────────────

@app.on_event("startup")
async def startup():
    await models.init_db()
    # Ensure output dir exists
    OUTPUTS_DIR.mkdir(parents=True, exist_ok=True)
    print(f"[Server] Starting on http://{HOST}:{PORT}")


# ── Health ────────────────────────────────────

@app.get("/api/health")
async def health():
    blender_info = await task_manager.get_blender_info()
    return {
        "status": "ok",
        "blender": blender_info,
        "assets": {
            "models": len(asset_manager.list_local_models()),
            "hdri": len(asset_manager.list_local_hdri()),
        },
    }


# ── Tasks ─────────────────────────────────────

@app.get("/api/tasks")
async def list_tasks():
    tasks = await task_manager.list_tasks()
    return tasks


@app.get("/api/tasks/{task_id}")
async def get_task(task_id: int):
    task = await task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    return task


@app.post("/api/tasks")
async def create_task(params: dict):
    """Create a new render task.

    Required params:
        model_name, model_path, num_images

    Optional params:
        hdri_name, hdri_path, width, height, samples, min_pixels,
        train_ratio, val_ratio, class_name, target_size, seed, name
    """
    # Validate
    if "model_name" not in params:
        raise HTTPException(status_code=400, detail="model_name is required")
    if "model_path" not in params:
        raise HTTPException(status_code=400, detail="model_path is required")
    if "num_images" not in params:
        raise HTTPException(status_code=400, detail="num_images is required")

    task = await task_manager.create_task(params)
    return task


@app.delete("/api/tasks/{task_id}")
async def delete_task(task_id: int):
    task = await task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    await task_manager.delete_task(task_id)
    return {"status": "deleted", "id": task_id}


@app.post("/api/tasks/{task_id}/cancel")
async def cancel_task(task_id: int):
    task = await task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if task["status"] not in ("running", "pending", "queued"):
        raise HTTPException(status_code=400, detail=f"Task is {task['status']}, cannot cancel")
    await task_manager.cancel_task(task_id)
    return {"status": "cancelled", "id": task_id}


# ── SSE Progress Stream ───────────────────────

@app.get("/api/tasks/{task_id}/progress")
async def task_progress(task_id: int, request: Request):
    """SSE stream for real-time task progress updates."""
    task = await task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    queue = sse_manager.subscribe(task_id)

    async def event_stream():
        try:
            # Send initial state
            initial = {
                "type": "state",
                "status": task["status"],
                "progress": task["progress"],
                "current_frame": task["current_frame"],
                "total_frames": task["total_frames"],
                "error_msg": task["error_msg"],
            }
            yield f"data: {json.dumps(initial)}\n\n"

            # Stream updates
            while True:
                if await request.is_disconnected():
                    break

                try:
                    msg = await asyncio.wait_for(queue.get(), timeout=5.0)
                    yield f"data: {json.dumps(msg)}\n\n"
                except asyncio.TimeoutError:
                    # Heartbeat to keep connection alive
                    yield f": heartbeat\n\n"

                # Check if task is done
                current = await task_manager.get_task(task_id)
                if current and current["status"] in ("completed", "failed", "cancelled"):
                    done_msg = {
                        "type": "done",
                        "status": current["status"],
                        "error_msg": current.get("error_msg", ""),
                    }
                    yield f"data: {json.dumps(done_msg)}\n\n"
                    break

        except asyncio.CancelledError:
            pass
        finally:
            sse_manager.unsubscribe(task_id)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


# ── Task Logs ─────────────────────────────────

@app.get("/api/tasks/{task_id}/logs")
async def get_task_logs(task_id: int, offset: int = Query(0, ge=0)):
    task = await task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    logs = task_manager.get_logs(task_id)
    return {"logs": logs[offset:], "total": len(logs)}


# ── Outputs ───────────────────────────────────

@app.get("/api/tasks/{task_id}/outputs")
async def get_task_outputs(task_id: int):
    """Get stats and preview of render outputs."""
    task = await task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    output_dir = task.get("output_dir", "")
    if not output_dir or not os.path.isdir(output_dir):
        return {"available": False}

    stats = bl_renderer.collect_output_stats(output_dir)

    # Get preview images (first 5)
    previews = []
    images_dir = Path(output_dir) / "images"
    if images_dir.exists():
        for img in sorted(images_dir.glob("*.jpg"))[:5]:
            previews.append({
                "filename": img.name,
                "path": f"/api/outputs/{task_id}/preview/{img.name}",
            })

    stats["previews"] = previews
    stats["output_dir"] = output_dir
    return stats


@app.get("/api/outputs/{task_id}/preview/{filename}")
async def preview_image(task_id: int, filename: str):
    task = await task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")

    output_dir = task.get("output_dir", "")
    img_path = Path(output_dir) / "images" / filename
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Image not found")

    return FileResponse(str(img_path), media_type="image/jpeg")


# ── Assets ────────────────────────────────────

@app.get("/api/assets/models")
async def get_models(source: str = Query("local", regex="^(local|sketchfab)$")):
    if source == "local":
        return asset_manager.list_local_models()
    else:
        return await asset_manager.search_sketchfab()


@app.get("/api/assets/models/search")
async def search_models(query: str = "drone", page: int = 1):
    return await asset_manager.search_sketchfab(query, page)


@app.post("/api/assets/models/upload")
async def upload_model(file: UploadFile = None):
    """Upload a local 3D model file."""
    import shutil
    if not file:
        raise HTTPException(status_code=400, detail="No file uploaded")

    target_path = MODELS_DIR / file.filename
    with open(target_path, "wb") as f:
        shutil.copyfileobj(file.file, f)

    return {"status": "uploaded", "path": str(target_path)}


@app.delete("/api/assets/models/{name}")
async def delete_model(name: str):
    if asset_manager.delete_local_model(name):
        return {"status": "deleted", "name": name}
    raise HTTPException(status_code=404, detail="Model not found")


@app.get("/api/assets/hdri")
async def get_hdri(source: str = Query("local", regex="^(local|polyhaven)$")):
    if source == "local":
        return asset_manager.list_local_hdri()
    else:
        return await asset_manager.list_polyhaven_hdri()


@app.post("/api/assets/hdri/download")
async def download_hdri(data: dict):
    """Download HDRI from Polyhaven by name."""
    name = data.get("name", "")
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    path = await asset_manager.download_polyhaven_hdri(name)
    if path:
        return {"status": "downloaded", "path": path}
    raise HTTPException(status_code=500, detail="Download failed")


@app.delete("/api/assets/hdri/{name:path}")
async def delete_hdri(name: str):
    """Delete a local HDRI file (by stem name)."""
    if asset_manager.delete_local_hdri(name):
        return {"status": "deleted", "name": name}
    raise HTTPException(status_code=404, detail="HDRI not found")


# ── Blender Info ──────────────────────────────

@app.get("/api/blender/info")
async def blender_info():
    return await task_manager.get_blender_info()


# ── Frontend ──────────────────────────────────

@app.get("/", response_class=HTMLResponse)
async def index():
    index_path = PROJECT_ROOT / "frontend" / "index.html"
    if index_path.exists():
        return HTMLResponse(index_path.read_text(encoding="utf-8"))
    return HTMLResponse("<h1>Frontend not built yet</h1><p>Run the platform first.</p>")


# ── Main ──────────────────────────────────────

def main():
    """Run the platform server."""
    uvicorn.run(
        "main:app",
        host=HOST,
        port=PORT,
        reload=True,
        log_level="info",
    )


if __name__ == "__main__":
    main()
