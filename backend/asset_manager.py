"""
HDRI Drone Render Platform - Asset manager

Integrates with Sketchfab API (3D models) and Polyhaven API (HDRI skies)
for browsing and downloading assets.
"""
import asyncio
import json
import os
import shutil
from pathlib import Path
from typing import Optional

import aiohttp

from config import ASSETS_DIR, HDRI_DIR, MODELS_DIR


# ── Polyhaven HDRI ───────────────────────────

POLYHAVEN_BASE = "https://api.polyhaven.com"
POLYHAVEN_DOWNLOAD = "https://dl.polyhaven.org/file/ph-assets/HDRIs/hdr/4k"


async def list_polyhaven_hdri() -> list:
    """List available HDRI skies from Polyhaven API."""
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{POLYHAVEN_BASE}/hdris", timeout=10) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
                result = []
                for name, info in data.items():
                    categories = info.get("categories", [])
                    tags = [c for c in categories if c != " "]
                    result.append({
                        "name": name,
                        "source": "polyhaven",
                        "categories": tags,
                        "tags": tags,
                        "thumbnail": f"https://cdn.polyhaven.com/asset_img/thumbs/{name}.png",
                    })
                result.sort(key=lambda x: x["name"])
                return result
    except Exception as e:
        print(f"[Polyhaven] Error listing HDRI: {e}")
        return []


async def download_polyhaven_hdri(name: str) -> Optional[str]:
    """Download a specific HDRI from Polyhaven to local assets."""
    # Check if already exists
    local_path = HDRI_DIR / f"{name}_4k.hdr"
    if local_path.exists():
        return str(local_path)

    # Download
    url = f"{POLYHAVEN_DOWNLOAD}/{name}_4k.hdr"
    print(f"[Polyhaven] Downloading {name}_4k.hdr (~30MB)...")
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, timeout=120) as resp:
                if resp.status != 200:
                    # Try 2k fallback
                    url = url.replace("_4k", "_2k")
                    async with session.get(url, timeout=120) as resp2:
                        if resp2.status != 200:
                            return None
                        local_path = HDRI_DIR / f"{name}_2k.hdr"

                total = int(resp.headers.get("content-length", 0))
                downloaded = 0
                with open(local_path, "wb") as f:
                    async for chunk in resp.content.iter_chunked(8192):
                        f.write(chunk)
                        downloaded += len(chunk)

        print(f"[Polyhaven] Downloaded: {local_path} ({downloaded/1024/1024:.1f}MB)")
        return str(local_path)
    except Exception as e:
        print(f"[Polyhaven] Download error: {e}")
        return None


# ── Sketchfab Models ─────────────────────────

async def search_sketchfab(query: str = "drone", page: int = 1) -> list:
    """Search Sketchfab for 3D models."""
    url = "https://api.sketchfab.com/v3/search"
    params = {
        "type": "models",
        "q": query,
        "page_size": 20,
        "page": page,
        "sort": "-downloadable",
    }
    headers = {"Accept": "application/json"}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, headers=headers, timeout=15) as resp:
                if resp.status != 200:
                    return []
                data = await resp.json()
                results = []
                for item in data.get("results", []):
                    results.append({
                        "id": item.get("uid", ""),
                        "name": item.get("name", ""),
                        "source": "sketchfab",
                        "thumbnail": item.get("thumbnails", {}).get("images", [{}])[0].get("url", ""),
                        "formats": [f.get("format", {}).get("type", "") for f in item.get("archives", [])],
                        "license": item.get("license", {}).get("label", "Unknown"),
                        "url": f"https://sketchfab.com/3d-models/{item.get('uid', '')}",
                        "vertex_count": item.get("vertexCount", 0),
                        "face_count": item.get("faceCount", 0),
                        "downloadable": item.get("isDownloadable", False),
                    })
                return results
    except Exception as e:
        print(f"[Sketchfab] Search error: {e}")
        return []


async def get_sketchfab_download_url(model_id: str) -> Optional[str]:
    """Get download URL for a Sketchfab model (requires API key)."""
    # Note: Sketchfab download API requires authentication
    # This returns the model page URL as a fallback
    return f"https://sketchfab.com/3d-models/{model_id}"


# ── Local Assets ──────────────────────────────

def list_local_models() -> list:
    """List locally available 3D models."""
    result = []
    if MODELS_DIR.exists():
        for f in sorted(MODELS_DIR.iterdir()):
            ext = f.suffix.lower()
            if ext in (".glb", ".gltf", ".obj", ".fbx"):
                size_mb = f.stat().st_size / (1024 * 1024)
                result.append({
                    "name": f.stem,
                    "filename": f.name,
                    "path": str(f.resolve()),
                    "source": "local",
                    "format": ext,
                    "size_mb": round(size_mb, 1),
                })
    return result


def list_local_hdri() -> list:
    """List locally available HDRI files."""
    result = []
    if HDRI_DIR.exists():
        for f in sorted(HDRI_DIR.iterdir()):
            ext = f.suffix.lower()
            if ext in (".hdr", ".exr"):
                size_mb = f.stat().st_size / (1024 * 1024)
                name = f.stem.replace("_4k", "").replace("_2k", "")
                resolution = "4K" if "_4k" in f.stem else ("2K" if "_2k" in f.stem else "Unknown")
                result.append({
                    "name": name,
                    "filename": f.name,
                    "path": str(f.resolve()),
                    "source": "local",
                    "resolution": resolution,
                    "size_mb": round(size_mb, 1),
                })
    return result


def delete_local_model(name: str) -> bool:
    """Delete a local model file by name."""
    for f in MODELS_DIR.iterdir():
        if f.stem == name:
            f.unlink()
            return True
    return False


def delete_local_hdri(name: str) -> bool:
    """Delete a local HDRI file by name."""
    for f in HDRI_DIR.iterdir():
        if f.stem == name or f.stem.startswith(name):
            f.unlink()
            return True
    return False
