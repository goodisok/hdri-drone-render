"""
Blender EEVEE Real-time Renderer — Drone Tracking Camera Simulator

Simulates an airborne camera tracking a target drone in real-time.
Outputs frames via ZMQ PUB socket for downstream YOLOv8 inference
or saves to a shared-memory ring buffer.

Modes:
  demo   — Built-in approach trajectory (no external input needed)
  server — Receives 6DoF poses via ZMQ SUB from a dynamics engine (Gazebo/PX4)

Usage:
    blender --background --python render_eevee_realtime.py -- \
        --model models/dji_mavic_3.glb \
        --hdri-dir hdri \
        --mode demo \
        --duration 15 \
        --width 1920 --height 1080

    # Receive frames in another process:
    python3 -c "
    import zmq, numpy as np, cv2
    ctx = zmq.Context(); sub = ctx.socket(zmq.SUB)
    sub.connect('tcp://127.0.0.1:5555'); sub.setsockopt(zmq.SUBSCRIBE, b'')
    while True:
        header = sub.recv_json(); buf = sub.recv()
        img = np.frombuffer(buf, dtype=np.uint8).reshape(header['h'], header['w'], 3)
        cv2.imshow('cam', img[...,::-1]); cv2.waitKey(1)
    "
"""

import sys
import os
import math
import time
import struct
import json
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
    p = argparse.ArgumentParser(description="EEVEE real-time drone camera simulator")
    p.add_argument("--model", required=True, help="Path to .glb drone model")
    p.add_argument("--hdri-dir", default="hdri", help="Directory with .hdr files")
    p.add_argument("--hdri", default=None, help="Specific HDRI file to use")
    p.add_argument("--mode", choices=["demo", "server"], default="demo")
    p.add_argument("--width", type=int, default=1920)
    p.add_argument("--height", type=int, default=1080)
    p.add_argument("--duration", type=float, default=15.0,
                   help="Demo trajectory duration (seconds)")
    p.add_argument("--zmq-pub-port", type=int, default=5555,
                   help="ZMQ PUB port for frame output")
    p.add_argument("--zmq-sub-port", type=int, default=5556,
                   help="ZMQ SUB port for pose input (server mode)")
    p.add_argument("--save-frames", default=None,
                   help="Directory to save rendered frames (optional)")
    p.add_argument("--target-size", type=float, default=3.5)
    p.add_argument("--eevee-samples", type=int, default=16,
                   help="EEVEE TAA samples (lower=faster, 1=fastest)")
    p.add_argument("--fps-target", type=float, default=30.0)
    p.add_argument("--fallback", choices=["eevee", "workbench", "cycles-low"],
                   default="eevee",
                   help="Render engine to use (auto-fallback if EEVEE fails)")
    return p.parse_args(argv)


# ──────────────────────────────────────────────
# Render engine setup
# ──────────────────────────────────────────────

def setup_eevee(samples: int = 16):
    scene = bpy.context.scene
    engine_name = 'BLENDER_EEVEE_NEXT'
    try:
        scene.render.engine = engine_name
    except TypeError:
        engine_name = 'BLENDER_EEVEE'
        scene.render.engine = engine_name

    eevee = scene.eevee
    eevee.taa_render_samples = samples
    eevee.use_gtao = True
    eevee.use_bloom = False

    if hasattr(eevee, 'use_ssr'):
        eevee.use_ssr = False
    if hasattr(eevee, 'use_motion_blur'):
        eevee.use_motion_blur = False

    scene.render.film_transparent = False
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    print(f"  Engine: {engine_name}, TAA samples={samples}")
    return engine_name


def setup_workbench():
    """Ultra-fast fallback: Workbench solid mode."""
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.display.shading.light = 'STUDIO'
    scene.display.shading.color_type = 'MATERIAL'
    scene.render.film_transparent = False
    scene.view_settings.view_transform = 'Standard'
    print("  Engine: WORKBENCH (fast fallback)")
    return 'BLENDER_WORKBENCH'


def setup_cycles_low(samples: int = 4):
    """Low-sample Cycles as a quality fallback."""
    scene = bpy.context.scene
    scene.render.engine = 'CYCLES'
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.denoiser = 'OPENIMAGEDENOISE'
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.05
    scene.cycles.device = 'CPU'
    scene.render.film_transparent = False
    scene.view_settings.view_transform = 'Standard'
    scene.view_settings.look = 'None'
    print(f"  Engine: CYCLES (low quality), samples={samples}")
    return 'CYCLES'


# ──────────────────────────────────────────────
# Scene helpers (reused from render_cycles.py)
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


def setup_hdri(hdri_path: str, rotation_z: float = 0.0, strength: float = 1.0):
    world = bpy.context.scene.world
    if world is None:
        world = bpy.data.worlds.new("World")
        bpy.context.scene.world = world

    world.use_nodes = True
    tree = world.node_tree
    tree.nodes.clear()

    out = tree.nodes.new('ShaderNodeOutputWorld')
    bg = tree.nodes.new('ShaderNodeBackground')
    bg.inputs['Strength'].default_value = strength
    env = tree.nodes.new('ShaderNodeTexEnvironment')
    env.image = bpy.data.images.load(hdri_path)
    mapping = tree.nodes.new('ShaderNodeMapping')
    mapping.inputs['Rotation'].default_value = (0, 0, rotation_z)
    coord = tree.nodes.new('ShaderNodeTexCoord')

    tree.links.new(coord.outputs['Generated'], mapping.inputs['Vector'])
    tree.links.new(mapping.outputs['Vector'], env.inputs['Vector'])
    tree.links.new(env.outputs['Color'], bg.inputs['Color'])
    tree.links.new(bg.outputs['Background'], out.inputs['Surface'])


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
    cx = (max(xs)+min(xs)) / 2
    cy = (max(ys)+min(ys)) / 2
    cz = (max(zs)+min(zs)) / 2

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


def get_drone_root(drone_objects):
    for obj in drone_objects:
        if obj.name == "DroneRoot":
            return obj
    return None


# ──────────────────────────────────────────────
# Camera (persistent — create once, update each frame)
# ──────────────────────────────────────────────

def create_camera(fov_deg: float = 35.0):
    cam_data = bpy.data.cameras.new("RTCamera")
    cam_data.lens_unit = 'FOV'
    cam_data.angle = math.radians(fov_deg)
    cam_obj = bpy.data.objects.new("RTCamera", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    bpy.context.scene.camera = cam_obj
    return cam_obj


def update_camera(cam_obj, location, look_at, fov_deg=None):
    cam_obj.location = mathutils.Vector(location)
    direction = mathutils.Vector(look_at) - cam_obj.location
    rot_quat = direction.to_track_quat('-Z', 'Y')
    cam_obj.rotation_euler = rot_quat.to_euler()
    if fov_deg is not None:
        cam_obj.data.angle = math.radians(fov_deg)


# ──────────────────────────────────────────────
# Interception trajectory generator
# ──────────────────────────────────────────────

class InterceptionTrajectory:
    """Simulates a tail-chase approach from the camera's perspective.

    The target drone is at origin; the camera starts far behind and
    closes in, simulating an airborne tracker's onboard camera.
    """

    def __init__(self, duration: float = 15.0, seed: int = 42):
        self.duration = duration
        self.rng = __import__('random').Random(seed)

        self.initial_distance = 400.0
        self.final_distance = 15.0
        self.closing_speed = (self.initial_distance - self.final_distance) / duration

        self.initial_fov = 45.0
        self.final_fov = 25.0

        self.target_roll_amp = math.radians(5)
        self.target_pitch_base = math.radians(-2)
        self.target_pitch_amp = math.radians(3)

        self.lateral_drift_amp = 8.0
        self.vertical_drift_amp = 5.0
        self.drift_freq = 0.3

        self.roll_freq = self.rng.uniform(0.15, 0.35)
        self.pitch_freq = self.rng.uniform(0.1, 0.25)
        self.yaw_rate = math.radians(self.rng.uniform(-5, 5))
        self.yaw_base = self.rng.uniform(0, 2 * math.pi)
        self.lateral_phase = self.rng.uniform(0, 2 * math.pi)
        self.vertical_phase = self.rng.uniform(0, 2 * math.pi)

    def get_state(self, t: float):
        """Returns (cam_pos, look_at, fov_deg, drone_euler) for time t."""
        progress = min(t / self.duration, 1.0)

        distance = self.initial_distance - self.closing_speed * t
        distance = max(distance, self.final_distance)

        lateral = self.lateral_drift_amp * math.sin(
            2 * math.pi * self.drift_freq * t + self.lateral_phase
        ) * (1.0 - 0.6 * progress)
        vertical = self.vertical_drift_amp * math.sin(
            2 * math.pi * self.drift_freq * 0.7 * t + self.vertical_phase
        ) * (1.0 - 0.5 * progress)

        yaw = self.yaw_base + self.yaw_rate * t
        cam_x = distance * math.sin(yaw) + lateral * math.cos(yaw)
        cam_y = distance * math.cos(yaw) - lateral * math.sin(yaw)
        cam_z = vertical + 2.0

        fov = self.initial_fov + (self.final_fov - self.initial_fov) * progress

        look_offset_x = self.rng.gauss(0, 0.3) * (1.0 - progress)
        look_offset_z = self.rng.gauss(0, 0.2) * (1.0 - progress)

        drone_roll = self.target_roll_amp * math.sin(
            2 * math.pi * self.roll_freq * t)
        drone_pitch = self.target_pitch_base + self.target_pitch_amp * math.sin(
            2 * math.pi * self.pitch_freq * t)
        drone_yaw = yaw + math.pi

        return {
            "cam_pos": (cam_x, cam_y, cam_z),
            "look_at": (look_offset_x, 0, look_offset_z),
            "fov_deg": fov,
            "drone_euler": (drone_roll, drone_pitch, drone_yaw),
            "distance": distance,
        }


# ──────────────────────────────────────────────
# Frame rendering
# ──────────────────────────────────────────────

def render_to_pixels(img_w: int, img_h: int, tmp_path: str):
    """Render current scene and return raw RGB numpy array."""
    scene = bpy.context.scene
    scene.render.resolution_x = img_w
    scene.render.resolution_y = img_h
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'PNG'
    scene.render.image_settings.color_mode = 'RGB'
    scene.render.image_settings.compression = 0
    scene.render.filepath = tmp_path
    bpy.ops.render.render(write_still=True)

    img = bpy.data.images.load(tmp_path + ".png")
    w, h = img.size
    pixels = list(img.pixels)
    bpy.data.images.remove(img)

    import array
    n = w * h
    rgb = bytearray(n * 3)
    for i in range(n):
        r_row = (h - 1) - (i // w)
        src = (r_row * w + (i % w)) * 4
        dst = i * 3
        rgb[dst] = max(0, min(255, int(pixels[src] * 255)))
        rgb[dst+1] = max(0, min(255, int(pixels[src+1] * 255)))
        rgb[dst+2] = max(0, min(255, int(pixels[src+2] * 255)))

    return bytes(rgb), w, h


def render_to_file(img_w: int, img_h: int, output_path: str):
    """Render and save as JPEG (fast path)."""
    scene = bpy.context.scene
    scene.render.resolution_x = img_w
    scene.render.resolution_y = img_h
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = 'JPEG'
    scene.render.image_settings.quality = 90
    scene.render.filepath = output_path
    bpy.ops.render.render(write_still=True)


# ──────────────────────────────────────────────
# ZMQ publisher
# ──────────────────────────────────────────────

class FramePublisher:
    """Publishes rendered frames over ZMQ for downstream consumers."""

    def __init__(self, port: int = 5555):
        self.socket = None
        self.port = port
        try:
            import zmq
            self.ctx = zmq.Context()
            self.socket = self.ctx.socket(zmq.PUB)
            self.socket.bind(f"tcp://0.0.0.0:{port}")
            self.socket.setsockopt(zmq.SNDHWM, 2)
            print(f"  ZMQ PUB on tcp://0.0.0.0:{port}")
        except ImportError:
            print("  ZMQ not available — frame publishing disabled")
            print("  Install with: pip install pyzmq")

    def publish(self, rgb_bytes: bytes, w: int, h: int, metadata: dict):
        if self.socket is None:
            return
        header = {**metadata, "w": w, "h": h, "channels": 3, "dtype": "uint8"}
        self.socket.send_json(header, flags=__import__('zmq').SNDMORE)
        self.socket.send(rgb_bytes, copy=False)

    def close(self):
        if self.socket:
            self.socket.close()
            self.ctx.term()


# ──────────────────────────────────────────────
# Main real-time loop
# ──────────────────────────────────────────────

def run_demo(args):
    model_path = os.path.abspath(args.model)
    hdri_dir = os.path.abspath(args.hdri_dir)

    # Pick HDRI
    if args.hdri:
        hdri_path = os.path.abspath(args.hdri)
    else:
        hdri_4k = sorted(Path(hdri_dir).glob("*_4k.hdr"))
        hdri_all = sorted(Path(hdri_dir).glob("*.hdr"))
        candidates = hdri_4k if hdri_4k else hdri_all
        if not candidates:
            raise FileNotFoundError(f"No .hdr files in {hdri_dir}")
        import random
        hdri_path = str(random.choice(candidates))

    print(f"\n{'='*60}")
    print("EEVEE Real-time Renderer — Drone Tracking Simulator")
    print(f"{'='*60}")
    print(f"  Model:    {model_path}")
    print(f"  HDRI:     {hdri_path}")
    print(f"  Output:   {args.width}x{args.height}")
    print(f"  Duration: {args.duration}s")
    print(f"  Mode:     {args.mode}")

    # Setup renderer — try EEVEE, fallback as needed
    print("\nSetting up render engine...")
    engine = None
    if args.fallback == "eevee":
        try:
            engine = setup_eevee(samples=args.eevee_samples)
        except Exception as e:
            print(f"  EEVEE failed: {e}")
            print("  Falling back to Workbench...")
            engine = setup_workbench()
    elif args.fallback == "workbench":
        engine = setup_workbench()
    elif args.fallback == "cycles-low":
        engine = setup_cycles_low(samples=4)

    # Import model (once)
    print(f"\nImporting model...")
    clear_all()
    drone_objects = import_model(model_path, target_size=args.target_size)
    root = get_drone_root(drone_objects)

    # Setup HDRI
    print("Loading HDRI...")
    setup_hdri(hdri_path, rotation_z=0.0, strength=1.0)

    # Create camera (persistent)
    cam_obj = create_camera(fov_deg=35.0)

    # Configure resolution
    scene = bpy.context.scene
    scene.render.resolution_x = args.width
    scene.render.resolution_y = args.height
    scene.render.resolution_percentage = 100

    # Setup output
    save_dir = None
    if args.save_frames:
        save_dir = os.path.abspath(args.save_frames)
        os.makedirs(save_dir, exist_ok=True)

    # Setup ZMQ
    publisher = FramePublisher(port=args.zmq_pub_port)

    # Trajectory
    traj = InterceptionTrajectory(duration=args.duration, seed=42)

    # Tmp file for pixel readback
    tmp_dir = "/tmp/blender_rt"
    os.makedirs(tmp_dir, exist_ok=True)
    tmp_path = os.path.join(tmp_dir, "frame")

    # ── Real-time loop ──
    print(f"\n{'─'*60}")
    print("Starting real-time rendering loop...")
    print(f"{'─'*60}\n")

    frame_idx = 0
    fps_window = []
    total_start = time.time()
    sim_time = 0.0
    dt_target = 1.0 / args.fps_target

    while sim_time <= args.duration:
        t_frame_start = time.time()

        # Get trajectory state
        state = traj.get_state(sim_time)

        # Update drone pose
        if root:
            root.rotation_euler = mathutils.Euler(state["drone_euler"], 'XYZ')

        # Update camera
        update_camera(cam_obj, state["cam_pos"], state["look_at"], state["fov_deg"])
        bpy.context.view_layer.update()

        # Render
        if save_dir or publisher.socket:
            if save_dir:
                out_path = os.path.join(save_dir, f"{frame_idx:06d}")
                render_to_file(args.width, args.height, out_path)
            if publisher.socket:
                rgb, w, h = render_to_pixels(args.width, args.height, tmp_path)
                publisher.publish(rgb, w, h, {
                    "frame": frame_idx,
                    "sim_time": round(sim_time, 4),
                    "distance_m": round(state["distance"], 1),
                    "fov_deg": round(state["fov_deg"], 1),
                })
            if save_dir and not publisher.socket:
                pass
        else:
            render_to_file(args.width, args.height,
                           os.path.join(tmp_dir, f"frame_{frame_idx:06d}"))

        t_frame_end = time.time()
        frame_time = t_frame_end - t_frame_start
        fps = 1.0 / frame_time if frame_time > 0 else 0
        fps_window.append(fps)
        if len(fps_window) > 30:
            fps_window.pop(0)

        avg_fps = sum(fps_window) / len(fps_window)

        if frame_idx % 5 == 0:
            print(f"  Frame {frame_idx:4d} | t={sim_time:6.2f}s | "
                  f"dist={state['distance']:6.1f}m | "
                  f"fov={state['fov_deg']:4.1f}° | "
                  f"render={frame_time*1000:6.1f}ms | "
                  f"fps={fps:5.1f} (avg {avg_fps:.1f})")

        frame_idx += 1
        sim_time += dt_target

    total_elapsed = time.time() - total_start
    actual_fps = frame_idx / total_elapsed if total_elapsed > 0 else 0

    print(f"\n{'='*60}")
    print("Rendering complete")
    print(f"{'='*60}")
    print(f"  Total frames: {frame_idx}")
    print(f"  Sim duration: {args.duration:.1f}s")
    print(f"  Wall time:    {total_elapsed:.1f}s")
    print(f"  Avg FPS:      {actual_fps:.2f}")
    print(f"  Realtime ratio: {args.duration / total_elapsed:.2f}x "
          f"({'✓ real-time' if actual_fps >= args.fps_target * 0.9 else '✗ below target'})")
    print(f"  Engine:       {engine}")
    if save_dir:
        n_saved = len(list(Path(save_dir).glob("*.jpg")))
        print(f"  Saved frames: {n_saved} → {save_dir}")
    print(f"{'='*60}")

    publisher.close()

    # Cleanup tmp
    for f in Path(tmp_dir).glob("frame*"):
        f.unlink()


def run_server(args):
    """Receive poses via ZMQ and render in real-time."""
    print("\n[server mode] Not yet implemented — use demo mode for testing.")
    print("  To implement: subscribe to ZMQ pose messages from Gazebo/PX4")
    print("  and feed them into the render loop instead of the trajectory generator.")


if __name__ == "__main__":
    args = parse_args()
    if args.mode == "demo":
        run_demo(args)
    elif args.mode == "server":
        run_server(args)
