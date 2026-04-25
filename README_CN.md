# 无人机检测合成数据集生成器

[English](README.md)

基于 **Blender Cycles** 路径追踪渲染和 **HDRI** 基于图像的光照（IBL），生成用于训练无人机检测模型（YOLOv8 等）的逼真合成数据集。

核心思想：HDRI 全景天空图提供物理准确的光照信息，同时作为背景和光源使用，确保 3D 无人机模型的着色、阴影和反射与环境自然一致——无需手动打灯。

## 特性

- **逼真渲染** — Blender Cycles 路径追踪 + OIDN 降噪
- **自动 YOLO 标注** — 通过 3D→2D 投影计算 bounding box，100% 精确
- **域随机化** — 天空背景、太阳方向、光照强度、观测角度、距离、FOV、飞行姿态全部随机化
- **物理约束姿态** — 无人机滚转/俯仰遵循高斯分布，限制在飞行包线范围内
- **多种观测构型** — 尾追、侧方接近、迎头、上方、下方 5 种构型加权采样
- **数据集划分** — 自动 train/val/test 划分，输出 YOLOv8 可直接使用的 `dataset.yaml`
- **实时模式** — EEVEE/Cycles-low 渲染器 + ZMQ 帧发布，用于硬件在环仿真
- **CPU 可用** — 无 GPU 也能运行（速度慢但画质不变），适合 CI/CD 流水线

## 快速开始

### 1. 安装 Blender（便携版，无需 sudo）

```bash
cd ~
wget https://mirror.clarkson.edu/blender/release/Blender4.2/blender-4.2.0-linux-x64.tar.xz
tar xf blender-4.2.0-linux-x64.tar.xz
export BLENDER=~/blender-4.2.0-linux-x64/blender
```

### 2. 下载资源

```bash
# 下载 HDRI 天空全景图和示例无人机模型
bash download_assets.sh
```

也可以手动下载：
- **HDRI 天空**：从 [Polyhaven Skies](https://polyhaven.com/hdris/skies) 下载 4K `.hdr` 文件到 `hdri/` 目录
- **3D 无人机模型**：从 [Sketchfab](https://sketchfab.com) 下载 `.glb` 模型到 `models/` 目录

### 3. 生成数据集

```bash
$BLENDER --background --python render_cycles.py -- \
    --model models/dji_mavic_3.glb \
    --hdri-dir hdri \
    --output output/drone_dataset \
    --num 1500 \
    --width 1920 --height 1080 \
    --samples 32
```

### 4. 训练 YOLOv8

```bash
pip install ultralytics
yolo detect train data=output/drone_dataset/dataset.yaml model=yolov8n.pt epochs=100 imgsz=1080
```

## 输出目录结构

```
output/drone_dataset/
├── images/             # 所有渲染图像
├── labels/             # YOLO 格式标注文件
├── train/
│   ├── images/         # 80% 训练集
│   └── labels/
├── val/
│   ├── images/         # 15% 验证集
│   └── labels/
├── test/
│   ├── images/         # 5% 测试集
│   └── labels/
├── annotations.json    # 完整元数据（距离、FOV、姿态、构型等）
└── dataset.yaml        # YOLOv8 配置文件
```

## 实时渲染

用于仿真回路测试，使用实时渲染器：

```bash
$BLENDER --background --python render_eevee_realtime.py -- \
    --model models/dji_mavic_3.glb \
    --hdri-dir hdri \
    --mode demo \
    --duration 15 \
    --save-frames output/realtime_demo \
    --fallback cycles-low
```

渲染帧通过 ZMQ PUB socket 发布（默认端口 5555）。在另一个进程中接收：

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

## 命令行参数

### render_cycles.py（离线数据集生成）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--model` | （必填） | 无人机模型路径（.glb/.obj/.fbx） |
| `--hdri-dir` | `hdri` | HDRI 文件目录（.hdr/.exr） |
| `--output` | `output/dataset` | 输出目录 |
| `--num` | 300 | 生成图像数量 |
| `--width` | 1920 | 图像宽度 |
| `--height` | 1080 | 图像高度 |
| `--samples` | 32 | Cycles 每像素采样数 |
| `--min-pixels` | 100 | 保留目标的最小像素面积 |
| `--train-ratio` | 0.8 | 训练集比例 |
| `--val-ratio` | 0.15 | 验证集比例 |
| `--class-name` | `drone` | 标注中的类别名 |
| `--target-size` | 3.5 | 模型归一化尺寸（米） |
| `--seed` | 42 | 随机种子（可复现） |

### render_eevee_realtime.py（实时仿真渲染）

| 参数 | 默认值 | 说明 |
|------|--------|------|
| `--model` | （必填） | 无人机模型路径（.glb） |
| `--hdri-dir` | `hdri` | HDRI 文件目录 |
| `--hdri` | （自动选择） | 指定使用的 HDRI 文件 |
| `--mode` | `demo` | `demo`（演示）或 `server`（服务器） |
| `--duration` | 15.0 | 演示轨迹时长（秒） |
| `--fps-target` | 30.0 | 目标帧率 |
| `--fallback` | `eevee` | 渲染引擎：`eevee`、`workbench` 或 `cycles-low` |
| `--save-frames` | （不保存） | 保存渲染帧的目录 |
| `--zmq-pub-port` | 5555 | ZMQ 帧发布端口 |

## 性能参考

| 配置 | 单帧耗时 | 1500 张总耗时 |
|------|---------|--------------|
| RTX 4090（原生 Linux） | ~0.15s | ~4 分钟 |
| i7-12700 CPU | ~2.0s | ~50 分钟 |
| i7-12700 CPU (WSL2) | ~2.5s | ~63 分钟 |

## 工作原理

1. **HDRI 统一环境** — 一张 HDR 全景图通过 Blender IBL（基于图像的光照）同时提供背景、照明和反射
2. **域随机化** — 每帧随机化：HDRI 选择、天空旋转、光照强度、相机-目标几何关系（5 种加权构型）、无人机姿态（物理约束）、FOV
3. **3D 包围盒投影** — 使用 `obj.bound_box` 的 8 个角点通过 `world_to_camera_view()` 投影，得到像素级精确的 YOLO 标注，无需渲染分割 mask
4. **质量过滤** — 目标太小（< min_pixels）或超出画面的图像自动丢弃

## 环境要求

- Blender 4.0+（已测试 4.2.0）
- Python 3.10+（Blender 自带）
- 可选：`pyzmq` 用于实时帧发布
- 可选：`ultralytics` 用于 YOLOv8 训练

## 开源协议

MIT License。详见 [LICENSE](LICENSE)。

HDRI 素材来自 [Polyhaven](https://polyhaven.com)，采用 [CC0](https://creativecommons.org/publicdomain/zero/1.0/) 协议（公共领域）。
