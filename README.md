# HDRI Drone Render Platform

## 无人机检测合成数据集可视化生成平台

基于 Blender Cycles + HDRI 路径追踪的无人机检测数据集生成工具，提供可视化操作界面。

### 特性

- **可视化操作** — 浏览器界面，无需命令行
- **自动 YOLO 标注** — 3D→2D 投影，100% 精确
- **域随机化** — 天空背景、光照、角度、姿态全部随机化
- **5 种交战构型** — 尾追、侧方、迎头、上方、下方加权采样
- **实时进度** — SSE 推送渲染进度和日志
- **资产管理** — 浏览本地模型/HDRI，在线搜索 Polyhaven
- **结果预览** — 完成后自动展示渲染结果

### 环境要求

- **操作系统**: Windows 10/11（推荐原生运行）
- **Python**: 3.10+
- **Blender**: 4.0+（推荐 4.2.0）
- **NVIDIA GPU**: 可选，推荐 RTX 30/40 系列

### 快速开始

#### 1. 安装依赖

```bash
cd backend
pip install -r ../requirements.txt
```

#### 2. 启动平台

**Windows 上双击** `run_windows.bat` 或运行：

```bash
cd backend
python main.py
```

#### 3. 打开浏览器

访问 http://localhost:8000

#### 4. 下载资产

在「资产管理」页面：
- **HDRI**: 点击「浏览 Polyhaven」下载天空贴图
- **模型**: 上传 .glb 格式的无人机 3D 模型

或者直接将文件放到 `assets/hdri/` 和 `assets/models/` 目录。

#### 5. 创建任务

在「新建任务」页面：
1. 选择 3D 模型
2. 选择 HDRI 天空（或留空自动随机）
3. 配置渲染参数（数量、分辨率等）
4. 点击「开始生成」

### 目录结构

```
hdri-drone-platform/
├── backend/
│   ├── main.py              # FastAPI 应用入口
│   ├── models.py            # SQLite 数据库模型
│   ├── renderer.py          # Blender 渲染引擎封装
│   ├── task_manager.py      # 任务队列管理器
│   ├── asset_manager.py     # 资产 API (Polyhaven/Sketchfab)
│   └── config.py            # 配置
├── frontend/
│   ├── index.html           # 主页面 (Bootstrap 5)
│   ├── css/style.css        # 样式
│   └── js/app.js            # 前端逻辑
├── assets/
│   ├── hdri/                # HDRI 天空贴图
│   └── models/              # 3D 无人机模型
├── outputs/                 # 生成结果
├── requirements.txt
├── run_windows.bat          # Windows 启动脚本
└── README.md
```

### API 文档

启动后访问 http://localhost:8000/docs 查看自动生成的 Swagger 文档。

### 性能参考

| 配置 | 生成 500 张 | GPU |
|------|------------|-----|
| RTX 4090, 32 samples | ~1.5 分钟 | OptiX/CUDA |
| CPU i9-13900KF, 32 samples | ~20 分钟 | - |
| RTX 4090, 256 samples | ~10 分钟 | OptiX/CUDA |

### 技术栈

| 层面 | 技术 |
|------|------|
| 渲染引擎 | Blender Cycles (OptiX/CUDA) |
| 后端框架 | FastAPI + Uvicorn |
| 前端 | Bootstrap 5 + Vanilla JS |
| 实时通信 | Server-Sent Events |
| 存储 | SQLite + 文件系统 |
| 资产源 | Polyhaven API / Sketchfab API |

### 开源协议

MIT License
