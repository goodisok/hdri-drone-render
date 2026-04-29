"""
HDRI Drone Render Platform - Task queue manager

Manages render task lifecycle: create, queue, run, cancel, cleanup.
Uses asyncio for task scheduling and subprocess management.
"""
import asyncio
import os
import json
import datetime
from pathlib import Path
from typing import Optional, Callable, Dict, List

import models
import renderer as bl_renderer
from config import BLENDER_DEFAULT_PATHS, PROJECT_ROOT, OUTPUTS_DIR


class TaskManager:
    """Manages render task lifecycle with async task queue."""

    def __init__(self):
        self._blender_path: Optional[str] = None
        self._running_tasks: Dict[int, asyncio.Task] = {}
        self._cancel_flags: Dict[int, asyncio.Event] = {}
        self._progress_callbacks: Dict[int, List[Callable]] = {}
        self._log_buffers: Dict[int, List[str]] = {}
        self._lock = asyncio.Lock()

    # ── Blender Detection ──

    async def ensure_blender(self) -> Optional[str]:
        """Find and verify Blender. Cache result."""
        if self._blender_path:
            return self._blender_path

        path = await bl_renderer.find_blender()
        if path and await bl_renderer.verify_blender(path):
            self._blender_path = path
            return path
        return None

    async def get_blender_info(self) -> dict:
        """Get Blender path + GPU info."""
        path = await self.ensure_blender()
        if not path:
            return {"available": False, "path": None}
        gpu_info = await bl_renderer.detect_gpu(path)
        return {
            "available": True,
            "path": str(path),
            "gpu": gpu_info,
        }

    async def _detect_blender(self) -> str:
        """Auto-detect Blender path. Returns path or raises."""
        path = await self.ensure_blender()
        if path:
            return path
        raise RuntimeError(
            "Blender not found! Please install Blender 4.2+ "
            "or configure the path in config.py"
        )

    # ── Task Lifecycle ──

    async def create_task(self, params: dict) -> dict:
        """Create a new render task and queue it."""
        task_id = await models.create_task(params)

        # Auto-queue
        async with self._lock:
            asyncio.create_task(self._run_task(task_id))

        task = await models.get_task(task_id)
        return task

    async def get_task(self, task_id: int) -> Optional[dict]:
        return await models.get_task(task_id)

    async def list_tasks(self) -> list:
        return await models.list_tasks()

    async def cancel_task(self, task_id: int) -> bool:
        """Cancel a running task."""
        async with self._lock:
            if task_id in self._cancel_flags:
                self._cancel_flags[task_id].set()
            if task_id in self._running_tasks:
                self._running_tasks[task_id].cancel()
        await models.update_task(task_id, status="cancelled")
        return True

    async def delete_task(self, task_id: int) -> bool:
        """Delete a task and optionally its output."""
        # Cancel if running
        await self.cancel_task(task_id)
        await models.delete_task(task_id)
        return True

    # ── Progress / Logging ──

    def on_progress(self, task_id: int, callback: Callable[[float], None]):
        """Register a progress callback for a task."""
        if task_id not in self._progress_callbacks:
            self._progress_callbacks[task_id] = []
        self._progress_callbacks[task_id].append(callback)

    def remove_progress_callback(self, task_id: int, callback: Callable):
        if task_id in self._progress_callbacks:
            self._progress_callbacks[task_id].remove(callback)

    def get_logs(self, task_id: int) -> list:
        return self._log_buffers.get(task_id, [])

    # ── Internal Runner ──

    async def _run_task(self, task_id: int):
        """Internal: execute a render task."""
        task = await models.get_task(task_id)
        if task is None:
            return

        # Mark as running
        now = datetime.datetime.now().isoformat()
        await models.update_task(
            task_id,
            status="running",
            started_at=now,
            progress=0.0,
            current_frame=0,
            total_frames=task["num_images"],
        )

        # Create cancel event
        self._cancel_flags[task_id] = asyncio.Event()
        self._log_buffers[task_id] = []

        # Prepare output directory
        output_dir = OUTPUTS_DIR / f"task_{task_id:04d}"
        output_dir.mkdir(parents=True, exist_ok=True)
        await models.update_task(task_id, output_dir=str(output_dir))

        # Detect Blender
        try:
            blender_path = await self._detect_blender()
        except RuntimeError as e:
            await models.update_task(
                task_id, status="failed", error_msg=str(e)
            )
            return

        # Generate render script
        hdri_input = task.get("hdri_path") or ""
        if not hdri_input or not os.path.isdir(hdri_input):
            # Check if HDRI was specified by name in assets
            hdri_name = task.get("hdri_name", "")
            if hdri_name and hdri_name != "auto":
                hdri_candidate = HDRI_DIR / hdri_name
                if hdri_candidate.is_dir():
                    hdri_input = str(hdri_candidate)
                else:
                    hdri_input = str(HDRI_DIR)
            else:
                hdri_input = str(HDRI_DIR)

        if not hdri_input:
            hdri_input = str(HDRI_DIR)

        params = {
            "model_path": task["model_path"],
            "hdri_dir": hdri_input,
            "output_dir": str(output_dir),
            "num_images": task["num_images"],
            "width": task["width"],
            "height": task["height"],
            "samples": task["samples"],
            "min_pixels": task["min_pixels"],
            "train_ratio": task["train_ratio"],
            "val_ratio": task["val_ratio"],
            "class_name": task["class_name"],
            "target_size": task["target_size"],
            "seed": task["seed"],
            # Hard-code to True for now
            "use_gpu": "True",
        }

        script_content = bl_renderer.generate_render_script(params)
        script_path = output_dir / "render_script.py"

        # Progress callback
        async def update_progress(pct: float):
            await models.update_task(
                task_id,
                progress=min(pct, 1.0),
                current_frame=int(pct * task["num_images"]),
            )
            # Notify SSE subscribers
            cb_list = self._progress_callbacks.get(task_id, [])
            for cb in cb_list:
                try:
                    cb(pct)
                except Exception:
                    pass

        # Log callback
        def log_line(line: str):
            buf = self._log_buffers.get(task_id, [])
            buf.append(line)
            # Notify subscribers about new log lines too
            cb_list = self._progress_callbacks.get(task_id, [])
            for cb in cb_list:
                try:
                    cb(line)  # Send as log message
                except Exception:
                    pass

        # Check cancellation before start
        if self._cancel_flags.get(task_id, asyncio.Event()).is_set():
            await models.update_task(task_id, status="cancelled")
            return

        # Run render
        success = await bl_renderer.run_render_task(
            blender_path=blender_path,
            script_content=script_content,
            script_path=str(script_path),
            progress_callback=lambda p: asyncio.create_task(update_progress(p)),
            log_callback=log_line,
        )

        # Update final status
        if success:
            stats = bl_renderer.collect_output_stats(str(output_dir))
            now = datetime.datetime.now().isoformat()
            await models.update_task(
                task_id,
                status="completed",
                progress=1.0,
                current_frame=task["num_images"],
                completed_at=now,
            )
        else:
            if self._cancel_flags.get(task_id, asyncio.Event()).is_set():
                await models.update_task(task_id, status="cancelled")
            else:
                await models.update_task(
                    task_id, status="failed",
                    error_msg="Render process exited with error (see logs)"
                )

        # Cleanup
        self._cancel_flags.pop(task_id, None)
        self._running_tasks.pop(task_id, None)
        # Don't remove progress callbacks here - SSE needs them for final notification


# Global singleton
task_manager = TaskManager()
