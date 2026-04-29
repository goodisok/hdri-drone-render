"""
HDRI Drone Render Platform - Configuration
"""
import os
from pathlib import Path

# ── 路径配置 ──────────────────────────────────
# 项目根目录
PROJECT_ROOT = Path(__file__).parent.parent.resolve()

# Windows Blender 路径 (自动检测)
BLENDER_DEFAULT_PATHS = [
    r"C:\Program Files\Blender Foundation\Blender 4.2\blender.exe",
    r"C:\Program Files\Blender Foundation\Blender 4.3\blender.exe",
    r"C:\Users\Administrator\blender-4.2.0-windows-x64\blender-4.2.0-windows-x64\blender.exe",
    r"C:\Users\Administrator\Downloads\blender-4.2.0-windows-x64\blender-4.2.0-windows-x64\blender.exe",
]

# 数据目录
ASSETS_DIR = PROJECT_ROOT / "assets"
HDRI_DIR = ASSETS_DIR / "hdri"
MODELS_DIR = ASSETS_DIR / "models"
OUTPUTS_DIR = PROJECT_ROOT / "outputs"
DATABASE_PATH = PROJECT_ROOT / "backend" / "tasks.db"

# ── 渲染默认参数 ──────────────────────────────
DEFAULT_RENDER_PARAMS = {
    "width": 1920,
    "height": 1080,
    "samples": 32,
    "min_pixels": 100,
    "train_ratio": 0.8,
    "val_ratio": 0.15,
    "class_name": "drone",
    "target_size": 3.5,
    "seed": 42,
}

# ── 服务器 ─────────────────────────────────────
HOST = "0.0.0.0"
PORT = 8000
