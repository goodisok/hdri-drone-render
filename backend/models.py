"""
HDRI Drone Render Platform - Database models (SQLite + aiosqlite)
"""
import json
import datetime
from typing import Optional
from pathlib import Path

import aiosqlite

from config import DATABASE_PATH


# ── Schema ─────────────────────────────────────
SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL DEFAULT '',
    status      TEXT NOT NULL DEFAULT 'pending',
    -- pending | queued | running | completed | failed | cancelled

    -- 渲染参数
    model_name  TEXT NOT NULL,
    model_path  TEXT NOT NULL,
    hdri_name   TEXT NOT NULL DEFAULT 'auto',
    hdri_path   TEXT NOT NULL DEFAULT '',
    num_images  INTEGER NOT NULL DEFAULT 300,
    width       INTEGER NOT NULL DEFAULT 1920,
    height      INTEGER NOT NULL DEFAULT 1080,
    samples     INTEGER NOT NULL DEFAULT 32,
    min_pixels  INTEGER NOT NULL DEFAULT 100,
    train_ratio REAL NOT NULL DEFAULT 0.8,
    val_ratio   REAL NOT NULL DEFAULT 0.15,
    class_name  TEXT NOT NULL DEFAULT 'drone',
    target_size REAL NOT NULL DEFAULT 3.5,
    seed        INTEGER NOT NULL DEFAULT 42,

    -- 运行时
    progress    REAL NOT NULL DEFAULT 0.0,       -- 0.0 ~ 1.0
    current_frame INTEGER NOT NULL DEFAULT 0,
    total_frames   INTEGER NOT NULL DEFAULT 0,
    error_msg   TEXT DEFAULT '',
    output_dir  TEXT DEFAULT '',
    blender_pid INTEGER DEFAULT NULL,

    -- 时间戳
    created_at  TEXT NOT NULL,
    started_at  TEXT,
    completed_at TEXT
);
"""


async def init_db():
    """Initialize database and create tables."""
    DATABASE_PATH.parent.mkdir(parents=True, exist_ok=True)
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute(SCHEMA)
        await db.commit()
    print(f"[DB] Initialized: {DATABASE_PATH}")


async def create_task(params: dict) -> int:
    """Create a new render task. Returns task ID."""
    fields = [
        "name", "status",
        "model_name", "model_path", "hdri_name", "hdri_path",
        "num_images", "width", "height", "samples",
        "min_pixels", "train_ratio", "val_ratio",
        "class_name", "target_size", "seed",
    ]
    now = datetime.datetime.now().isoformat()
    values = {
        k: params.get(k, "") for k in fields
    }
    values["status"] = "pending"
    values["created_at"] = now

    cols = ", ".join(values.keys())
    placeholders = ", ".join(["?" for _ in values])
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        cursor = await db.execute(
            f"INSERT INTO tasks ({cols}) VALUES ({placeholders})",
            list(values.values())
        )
        await db.commit()
        return cursor.lastrowid


async def get_task(task_id: int) -> Optional[dict]:
    """Get a single task by ID."""
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))
        row = await cursor.fetchone()
        if row is None:
            return None
        return dict(row)


async def list_tasks(limit: int = 50) -> list:
    """List tasks, newest first."""
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        db.row_factory = aiosqlite.Row
        cursor = await db.execute(
            "SELECT * FROM tasks ORDER BY id DESC LIMIT ?", (limit,)
        )
        rows = await cursor.fetchall()
        return [dict(r) for r in rows]


async def update_task(task_id: int, **updates):
    """Update task fields."""
    cols = ", ".join([f"{k} = ?" for k in updates.keys()])
    values = list(updates.values()) + [task_id]
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute(
            f"UPDATE tasks SET {cols} WHERE id = ?", values
        )
        await db.commit()


async def delete_task(task_id: int):
    """Delete a task."""
    async with aiosqlite.connect(str(DATABASE_PATH)) as db:
        await db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        await db.commit()
