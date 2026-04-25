"""
Blender Cycles Headless Renderer — Synthetic Drone Detection Dataset Generator
HDRI IBL + 3D Drone Model → Photorealistic synthetic images + YOLO annotations.

Usage:
    /path/to/blender --background --python render_cycles.py -- \
        --model models/dji_mavic_3.glb \
        --hdri-dir hdri \
        --output output/dataset \
        --num 500
"""

import sys
import os
import json
import math
import random
import shutil
from pathlib import Path

import bpy
import mathutils


# ──────────────────────────────────────────────
# CLI
# ──────────────────────────────────────────────

def parse_args():
    argv = sys.argv
    if "--" in argv:
        argv = argv[argv.index("--") + 1:]
    else:
        argv = []

    import argparse
    parser = argparse.ArgumentParser(description="Blender Cycles drone dataset generator")
    parser.add_argument("--model", required=True, help="Path to .glb/.obj drone model")
    parser.add_argument("--hdri-dir", default="hdri", help="Directory with .hdr/.exr files")
    parser.add_argument("--output", default="output/dataset", help="Output directory")
    parser.add_argument("--num", type=int, default=300, help="Total number of images")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--samples", type=int, default=32, help="Cycles samples per pixel")
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--min-pixels", type=int, default=100,
                        help="Minimum target pixel area to keep")
    parser.add_argument("--train-ratio", type=float, default=0.8)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--class-name", default="drone", help="Object class name")
    parser.add_argument("--target-size", type=float, default=3.5,
                        help="Normalize model to this length (meters)")
    return parser.parse_args(argv)


# ──────────────────────────────────────────────
# Renderer setup
# ──────────────────────────────────────────────

def setup_cycles(samples: int = 32):
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'

    prefs = bpy.context.preferences.addons['cycles'].preferences
    for device_type in ['OPTIX', 'CUDA', 'NONE']:
        try:
            prefs.compute_device_type = device_type
            prefs.get_devices()
            if device_type != 'NONE':
                has_gpu = False
                for dev in prefs.devices:
                    if dev.type != 'CPU':
                        dev.use = True
                        has_gpu = True
                if has_gpu:
                    scene.cycles.device = 'GPU'
                    print(f"  Render device: GPU ({device_type})")
                    break
        except Exception:
            continue
    else:
        scene.cycles.device = 'CPU'
        print("  Render device: CPU")

    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = 'OPENIMAGEDENOISE'
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.01
    scene.render.film_transparent = False
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'


# ──────────────────────────────────────────────
# Scene management
# ──────────────────────────────────────────────

def clear_all():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for block in bpy.data.meshes:
        bpy.data.meshes.remove(block)
    for block in bpy.data.materials:
        bpy.data.materials.remove(block)
    for block in bpy.data.images:
        bpy.data.images.remove(block)


def clear_camera_and_world():
    """Remove camera and world nodes only, keep drone model intact."""
    for obj in list(bpy.data.objects):
        if obj.type == 'CAMERA':
            bpy.data.objects.remove(obj, do_unlink=True)

    world = bpy.context.scene.world
    if world and world.node_tree:
        for node in world.node_tree.nodes:
            if node.type == 'TEX_ENVIRONMENT':
                if node.image:
                    bpy.data.images.remove(node.image)


def setup_hdri(hdri_path: str, rotation_z: float = 0.0, strength: float = 1.0):
    world = bpy.context.scene.world
    if world is None:
        world = bpy.data.worlds.new("World")
        bpy.context.scene.world = world

    world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()

    output_node = tree.nodes.new('ShaderNodeOutputWorld')
    bg_node = tree.nodes.new('ShaderNodeBackground')
    bg_node.inputs['Strength'].default_value = strength
    env_tex = tree.nodes.new('ShaderNodeTexEnvironment')
    env_tex.image = bpy.data.images.load(hdri_path)
    mapping_node = tree.nodes.new('ShaderNodeMapping')
    mapping_node.inputs['Rotation'].default_value = (0, 0, rotation_z)
    coord_node = tree.nodes.new('ShaderNodeTexCoord')

    tree.links.new(coord_node.outputs['Generated'], mapping_node.inputs['Vector'])
    tree.links.new(mapping_node.outputs['Vector'], env_tex.inputs['Vector'])
    tree.links.new(env_tex.outputs['Color'], bg_node.inputs['Color'])
    tree.links.new(bg_node.outputs['Background'], output_node.inputs['Surface'])


# ──────────────────────────────────────────────
# Model import (one-time)
# ──────────────────────────────────────────────

def import_model(model_path: str, target_size: float = 3.5) -> list:
    ext = Path(model_path).suffix.lower()
    before = set(bpy.data.objects)

    if ext in ('.glb', '.gltf'):
        bpy.ops.import_scene.gltf(filepath=model_path)
    elif ext == '.obj':
        bpy.ops.wm.obj_import(filepath=model_path)
    elif ext == '.fbx':
        bpy.ops.import_scene.fbx(filepath=model_path)
    else:
        raise ValueError(f"Unsupported format: {ext}")

    new_objects = list(set(bpy.data.objects) - before)
    mesh_objects = [o for o in new_objects if o.type == 'MESH']

    if not mesh_objects:
        raise RuntimeError(f"No mesh objects in {model_path}")

    bpy.ops.object.select_all(action='DESELECT')
    for obj in new_objects:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = mesh_objects[0]
    bpy.ops.object.transform_apply(location=True, rotation=True, scale=True)
    bpy.context.view_layer.update()

    all_coords = []
    for obj in mesh_objects:
        for v in obj.data.vertices:
            all_coords.append(obj.matrix_world @ v.co)

    xs = [c.x for c in all_coords]
    ys = [c.y for c in all_coords]
    zs = [c.z for c in all_coords]
    max_extent = max(max(xs)-min(xs), max(ys)-min(ys), max(zs)-min(zs))

    scale_factor = target_size / max_extent if max_extent > 1e-6 else 1.0
    cx = (max(xs)+min(xs))/2
    cy = (max(ys)+min(ys))/2
    cz = (max(zs)+min(zs))/2

    root = bpy.data.objects.new("DroneRoot", None)
    bpy.context.collection.objects.link(root)
    for obj in new_objects:
        if obj.parent is None or obj.parent not in new_objects:
            obj.parent = root

    root.scale = (scale_factor, scale_factor, scale_factor)
    root.location = (-cx*scale_factor, -cy*scale_factor, -cz*scale_factor)
    bpy.context.view_layer.update()

    total_v = sum(len(o.data.vertices) for o in mesh_objects)
    total_f = sum(len(o.data.polygons) for o in mesh_objects)
    print(f"  Model: {total_v} verts, {total_f} faces, scale={scale_factor:.2f}x")

    return new_objects + [root]


def reset_drone_pose(drone_objects: list):
    """Reset drone to origin with no rotation."""
    for obj in drone_objects:
        if obj.name == "DroneRoot":
            base_loc = obj.location.copy()
            obj.rotation_euler = (0, 0, 0)
            break


def set_drone_pose(drone_objects: list, rotation_euler):
    for obj in drone_objects:
        if obj.name == "DroneRoot":
            obj.rotation_euler = mathutils.Euler(rotation_euler, 'XYZ')
            break


# ──────────────────────────────────────────────
# Camera
# ──────────────────────────────────────────────

def setup_camera(location, look_at=(0, 0, 0), fov_deg: float = 30.0):
    cam_data = bpy.data.cameras.new("Camera")
    cam_data.lens_unit = 'FOV'
    cam_data.angle = math.radians(fov_deg)

    cam_obj = bpy.data.objects.new("Camera", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj
    cam_obj.location = mathutils.Vector(location)

    direction = mathutils.Vector(look_at) - cam_obj.location
    rot_quat = direction.to_track_quat('-Z', 'Y')
    cam_obj.rotation_euler = rot_quat.to_euler()
    return cam_obj


def remove_camera():
    for obj in list(bpy.data.objects):
        if obj.type == 'CAMERA':
            cam_data = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if cam_data and cam_data.users == 0:
                bpy.data.cameras.remove(cam_data)


# ──────────────────────────────────────────────
# Bounding box
# ──────────────────────────────────────────────

def get_bbox_2d(objects, scene, cam_obj, img_w, img_h):
    from bpy_extras.object_utils import world_to_camera_view
    bpy.context.view_layer.update()

    min_x, min_y = float('inf'), float('inf')
    max_x, max_y = float('-inf'), float('-inf')
    found = False

    for obj in objects:
        if obj.type != 'MESH':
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

    return {
        "bbox_xyxy": [x1, y1, x2, y2],
        "bbox_yolo": [
            round((x1+x2)/2/img_w, 6), round((y1+y2)/2/img_h, 6),
            round((x2-x1)/img_w, 6), round((y2-y1)/img_h, 6),
        ],
        "pixel_area": (x2-x1) * (y2-y1),
    }


# ──────────────────────────────────────────────
# Render
# ──────────────────────────────────────────────

def render_frame(output_path: str, img_w: int, img_h: int):
    scene = bpy.context.scene
    scene.render.resolution_x = img_w
    scene.render.resolution_y = img_h
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'JPEG'
    scene.render.image_settings.quality = 95
    scene.render.filepath = output_path
    bpy.ops.render.render(write_still=True)


# ──────────────────────────────────────────────
# Engagement profiles
# ──────────────────────────────────────────────

ENGAGEMENT_PROFILES = [
    {"name": "tail_chase",    "weight": 0.35,
     "azimuth": (-0.5, 0.5),   "elevation": (-0.15, 0.25),
     "distance": (30, 200),    "fov": (25, 50)},
    {"name": "side_approach", "weight": 0.25,
     "azimuth": (1.0, 2.14),   "elevation": (-0.1, 0.3),
     "distance": (40, 300),    "fov": (25, 50)},
    {"name": "head_on",       "weight": 0.15,
     "azimuth": (2.8, 3.48),   "elevation": (-0.1, 0.15),
     "distance": (50, 400),    "fov": (20, 45)},
    {"name": "above_rear",    "weight": 0.15,
     "azimuth": (-0.4, 0.4),   "elevation": (0.3, 0.7),
     "distance": (20, 150),    "fov": (25, 55)},
    {"name": "below_close",   "weight": 0.10,
     "azimuth": (-0.6, 0.6),   "elevation": (-0.4, -0.1),
     "distance": (20, 80),     "fov": (30, 55)},
]
PROFILE_WEIGHTS = [p["weight"] for p in ENGAGEMENT_PROFILES]


# ──────────────────────────────────────────────
# Dataset split & YAML
# ──────────────────────────────────────────────

def split_dataset(output_dir: str, annotations: list,
                  train_r: float, val_r: float, rng: random.Random):
    """Move images/labels into train/val/test splits."""
    rng_copy = random.Random(rng.random())
    indices = list(range(len(annotations)))
    rng_copy.shuffle(indices)

    n = len(indices)
    n_train = int(n * train_r)
    n_val = int(n * val_r)

    splits = {}
    for idx in indices[:n_train]:
        splits[annotations[idx]["image"]] = "train"
    for idx in indices[n_train:n_train+n_val]:
        splits[annotations[idx]["image"]] = "val"
    for idx in indices[n_train+n_val:]:
        splits[annotations[idx]["image"]] = "test"

    for split_name in ["train", "val", "test"]:
        (Path(output_dir) / split_name / "images").mkdir(parents=True, exist_ok=True)
        (Path(output_dir) / split_name / "labels").mkdir(parents=True, exist_ok=True)

    src_img_dir = Path(output_dir) / "images"
    src_lbl_dir = Path(output_dir) / "labels"

    counts = {"train": 0, "val": 0, "test": 0}
    for img_name, split_name in splits.items():
        stem = Path(img_name).stem
        img_src = src_img_dir / img_name
        lbl_src = src_lbl_dir / f"{stem}.txt"

        if img_src.exists():
            shutil.copy2(img_src, Path(output_dir)/split_name/"images"/img_name)
            counts[split_name] += 1
        if lbl_src.exists():
            shutil.copy2(lbl_src, Path(output_dir)/split_name/"labels"/f"{stem}.txt")

    print(f"  Split: train={counts['train']}, val={counts['val']}, test={counts['test']}")
    return counts


def write_dataset_yaml(output_dir: str, class_name: str):
    abs_dir = os.path.abspath(output_dir)
    yaml_content = f"""path: {abs_dir}
train: train/images
val: val/images
test: test/images

nc: 1
names:
  0: {class_name}
"""
    yaml_path = os.path.join(output_dir, "dataset.yaml")
    with open(yaml_path, "w") as f:
        f.write(yaml_content)
    print(f"  dataset.yaml → {yaml_path}")


# ──────────────────────────────────────────────
# Main generation loop
# ──────────────────────────────────────────────

def generate_dataset(args):
    model_path = os.path.abspath(args.model)
    hdri_dir = os.path.abspath(args.hdri_dir)
    output_dir = os.path.abspath(args.output)

    Path(output_dir).mkdir(parents=True, exist_ok=True)
    (Path(output_dir) / "images").mkdir(exist_ok=True)
    (Path(output_dir) / "labels").mkdir(exist_ok=True)

    hdri_4k = sorted([str(p) for p in Path(hdri_dir).glob("*_4k.hdr")])
    if hdri_4k:
        hdri_files = hdri_4k
        print(f"Found {len(hdri_files)} HDRI files (4K)")
    else:
        hdri_files = sorted([str(p) for p in Path(hdri_dir).glob("*.hdr")])
        if not hdri_files:
            hdri_files = sorted([str(p) for p in Path(hdri_dir).glob("*.exr")])
        if not hdri_files:
            raise FileNotFoundError(f"No .hdr/.exr files in {hdri_dir}")
        print(f"Found {len(hdri_files)} HDRI files (2K fallback)")

    print("\nSetting up Cycles renderer...")
    setup_cycles(samples=args.samples)

    print(f"\nImporting model (one-time): {model_path}")
    clear_all()
    drone_objects = import_model(model_path, target_size=args.target_size)

    rng = random.Random(args.seed)
    annotations = []
    skipped = 0
    img_idx = 0

    print(f"\nGenerating {args.num} images (min {args.min_pixels}px)...")
    attempt = 0
    max_attempts = int(args.num * 1.5)

    while img_idx < args.num and attempt < max_attempts:
        attempt += 1

        remove_camera()
        clear_camera_and_world()

        hdri_path = hdri_files[attempt % len(hdri_files)]
        hdri_rotation = rng.uniform(0, 2 * math.pi)
        hdri_strength = rng.uniform(0.9, 1.5)
        setup_hdri(hdri_path, rotation_z=hdri_rotation, strength=hdri_strength)

        profile = rng.choices(ENGAGEMENT_PROFILES, weights=PROFILE_WEIGHTS, k=1)[0]
        distance = rng.uniform(*profile["distance"])

        base_az = rng.uniform(*profile["azimuth"])
        azimuth = base_az * rng.choice([-1, 1])
        elevation = rng.uniform(*profile["elevation"])

        cam_x = distance * math.cos(elevation) * math.sin(azimuth)
        cam_y = distance * math.cos(elevation) * math.cos(azimuth)
        cam_z = distance * math.sin(elevation)

        drone_roll = rng.gauss(0, math.radians(3))
        drone_roll = max(math.radians(-8), min(math.radians(8), drone_roll))
        drone_pitch = rng.gauss(math.radians(-2), math.radians(2))
        drone_pitch = max(math.radians(-8), min(math.radians(5), drone_pitch))
        drone_yaw = rng.uniform(0, 2 * math.pi)
        set_drone_pose(drone_objects, (drone_roll, drone_pitch, drone_yaw))

        camera_fov = rng.uniform(*profile["fov"])
        cam_obj = setup_camera(
            location=(cam_x, cam_y, cam_z),
            look_at=(0, 0, 0),
            fov_deg=camera_fov,
        )

        bpy.context.view_layer.update()

        ann = get_bbox_2d(drone_objects, bpy.context.scene, cam_obj,
                          args.width, args.height)

        if ann is None or ann["pixel_area"] < args.min_pixels:
            skipped += 1
            continue

        fname = f"{img_idx:05d}"
        img_path = os.path.join(output_dir, "images", fname)
        render_frame(img_path, args.width, args.height)

        yolo_line = (f"0 {ann['bbox_yolo'][0]} {ann['bbox_yolo'][1]} "
                     f"{ann['bbox_yolo'][2]} {ann['bbox_yolo'][3]}\n")
        with open(os.path.join(output_dir, "labels", f"{fname}.txt"), "w") as f:
            f.write(yolo_line)

        ann["image"] = f"{fname}.jpg"
        ann["hdri"] = Path(hdri_path).stem
        ann["distance_m"] = round(distance, 1)
        ann["camera_fov"] = round(camera_fov, 1)
        ann["profile"] = profile["name"]
        ann["drone_roll_deg"] = round(math.degrees(drone_roll), 1)
        ann["drone_pitch_deg"] = round(math.degrees(drone_pitch), 1)
        annotations.append(ann)

        if (img_idx + 1) % 10 == 0 or img_idx == 0:
            print(f"  [{img_idx+1}/{args.num}] {profile['name']:12s} "
                  f"dist={distance:.0f}m, {ann['pixel_area']}px, "
                  f"fov={camera_fov:.0f}°")

        img_idx += 1

    with open(os.path.join(output_dir, "annotations.json"), "w") as f:
        json.dump(annotations, f, indent=2)

    print(f"\nRendered {len(annotations)} images ({skipped} skipped)")

    print("\nSplitting dataset...")
    counts = split_dataset(output_dir, annotations,
                           args.train_ratio, args.val_ratio, rng)

    print("\nWriting dataset.yaml...")
    write_dataset_yaml(output_dir, args.class_name)

    print(f"\n{'='*50}")
    print(f"Dataset ready: {output_dir}")
    print(f"  Total images: {len(annotations)}")
    print(f"  Train: {counts['train']}, Val: {counts['val']}, Test: {counts['test']}")
    print(f"  Config: {output_dir}/dataset.yaml")
    print(f"  Use: yolo detect train data={output_dir}/dataset.yaml")
    print(f"{'='*50}")


if __name__ == "__main__":
    args = parse_args()
    generate_dataset(args)
