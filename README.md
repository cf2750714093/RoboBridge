# RoboBridge

> 通用多机器人 / 人形机器人 / 机械臂 AI 智能体统一接入客户端与 **L1 / L2 / L3 三层全栈接口网关**

RoboBridge 致力于解决具身智能接入硬件与仿真环境的「最后一公里」问题：
- **对新手**：提供跨平台（Windows / Linux）极简浅色原生桌面客户端，一键自动扫描局域网设备、串口、ROS 2 与 MuJoCo 仿真器，单击热切换驱动层，复制一行 MCP 配置即可让任意 AI 智能体通过自然语言控制机器人。
- **对算法研究者**：采用完全解耦的 **L1 / L2 / L3 三层开放协议**，不绑定任何上层 Agent 框架、不侵入中层规划/避障、不限制底层 VLA/RL 策略。

<p align="center">
  <img src="assets/client_preview.jpg" alt="RoboBridge 原生轻量桌面客户端" width="880" />
</p>

---

## 核心特性

- **极简原生桌面客户端（零浏览器依赖）**：基于原生 Tkinter 的轻量自适应浅色界面，专注于设备发现、驱动热切换、智能体连接配置与实时调用日志（所有机器人控制归 AI 智能体语义驱动）。
- **协议级自动发现**：
  - 局域网主动握手验证（抗代理/TUN 虚拟网卡误报）
  - 本机真实 USB 串口检测（过滤占位串口）
  - 活跃 ROS 2 话题扫描（兼容 Isaac Sim / Gazebo / MoveIt2）
  - 通用 MuJoCo 仿真桥接自动发现
- **可插拔多机器人驱动层**：
  - 宇树 Go2（WebRTC / SDK2）
  - 宇树 G1 人形机器人（SDK2 / MuJoCo）
  - 通用 ROS 2 机器人 / 6-7 轴机械臂
  - 自定义 HTTP 机器人（支持持久化自定义设备列表）
  - 离线模拟驱动（四足 / 机械臂 / 人形）
- **三层全开放接口**：
  - **L3 语义技能层**：MCP Streamable HTTP (`:18766/mcp`，支持多模态视觉图像返回) + OpenAPI 3.0 (`:18765/openapi.json`)，一键接入 Antigravity / Claude / Cursor / Dify / Coze。
  - **L2 异步非阻塞控制层**：运动接口支持 `async=true`，立即返回 `task_id`，支持边看边走、动态抢占与取消（`GET /api/tasks`、`POST /api/tasks/{id}/cancel`）。
  - **L1 低延迟双向 WebSocket 流式层**：`ws://<IP>:18765/ws/stream?hz=20&image=1&points=1`，支持高频状态/点云/图像推流与 `cmd_vel` / `arm_joints` / `arm_pose` / `gripper` / `stop` 直驱，适配端到端 VLA / RL 策略。

---

## 架构概览

```text
AI Agent (Antigravity / Claude / Cursor / Dify / Custom VLA & RL)
        │
        ├── L3: MCP Streamable HTTP (:18766/mcp) & OpenAPI (:18765/openapi.json)
        ├── L2: Async Preemptible Task API (/api/tasks)
        └── L1: Bi-directional WebSocket Stream (ws://:18765/ws/stream)
        │
┌───────▼───────────────────────────────────────────────────────┐
│                    RoboBridge Gateway & UI                    │
│  Auto-Scanner │ Driver Registry │ Capability Router │ Client  │
└───────┬──────────────────────────┬────────────────────────────┘
        │                          │
  Real Robots                Simulators
  (Go2 / G1 / ROS2 / HTTP)   (MuJoCo / Isaac Sim / Gazebo)
```

---

## 快速开始

### 1. 安装依赖

```bash
pip install -r requirements.txt
# 或以可编辑模式安装 CLI
pip install -e .
```

### 2. 启动客户端与网关

- **Windows**：直接双击 `start_windows.bat`
- **Linux / Ubuntu**（自动加载已安装的 ROS 2 环境）：

```bash
bash start_linux.sh              # 启动原生轻量桌面客户端
bash start_linux.sh --headless   # 纯后台服务模式
```

### 3. 接入 AI 智能体（MCP 示例）

在支持 MCP Streamable HTTP 的客户端中添加：

```json
{
  "mcpServers": {
    "robobridge": {
      "url": "http://<YOUR_HOST_IP>:18766/mcp"
    }
  }
}
```

### 4. 连接 MuJoCo 仿真机器人（可选）

```bash
# 带 3D 窗口启动（RoboBridge 自动扫描发现）
python bridges/mujoco_bridge.py \
  --mjcf /path/to/mujoco_menagerie/unitree_g1/scene_desk_cams.xml \
  --name "Unitree G1 Sim"

# 无头离屏模式 + 第三人称录制 Demo MP4
MUJOCO_GL=egl python bridges/mujoco_bridge.py \
  --mjcf /path/to/mujoco_menagerie/unitree_g1/scene_desk_cams.xml \
  --camera overview \
  --headless \
  --record g1_demo.mp4
```

---

## 真机驱动依赖与常见问题（FAQ）

RoboBridge 默认只安装轻量核心依赖（开箱即用离线模拟驱动、通用 HTTP、ROS 2 与 MuJoCo 桥接）。如需连接以下真机或仿真环境，请按需补装对应驱动依赖：

### 1. Ubuntu 桌面端基础依赖
全新 Ubuntu 系统如缺少虚拟环境或图形库，首次启动前请先执行：
```bash
sudo apt update && sudo apt install -y python3-venv python3-tk
```

### 2. 宇树 Go2 无线直连（`unitree_go2_webrtc`）
- **Linux 必须先安装 `portaudio19-dev`**（否则安装 `pyaudio` 时会报错 `fatal error: portaudio.h: No such file or directory`）：
  ```bash
  sudo apt install -y portaudio19-dev
  .venv/bin/pip install unitree-webrtc-connect
  ```
- **密钥与通道**：在客户端「+ 添加自定义设备」中填入 `GO2_AES_KEY`（或写入环境变量 `export GO2_AES_KEY=...`）；连接前请先关闭手机宇树 App，避免占用唯一的 WebRTC 通道。

### 3. 宇树 Go2 / G1 有线直连（`unitree_go2_sdk2` / `unitree_g1_sdk2`）
- 安装宇树官方 Python SDK（`unitree_sdk2_python`，含 CycloneDDS）。
- 将连接机器人的有线网卡设为静态 IP `192.168.123.x`（如 `192.168.123.99 / 255.255.255.0`），在客户端弹窗中点击 **「扫描网卡」** 即可自动识别对应网口。

### 4. MuJoCo 仿真桥接（`bridges/mujoco_bridge.py`）
```bash
.venv/bin/pip install mujoco
```

### 5. 复用已有 Python 环境 & 常见问题
- **复用已有虚拟环境**（如已有装好宇树 SDK / WebRTC 的 venv，不想重复安装）：
  ```bash
  ROBOBRIDGE_PYTHON=/path/to/your/venv/bin/python bash start_linux.sh
  ```
- **端口被占用（`18765` / `18766 address already in use`）**：说明后台有旧进程残留，执行 `pkill -f 'python -m robobridge'` 清理后重启即可。
- **跨设备 / 虚拟机连不上 MCP**：请在客户端「对外 IP」下拉框中选择带 `(默认局域网 · 推荐)` 的宿主机可达地址（不要选代理虚拟网卡或跨网段隔离 IP）。

---

## 目录结构

```text
robobridge/
├── robobridge/
│   ├── cli.py                 # CLI 入口
│   ├── desktop_client.py      # 原生轻量桌面客户端 (Tkinter)
│   ├── core/
│   │   ├── capabilities.py    # 统一能力抽象模型
│   │   ├── registry.py        # 驱动注册与热切换管理
│   │   └── scanner.py         # 局域网/串口/ROS2/仿真器自动扫描
│   ├── drivers/               # 可插拔机器人驱动层
│   │   ├── unitree_go2_webrtc.py
│   │   ├── unitree_sdk2.py
│   │   ├── ros2_universal.py
│   │   ├── custom_http.py
│   │   └── mock_drivers.py
│   └── server/
│       ├── app.py             # L1 WebSocket + L2 Async + L3 OpenAPI 网关
│       └── mcp_server.py      # L3 MCP Streamable HTTP 多模态服务
├── bridges/
│   └── mujoco_bridge.py       # 通用 MuJoCo 仿真桥接与离屏录制工具
├── assets/
│   └── client_preview.jpg     # 原生轻量桌面客户端界面预览
├── start_linux.sh
├── start_windows.bat
├── pyproject.toml
├── requirements.txt
└── LICENSE
```

---

## License

[MIT](LICENSE)
