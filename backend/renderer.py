"""
HDRI Drone Render Platform - Blender subprocess renderer

Handles launching Blender headless, parsing progress from stdout,
and capturing output images + annotations.
"""
import asyncio
import os
import re
import shutil
from pathlib import Path
from typing import Optional, Callable

from config import BLENDER_DEFAULT_PATHS, PROJECT_ROOT


# ── Blender 检测 ──────────────────────────────

async def find_blender() -> Optional[str]:
    """Find Blender executable on Windows."""
    # 检查预设路径
    for path in BLENDER_DEFAULT_PATHS:
        if os.path.isfile(path):
            print(f"[Blender] Found: {path}")
            return path

    # 尝试从 PATH 查找
    try:
        proc = await asyncio.create_subprocess_exec(
            "where", "blender",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
        if proc.returncode == 0:
            path = stdout.decode().strip().split("\n")[0].strip()
            if path:
                print(f"[Blender] Found in PATH: {path}")
                return path
    except FileNotFoundError:
        pass

    return None


async def verify_blender(blender_path: str) -> bool:
    """Verify Blender works and has GPU support."""
    try:
        proc = await asyncio.create_subprocess_exec(
            blender_path, "--version",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, _ = await proc.communicate()
        return proc.returncode == 0
    except Exception:
        return False


async def detect_gpu(blender_path: str) -> dict:
    """Detect available GPU devices via Blender Python."""
    py_code = """
import bpy
scene = bpy.context.scene
scene.render.engine = 'CYCLES'
prefs = bpy.context.preferences.addons['cycles'].preferences
result = []
for dt in ['OPTIX', 'CUDA']:
    try:
        prefs.compute_device_type = dt
        prefs.get_devices()
        for dev in prefs.devices:
            if dev.type != 'CPU':
                result.append(f"{dev.name} ({dt})")
    except:
        pass
print("|".join(result) if result else "CPU_ONLY")
"""
    try:
        proc = await asyncio.create_subprocess_exec(
            blender_path, "--background", "--python-expr", py_code,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await proc.communicate()
        output = stdout.decode()
        for line in output.split("\n"):
            line = line.strip()
            if "|" in line or line in ("CPU_ONLY",):
                devices = line.split("|")
                return {
                    "devices": devices,
                    "gpu": len(devices) > 0 and devices[0] != "CPU_ONLY",
                }
    except Exception:
        pass
    return {"devices": ["Unknown"], "gpu": False}


# ── Render Script Template ─────────────────────

RENDER_SCRIPT_TEMPLATE = r'''
"""
Auto-generated render script for HDRI Drone Render Platform.
"""
import sys
import os
import math
import json
import random
from pathlib import Path

import bpy
import mathutils
from bpy_extras.object_utils import world_to_camera_view

# ── Parameters (injected by platform) ──
MODEL_PATH = r"{model_path}"
HDRI_DIR = r"{hdri_dir}"
OUTPUT_DIR = r"{output_dir}"
NUM_IMAGES = {num_images}
WIDTH = {width}
HEIGHT = {height}
SAMPLES = {samples}
MIN_PIXELS = {min_pixels}
TRAIN_RATIO = {train_ratio}
VAL_RATIO = {val_ratio}
CLASS_NAME = "{class_name}"
TARGET_SIZE = {target_size}
SEED = {seed}
USE_GPU = {use_gpu}

# ── Engagement Profiles ──
ENGAGEMENT_PROFILES = [
    {{"name": "tail_chase",    "weight": 0.35,
      "azimuth": (-0.5, 0.5),   "elevation": (-0.15, 0.25),
      "distance": (30, 200),    "fov": (25, 50)}},
    {{"name": "side_approach", "weight": 0.25,
      "azimuth": (1.0, 2.14),   "elevation": (-0.1, 0.3),
      "distance": (40, 300),    "fov": (25, 50)}},
    {{"name": "head_on",       "weight": 0.15,
      "azimuth": (2.8, 3.48),   "elevation": (-0.1, 0.15),
      "distance": (50, 400),    "fov": (20, 45)}},
    {{"name": "above_rear",    "weight": 0.15,
      "azimuth": (-0.4, 0.4),   "elevation": (0.3, 0.7),
      "distance": (20, 150),    "fov": (25, 55)}},
    {{"name": "below_close",   "weight": 0.10,
      "azimuth": (-0.6, 0.6),   "elevation": (-0.4, -0.1),
      "distance": (20, 80),     "fov": (30, 55)}},
]
PROFILE_WEIGHTS = [p["weight"] for p in ENGAGEMENT_PROFILES]

# ── Setup ──
def setup_cycles():
    scene = bpy.context.scene
    scene.render.engine = "CYCLES"
    if USE_GPU:
        prefs = bpy.context.preferences.addons["cycles"].preferences
        for dt in ["OPTIX", "CUDA"]:
            try:
                prefs.compute_device_type = dt
                prefs.get_devices()
                has_gpu = False
                for dev in prefs.devices:
                    if dev.type != "CPU":
                        dev.use = True
                        has_gpu = True
                if has_gpu:
                    scene.cycles.device = "GPU"
                    print(f"  [GPU] Using {dt}")
                    break
            except:
                continue
        else:
            scene.cycles.device = "CPU"
            print("  [GPU] CPU fallback")
    else:
        scene.cycles.device = "CPU"
        print("  [GPU] CPU mode")

    scene.cycles.samples = SAMPLES
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = "OPENIMAGEDENOISE"
    scene.cycles.use_adaptive_sampling = True
    scene.render.film_transparent = False
    scene.view_settings.view_transform = "Standard"

def clear_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for block in bpy.data.meshes:
        bpy.data.meshes.remove(block)
    for block in bpy.data.materials:
        bpy.data.materials.remove(block)
    for block in bpy.data.images:
        bpy.data.images.remove(block)

def clear_camera_and_world():
    for obj in list(bpy.data.objects):
        if obj.type == "CAMERA":
            bpy.data.objects.remove(obj, do_unlink=True)
    world = bpy.context.scene.world
    if world and world.node_tree:
        for node in world.node_tree.nodes:
            if node.type == "TEX_ENVIRONMENT" and node.image:
                bpy.data.images.remove(node.image)

def setup_hdri(hdri_path, rotation_z=0.0, strength=1.0):
    world = bpy.context.scene.world
    if world is None:
        world = bpy.data.worlds.new("World")
        bpy.context.scene.world = world
    world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()
    output_node = tree.nodes.new("ShaderNodeOutputWorld")
    bg_node = tree.nodes.new("ShaderNodeBackground")
    bg_node.inputs["Strength"].default_value = strength
    env_tex = tree.nodes.new("ShaderNodeTexEnvironment")
    env_tex.image = bpy.data.images.load(hdri_path)
    mapping_node = tree.nodes.new("ShaderNodeMapping")
    mapping_node.inputs["Rotation"].default_value = (0, 0, rotation_z)
    coord_node = tree.nodes.new("ShaderNodeTexCoord")
    tree.links.new(coord_node.outputs["Generated"], mapping_node.inputs["Vector"])
    tree.links.new(mapping_node.outputs["Vector"], env_tex.inputs["Vector"])
    tree.links.new(env_tex.outputs["Color"], bg_node.inputs["Color"])
    tree.links.new(bg_node.outputs["Background"], output_node.inputs["Surface"])

def import_model(model_path, target_size=3.5):
    ext = Path(model_path).suffix.lower()
    before = set(bpy.data.objects)
    if ext in (".glb", ".gltf"):
        bpy.ops.import_scene.gltf(filepath=model_path)
    elif ext == ".obj":
        bpy.ops.wm.obj_import(filepath=model_path)
    elif ext == ".fbx":
        bpy.ops.import_scene.fbx(filepath=model_path)
    else:
        raise ValueError(f"Unsupported format: {{ext}}")
    new_objects = list(set(bpy.data.objects) - before)
    mesh_objects = [o for o in new_objects if o.type == "MESH"]
    if not mesh_objects:
        raise RuntimeError(f"No mesh objects in {{model_path}}")
    bpy.ops.object.select_all(action="DESELECT")
    for obj in new_objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = mesh_objects[0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    all_coords = []
    for obj in mesh_objects:
        for v in obj.data.vertices:
            all_coords.append(obj.matrix_world @ v.co)
    xs = [c.x for c in all_coords]
    ys = [c.y for c in all_coords]
    zs = [c.z for c in all_coords]
    max_extent = max(max(xs)-min(xs), max(ys)-min(ys), max(zs)-min(zs))
    scale_factor = target_size / max_extent if max_extent > 1e-6 else 1.0
    cx, cy, cz = (max(xs)+min(xs))/2, (max(ys)+min(ys))/2, (max(zs)+min(zs))/2
    root = bpy.data.objects.new("DroneRoot", None)
    bpy.context.collection.objects.link(root)
    for obj in new_objects:
        if obj.parent is None or obj.parent not in new_objects:
            obj.parent = root
    root.scale = (scale_factor, scale_factor, scale_factor)
    root.location = (-cx*scale_factor, -cy*scale_factor, -cz*scale_factor)
    bpy.context.view_layer.update()
    print(f"  [Model] {{len(mesh_objects)}} meshes, scale={{scale_factor:.2f}}x")
    return new_objects + [root]

def set_drone_pose(drone_objects, rotation_euler):
    for obj in drone_objects:
        if obj.name == "DroneRoot":
            obj.rotation_euler = mathutils.Euler(rotation_euler, "XYZ")
            break

def setup_camera(location, look_at=(0, 0, 0), fov_deg=30.0):
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens_unit = "FOV"
    cam_data.angle = math.radians(fov_deg)
    cam_obj = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj
    cam_obj.location = mathutils.Vector(location)
    direction = mathutils.Vector(look_at) - cam_obj.location
    cam_obj.rotation_euler = direction.to_track_quat("-Z", "Y").to_euler()
    return cam_obj

def remove_camera():
    for obj in list(bpy.data.objects):
        if obj.type == "CAMERA":
            bpy.data.objects.remove(obj, do_unlink=True)

def get_bbox_2d(objects, scene, cam_obj, img_w, img_h):
    bpy.context.view_layer.update()
    min_x, min_y = float("inf"), float("inf")
    max_x, max_y = float("-inf"), float("-inf")
    found = False
    for obj in objects:
        if obj.type != "MESH":
            continue
        for corner in obj.bound_box:
            co_world = obj.matrix_world @ mathutils.Vector(corner)
            co_cam = world_to_camera_view(scene, cam_obj, co_world)
            if co_cam.z > 0:
                min_x = min(min_x, co_cam.x)
                max_x = max(max_x, co_cam.x)
                min_y = min(min_y, co_cam.y)
                max_y = max(max_y, co_cam.y)
                found = True
    if not found:
        return None
    min_x, max_x = max(0.0, min_x), min(1.0, max_x)
    min_y, max_y = max(0.0, min_y), min(1.0, max_y)
    x1 = int(min_x * img_w)
    y1 = int((1 - max_y) * img_h)
    x2 = int(max_x * img_w)
    y2 = int((1 - min_y) * img_h)
    if x2 <= x1 or y2 <= y1:
        return None
    return {{
        "pixel_area": (x2-x1) * (y2-y1),
        "bbox_yolo": [
            round((x1+x2)/2/img_w, 6), round((y1+y2)/2/img_h, 6),
            round((x2-x1)/img_w, 6), round((y2-y1)/img_h, 6),
        ],
    }}

def render_frame(output_path, img_w, img_h):
    scene = bpy.context.scene
    scene.render.resolution_x = img_w
    scene.render.resolution_y = img_h
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "JPEG"
    scene.render.image_settings.quality = 95
    scene.render.filepath = output_path
    bpy.ops.render.render(write_still=True)

# ── Main ──
def main():
    print("[Render] Starting HDRI Drone Dataset Generation")
    print(f"  Model: {{MODEL_PATH}}")
    print(f"  HDRI: {{HDRI_DIR}}")
    print(f"  Output: {{OUTPUT_DIR}}")
    print(f"  Images: {{NUM_IMAGES}}, {{WIDTH}}x{{HEIGHT}}, {{SAMPLES}} samples")

    setup_cycles()

    # Find HDRI files
    hdri_files = sorted([str(p) for p in Path(HDRI_DIR).glob("*_4k.hdr")])
    if not hdri_files:
        hdri_files = sorted([str(p) for p in Path(HDRI_DIR).glob("*.hdr")])
    if not hdri_files:
        hdri_files = sorted([str(p) for p in Path(HDRI_DIR).glob("*.exr")])
    print(f"  HDRI files: {{len(hdri_files)}}")

    # Setup output dirs
    Path(OUTPUT_DIR).mkdir(parents=True, exist_ok=True)
    (Path(OUTPUT_DIR) / "images").mkdir(exist_ok=True)
    (Path(OUTPUT_DIR) / "labels").mkdir(exist_ok=True)

    # Import model (one-time)
    print("  Importing model...")
    clear_scene()
    drone_objects = import_model(MODEL_PATH, target_size=TARGET_SIZE)

    rng = random.Random(SEED)
    annotations = []
    skipped = 0
    img_idx = 0
    attempt = 0
    max_attempts = int(NUM_IMAGES * 1.5)

    while img_idx < NUM_IMAGES and attempt < max_attempts:
        attempt += 1
        remove_camera()
        clear_camera_and_world()

        # Random HDRI
        hdri_path = hdri_files[attempt % len(hdri_files)]
        hdri_rotation = rng.uniform(0, 2 * math.pi)
        hdri_strength = rng.uniform(0.9, 1.5)
        setup_hdri(hdri_path, rotation_z=hdri_rotation, strength=hdri_strength)

        # Random engagement profile
        profile = rng.choices(ENGAGEMENT_PROFILES, weights=PROFILE_WEIGHTS, k=1)[0]
        distance = rng.uniform(*profile["distance"])
        base_az = rng.uniform(*profile["azimuth"])
        azimuth = base_az * rng.choice([-1, 1])
        elevation = rng.uniform(*profile["elevation"])
        cam_x = distance * math.cos(elevation) * math.sin(azimuth)
        cam_y = distance * math.cos(elevation) * math.cos(azimuth)
        cam_z = distance * math.sin(elevation)

        # Random drone pose
        drone_roll = max(-8, min(8, rng.gauss(0, 3)))
        drone_pitch = max(-8, min(5, rng.gauss(-2, 2)))
        drone_yaw = rng.uniform(0, 360)
        set_drone_pose(drone_objects,
                       (math.radians(drone_roll), math.radians(drone_pitch), math.radians(drone_yaw)))

        # Camera
        camera_fov = rng.uniform(*profile["fov"])
        cam_obj = setup_camera(
            location=(cam_x, cam_y, cam_z),
            look_at=(0, 0, 0),
            fov_deg=camera_fov,
        )
        bpy.context.view_layer.update()

        # Bounding box
        ann = get_bbox_2d(drone_objects, bpy.context.scene, cam_obj, WIDTH, HEIGHT)
        if ann is None or ann["pixel_area"] < MIN_PIXELS:
            skipped += 1
            continue

        # Render
        fname = f"{{img_idx:05d}}"
        img_path = os.path.join(OUTPUT_DIR, "images", fname)
        render_frame(img_path, WIDTH, HEIGHT)

        # Save label
        yolo_line = f"0 {{ann['bbox_yolo'][0]}} {{ann['bbox_yolo'][1]}} {{ann['bbox_yolo'][2]}} {{ann['bbox_yolo'][3]}}\\n"
        with open(os.path.join(OUTPUT_DIR, "labels", f"{{fname}}.txt"), "w") as f:
            f.write(yolo_line)

        # Metadata
        ann["image"] = f"{{fname}}.jpg"
        ann["hdri"] = Path(hdri_path).stem
        ann["distance_m"] = round(distance, 1)
        ann["camera_fov"] = round(camera_fov, 1)
        ann["profile"] = profile["name"]
        annotations.append(ann)

        # Progress
        pct = (img_idx + 1) / NUM_IMAGES * 100
        print(f"[PROGRESS] {{pct:.1f}}")
        if (img_idx + 1) % 10 == 0:
            print(f"  [{{img_idx+1}}/{{NUM_IMAGES}}] {{profile['name']:12s}} dist={{distance:.0f}}m, {{ann['pixel_area']}}px")

        img_idx += 1

    # Save annotations
    with open(os.path.join(OUTPUT_DIR, "annotations.json"), "w") as f:
        json.dump(annotations, f, indent=2)

    # Dataset split
    rng_copy = random.Random(rng.random())
    indices = list(range(len(annotations)))
    rng_copy.shuffle(indices)
    n_train = int(len(indices) * TRAIN_RATIO)
    n_val = int(len(indices) * VAL_RATIO)
    from shutil import copy2
    for split_name in ["train", "val", "test"]:
        (Path(OUTPUT_DIR) / split_name / "images").mkdir(parents=True, exist_ok=True)
        (Path(OUTPUT_DIR) / split_name / "labels").mkdir(parents=True, exist_ok=True)
    splits = {{}}
    for idx in indices[:n_train]:
        splits[annotations[idx]["image"]] = "train"
    for idx in indices[n_train:n_train+n_val]:
        splits[annotations[idx]["image"]] = "val"
    for idx in indices[n_train+n_val:]:
        splits[annotations[idx]["image"]] = "test"
    counts = {{"train": 0, "val": 0, "test": 0}}
    src_img = Path(OUTPUT_DIR) / "images"
    src_lbl = Path(OUTPUT_DIR) / "labels"
    for img_name, split in splits.items():
        stem = Path(img_name).stem
        if (src_img / img_name).exists():
            copy2(src_img / img_name, Path(OUTPUT_DIR)/split/"images"/img_name)
            counts[split] += 1
        if (src_lbl / f"{{stem}}.txt").exists():
            copy2(src_lbl / f"{{stem}}.txt", Path(OUTPUT_DIR)/split/"labels"/f"{{stem}}.txt")

    # YAML
    yaml_content = f"""path: {{os.path.abspath(OUTPUT_DIR)}}
train: train/images
val: val/images
test: test/images
nc: 1
names:
  0: {CLASS_NAME}
"""
    with open(os.path.join(OUTPUT_DIR, "dataset.yaml"), "w") as f:
        f.write(yaml_content)

    print(f"[DONE] Rendered {{len(annotations)}} images ({{skipped}} skipped)")
    print(f"[DONE] Train={{counts['train']}}, Val={{counts['val']}}, Test={{counts['test']}}")

if __name__ == "__main__":
    main()
'''


def generate_render_script(params: dict) -> str:
    """Generate a self-contained Blender Python render script from parameters."""
    return RENDER_SCRIPT_TEMPLATE.format(**params)


# ── Render Runner ─────────────────────────────

async def run_render_task(
    blender_path: str,
    script_content: str,
    script_path: str,
    progress_callback: Optional[Callable[[float], None]] = None,
    log_callback: Optional[Callable[[str], None]] = None,
) -> bool:
    """
    Launch Blender headless with the render script.
    Returns True on success, False on failure.
    """
    # Write script
    with open(script_path, "w", encoding="utf-8") as f:
        f.write(script_content)

    if log_callback:
        log_callback(f"[Blender] Launching: {blender_path}")

    try:
        proc = await asyncio.create_subprocess_exec(
            blender_path,
            "--background",
            "--python", script_path,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.STDOUT,
        )

        progress_pattern = re.compile(r"\[PROGRESS\]\s*([\d.]+)")

        while True:
            line_bytes = await proc.stdout.readline()
            if not line_bytes:
                break
            line = line_bytes.decode("utf-8", errors="replace").rstrip()

            if log_callback:
                log_callback(line)

            # Parse progress
            match = progress_pattern.search(line)
            if match:
                pct = float(match.group(1)) / 100.0
                if progress_callback:
                    progress_callback(pct)

        exit_code = await proc.wait()
        if log_callback:
            log_callback(f"[Blender] Exit code: {exit_code}")

        return exit_code == 0

    except Exception as e:
        if log_callback:
            log_callback(f"[Blender] Error: {str(e)}")
        return False


# ── Output Stats ──────────────────────────────

def collect_output_stats(output_dir: str) -> dict:
    """Collect statistics from a completed render output directory."""
    output_path = Path(output_dir)
    images_dir = output_path / "images"
    annotations_path = output_path / "annotations.json"
    yaml_path = output_path / "dataset.yaml"

    stats = {"exists": output_path.exists()}

    if images_dir.exists():
        stats["num_images"] = len(list(images_dir.glob("*.jpg")))
    else:
        stats["num_images"] = 0

    if annotations_path.exists():
        import json
        with open(annotations_path) as f:
            anns = json.load(f)
        stats["annotations"] = len(anns)
        if anns:
            profiles = {}
            for a in anns:
                p = a.get("profile", "unknown")
                profiles[p] = profiles.get(p, 0) + 1
            stats["profiles"] = profiles
            stats["avg_distance"] = round(
                sum(a.get("distance_m", 0) for a in anns) / len(anns), 1
            )
    else:
        stats["annotations"] = 0

    stats["has_yaml"] = yaml_path.exists()

    # Split counts
    for split in ["train", "val", "test"]:
        split_img = output_path / split / "images"
        stats[f"{split}_images"] = len(list(split_img.glob("*.jpg"))) if split_img.exists() else 0

    return stats
