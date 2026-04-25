# Synthetic Drone Detection Dataset Generator

[中文文档 (Chinese)](README_CN.md)

Generate photorealistic synthetic datasets for training drone detection models (YOLOv8, etc.) using **Blender Cycles** path-tracing with **HDRI** Image-Based Lighting.

The key idea: HDRI panoramic skies provide physically accurate lighting that simultaneously serves as the background and light source, ensuring the 3D drone model's shading, shadows, and reflections are naturally consistent with the environment — no manual light setup needed.

## Features

- **Photorealistic rendering** — Blender Cycles path tracing with OIDN denoising
- **Automatic YOLO annotations** — Bounding boxes computed via 3D-to-2D projection, 100% accurate
- **Domain randomization** — Sky background, sun direction, light intensity, viewing angle, distance, FOV, and flight attitude are all randomized
- **Physically constrained poses** — Drone roll/pitch follow Gaussian distributions with flight-envelope limits
- **Multiple engagement profiles** — Weighted sampling from tail-chase, side-approach, head-on, above, and below viewpoints
- **Dataset splitting** — Automatic train/val/test split with YOLOv8-ready `dataset.yaml`
- **Real-time mode** — EEVEE/Cycles-low renderer with ZMQ frame publishing for HITL simulation
- **CPU compatible** — Works without GPU (slower but same quality), ideal for CI/CD pipelines

## Quick Start

### 1. Install Blender (portable, no sudo)

```bash
cd ~
wget https://mirror.clarkson.edu/blender/release/Blender4.2/blender-4.2.0-linux-x64.tar.xz
tar xf blender-4.2.0-linux-x64.tar.xz
export BLENDER=~/blender-4.2.0-linux-x64/blender
```

### 2. Download assets

```bash
# Download HDRI sky maps and a sample drone model
bash download_assets.sh
```

Or manually:
- **HDRI skies**: Download 4K `.hdr` files from [Polyhaven Skies](https://polyhaven.com/hdris/skies) into `hdri/`
- **3D drone model**: Download a `.glb` model from [Sketchfab](https://sketchfab.com) into `models/`

### 3. Generate dataset

```bash
$BLENDER --background --python render_cycles.py -- \
    --model models/dji_mavic_3.glb \
    --hdri-dir hdri \
    --output output/drone_dataset \
    --num 1500 \
    --width 1920 --height 1080 \
    --samples 32
```

### 4. Train YOLOv8

```bash
pip install ultralytics
yolo detect train data=output/drone_dataset/dataset.yaml model=yolov8n.pt epochs=100 imgsz=1080
```

## Output Structure

```
output/drone_dataset/
├── images/             # All rendered images
├── labels/             # YOLO format annotations
├── train/
│   ├── images/         # 80% training split
│   └── labels/
├── val/
│   ├── images/         # 15% validation split
│   └── labels/
├── test/
│   ├── images/         # 5% test split
│   └── labels/
├── annotations.json    # Full metadata (distance, FOV, attitude, profile, etc.)
└── dataset.yaml        # YOLOv8 config file
```

## Real-time Rendering

For simulation-in-the-loop testing, use the real-time renderer:

```bash
$BLENDER --background --python render_eevee_realtime.py -- \
    --model models/dji_mavic_3.glb \
    --hdri-dir hdri \
    --mode demo \
    --duration 15 \
    --save-frames output/realtime_demo \
    --fallback cycles-low
```

Frames are published via ZMQ PUB socket (default port 5555). Receive them in another process:

```python
import zmq, numpy as np, cv2

ctx = zmq.Context()
sub = ctx.socket(zmq.SUB)
sub.connect('tcp://127.0.0.1:5555')
sub.setsockopt(zmq.SUBSCRIBE, b'')

while True:
    header = sub.recv_json()
    buf = sub.recv()
    img = np.frombuffer(buf, dtype=np.uint8).reshape(header['h'], header['w'], 3)
    cv2.imshow('drone_cam', img[..., ::-1])
    cv2.waitKey(1)
```

## CLI Reference

### render_cycles.py (Offline Dataset Generation)

| Argument | Default | Description |
|----------|---------|-------------|
| `--model` | (required) | Path to .glb/.obj/.fbx drone model |
| `--hdri-dir` | `hdri` | Directory containing .hdr/.exr files |
| `--output` | `output/dataset` | Output directory |
| `--num` | 300 | Number of images to generate |
| `--width` | 1920 | Image width |
| `--height` | 1080 | Image height |
| `--samples` | 32 | Cycles samples per pixel |
| `--min-pixels` | 100 | Minimum target pixel area to keep |
| `--train-ratio` | 0.8 | Training set ratio |
| `--val-ratio` | 0.15 | Validation set ratio |
| `--class-name` | `drone` | Object class name in annotations |
| `--target-size` | 3.5 | Normalize model to this size (meters) |
| `--seed` | 42 | Random seed for reproducibility |

### render_eevee_realtime.py (Real-time Simulation)

| Argument | Default | Description |
|----------|---------|-------------|
| `--model` | (required) | Path to .glb drone model |
| `--hdri-dir` | `hdri` | Directory with .hdr files |
| `--hdri` | (auto) | Specific HDRI file to use |
| `--mode` | `demo` | `demo` or `server` |
| `--duration` | 15.0 | Demo trajectory duration (seconds) |
| `--fps-target` | 30.0 | Target frame rate |
| `--fallback` | `eevee` | Engine: `eevee`, `workbench`, or `cycles-low` |
| `--save-frames` | (none) | Directory to save rendered frames |
| `--zmq-pub-port` | 5555 | ZMQ PUB port for frame output |

## Performance

| Configuration | Per-frame | 1500 images |
|--------------|-----------|-------------|
| RTX 4090 (native Linux) | ~0.15s | ~4 min |
| i7-12700 CPU | ~2.0s | ~50 min |
| i7-12700 CPU (WSL2) | ~2.5s | ~63 min |

## How It Works

1. **HDRI as unified environment** — A single HDR panorama provides background, lighting, and reflections simultaneously via Blender's IBL (Image-Based Lighting)
2. **Domain randomization** — Each frame randomizes: HDRI selection, sky rotation, light intensity, camera-target geometry (5 weighted profiles), drone attitude (physically constrained), and FOV
3. **3D bounding box projection** — Uses `obj.bound_box` corners projected through `world_to_camera_view()` for pixel-accurate YOLO annotations without rendering a segmentation mask
4. **Quality filtering** — Images where the target is too small (`< min_pixels`) or off-screen are automatically discarded

## Requirements

- Blender 4.0+ (tested with 4.2.0)
- Python 3.10+ (bundled with Blender)
- Optional: `pyzmq` for real-time frame publishing
- Optional: `ultralytics` for YOLOv8 training

## License

MIT License. See [LICENSE](LICENSE) for details.

HDRI assets from [Polyhaven](https://polyhaven.com) are licensed under [CC0](https://creativecommons.org/publicdomain/zero/1.0/).
