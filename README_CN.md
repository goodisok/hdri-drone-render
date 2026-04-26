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

## 交战构型说明

数据生成器内置了 5 种空中交战观测构型（Engagement Profiles），通过加权采样模拟真实拦截场景中的典型视角：

| 构型 | 权重 | 方位角范围 | 俯仰角范围 | 距离范围(m) | FOV范围(°) | 场景说明 |
|------|------|-----------|-----------|------------|-----------|---------|
| **tail_chase** | 35% | ±30° | -9°~14° | 30–200 | 25–50 | 从后方追击，最常见的拦截场景 |
| **side_approach** | 25% | 57°~123° | -6°~17° | 40–300 | 25–50 | 侧方接近，横向交叉 |
| **head_on** | 15% | 160°~200° | -6°~9° | 50–400 | 20–45 | 迎头对飞，相对速度大 |
| **above_rear** | 15% | ±23° | 17°~40° | 20–150 | 25–55 | 从上方后侧观察 |
| **below_close** | 10% | ±34° | -23°~-6° | 20–80 | 30–55 | 近距下方仰视 |

无人机姿态在每帧中也会随机化：滚转角服从高斯分布 N(0, 3°)，俯仰角 N(-2°, 2°)，偏航角均匀随机，均限制在真实飞行包线范围内。

## 调参指南

### 不同用途的推荐配置

**快速原型验证**（~5 分钟）：
```bash
$BLENDER --background --python render_cycles.py -- \
    --model models/dji_mavic_3.glb --hdri-dir hdri \
    --output output/quick_test --num 50 --samples 16 --width 640 --height 480
```

**正式训练集**（~50 分钟 CPU / ~4 分钟 GPU）：
```bash
$BLENDER --background --python render_cycles.py -- \
    --model models/dji_mavic_3.glb --hdri-dir hdri \
    --output output/drone_dataset --num 1500 --samples 32 --width 1920 --height 1080
```

**高质量论文插图**（~30 分钟/100张）：
```bash
$BLENDER --background --python render_cycles.py -- \
    --model models/dji_mavic_3.glb --hdri-dir hdri \
    --output output/paper_figures --num 100 --samples 256 --width 1920 --height 1080
```

### 关键参数影响

| 参数 | 增大效果 | 减小效果 | 推荐值 |
|------|---------|---------|--------|
| `--samples` | 噪点更少，渲染更慢 | 噪点更多，渲染更快 | 32（有 OIDN 降噪时已足够） |
| `--target-size` | 无人机在场景中更大 | 无人机更小 | 3.5（对应约 0.35m 翼展归一化到场景） |
| `--min-pixels` | 过滤更多过小目标 | 保留更多远距目标 | 100（训练用）/ 50（含困难样本） |
| `--width/height` | 更高分辨率 | 更快渲染 | 1920×1080（匹配部署分辨率） |

## 技术原理

### 为什么选择 Blender Cycles + HDRI？

在探索了多种渲染方案后（包括 Gazebo OGRE2、3D Gaussian Splatting + HDRI 合成、Blender EEVEE 等），Cycles + HDRI 被验证为**Sim-to-Real 视觉域差距最小的方案**：

| 方案 | 光照物理性 | 渲染速度 | Sim-to-Real 差距 |
|------|-----------|---------|-----------------|
| Gazebo OGRE2 | 无 IBL，光照粗糙 | 实时 | 大 |
| 3DGS + HDRI 合成 | 无重光照，颜色固定 | 实时 (~50 FPS) | 中-大 |
| Blender EEVEE | 近似 IBL，有反射 | 近实时 | 中 |
| **Blender Cycles + HDRI** | **路径追踪 IBL，物理精确** | **离线 (~2s/帧)** | **小** |

Cycles 路径追踪的核心优势：
1. **光线正确交互** — HDRI 光源发出的光线在无人机表面正确反射、折射、散射
2. **自然阴影** — 自阴影和环境遮蔽自动计算，无需额外设置
3. **PBR 材质** — 金属质感、粗糙度、法线贴图完整保留，不同光照下外观自然变化
4. **统一环境** — 同一张 HDRI 同时提供背景和光源，确保色温、亮度、方向性完美一致

### 渲染流水线

```
                    ┌─────────────┐
                    │  HDRI 天空图 │ (Polyhaven 4K .hdr)
                    └──────┬──────┘
                           │ IBL (Image-Based Lighting)
                           ▼
┌──────────┐      ┌────────────────┐      ┌──────────────┐
│ GLB 模型 │ ──→  │ Blender Cycles │ ──→  │  JPEG 图像   │
│ (PBR材质)│      │  路径追踪渲染  │      │ + YOLO 标注  │
└──────────┘      └────────┬───────┘      └──────────────┘
                           │
              域随机化：HDRI旋转、光照强度、
              相机距离/角度/FOV、无人机姿态
```

### 标注生成原理

YOLO 标注通过 3D→2D 投影计算，而非像素级分割：

1. 获取无人机所有 Mesh 的 `bound_box`（8 个角点）
2. 通过 `bpy_extras.object_utils.world_to_camera_view()` 投影到图像坐标
3. 计算投影后的最小外接矩形作为 bounding box
4. 转换为 YOLO 归一化格式 `(class, cx, cy, w, h)`

该方法**100% 精确**，且不需要额外的渲染通道（如分割 mask），比手动标注快几个数量级。

## WSL2 使用注意事项

本项目已在 WSL2 (Ubuntu) 环境下验证可用。以下是一些注意事项：

1. **Blender 需要 Xvfb**：WSL2 无显示器，需用虚拟帧缓冲运行：
   ```bash
   sudo apt install xvfb
   xvfb-run -a $BLENDER --background --python render_cycles.py -- ...
   ```

2. **GPU 渲染**：WSL2 支持 CUDA，但需确保已安装 NVIDIA 驱动和 CUDA toolkit。如果 GPU 不可用，渲染器会自动回退到 CPU。

3. **EEVEE 限制**：WSL2 的 OpenGL 支持有限，EEVEE（实时渲染器）可能无法正常工作。`render_eevee_realtime.py` 提供了 `--fallback cycles-low` 选项作为替代。

4. **磁盘 I/O**：建议将项目放在 Linux 文件系统（`/home/`）而非 Windows 挂载路径（`/mnt/c/`）以获得更好的 I/O 性能。

## 与 YOLOv8 训练的完整工作流

```bash
# 1. 下载资源
bash download_assets.sh

# 2. 生成训练数据（~50 分钟 CPU）
export BLENDER=~/blender-4.2.0-linux-x64/blender
xvfb-run -a $BLENDER --background --python render_cycles.py -- \
    --model models/dji_mavic_3.glb \
    --hdri-dir hdri \
    --output output/drone_dataset \
    --num 1500 --samples 32

# 3. 验证标注（可选）
python3 -c "
import json, os
ann = json.load(open('output/drone_dataset/annotations.json'))
print(f'Images: {len(ann)}')
profiles = {}
for a in ann:
    p = a['profile']
    profiles[p] = profiles.get(p, 0) + 1
for k, v in sorted(profiles.items(), key=lambda x: -x[1]):
    print(f'  {k}: {v} ({v/len(ann)*100:.0f}%)')
"

# 4. 训练 YOLOv8
pip install ultralytics
yolo detect train \
    data=output/drone_dataset/dataset.yaml \
    model=yolov8n.pt \
    epochs=100 \
    imgsz=1080 \
    batch=16

# 5. 评估
yolo detect val \
    data=output/drone_dataset/dataset.yaml \
    model=runs/detect/train/weights/best.pt
```

## 环境要求

- Blender 4.0+（已测试 4.2.0）
- Python 3.10+（Blender 自带）
- 可选：`xvfb`（WSL2/无头环境）
- 可选：`pyzmq` 用于实时帧发布
- 可选：`ultralytics` 用于 YOLOv8 训练

## 开源协议

MIT License。详见 [LICENSE](LICENSE)。

HDRI 素材来自 [Polyhaven](https://polyhaven.com)，采用 [CC0](https://creativecommons.org/publicdomain/zero/1.0/) 协议（公共领域）。
