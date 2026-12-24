# RoboBridge

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Protocol](https://img.shields.io/badge/Protocol-MCP%20%7C%20OpenAPI%20%7C%20WebSocket-1a73e8)](#核心特性)
[![Robotics](https://img.shields.io/badge/Robotics-Unitree%20%7C%20ROS%202%20%7C%20MuJoCo%20%7C%20Isaac%20Sim-0f172a)](#按机器人大类选配环境看表就行)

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

### 1. 克隆项目

```bash
git clone https://github.com/cf2750714093/RoboBridge.git
cd RoboBridge
```

### 2. 一键启动（首次自动创建 `.venv` 并安装核心依赖）

- **Windows**：直接双击 `start_windows.bat`
- **Linux / Ubuntu**（自动加载已安装的 ROS 2 环境）：

```bash
bash start_linux.sh              # 启动原生轻量桌面客户端
bash start_linux.sh --headless   # 纯后台服务模式
```

*(也可手动 `pip install -e .` 后直接运行 `robobridge` 命令启动。)*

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

### 4. 连接 Isaac Sim 仿真机器人（通用范式，可选）

Isaac Sim 原生内置 **ROS 2 Bridge**，无需额外桥接脚本即可直接对接 RoboBridge：

```bash
# 1. 启动 Isaac Sim 并启用内置 ROS 2 Bridge（确保与本机 ROS_DOMAIN_ID 一致）
export ROS_DOMAIN_ID=0
<你的IsaacSim目录>/isaac-sim.sh --enable isaacsim.ros2.bridge
# （Isaac Sim 4.x 旧版本扩展名为 omni.isaac.ros2_bridge，也可在界面 Window → Extensions 手动勾选）
```

2. 在 Isaac Sim 场景中点击 **Play**，确保机器人通过 Action Graph 发布标准 ROS 2 话题（如 `/cmd_vel`、`/odom`、`/camera/image_raw`、`/scan`、`/joint_states`）。
3. 启动 RoboBridge 后点击左侧 **「自动扫描设备」**，会自动发现 **`活跃 ROS 2 机器人`**，单击即可连接并用 AI 智能体控制。

### 5. 连接 MuJoCo 仿真机器人（通用范式，可选）

`bridges/mujoco_bridge.py` 是**通用桥接脚本**，支持任意标准 MuJoCo MJCF（`.xml`）模型（人形、四足、机械臂、灵巧手均可）：

```bash
# 带 3D 窗口启动（启动后 RoboBridge 自动扫描发现）
python bridges/mujoco_bridge.py \
  --mjcf <你的模型场景路径.xml> \
  --name "<自定义显示名称>"

# 无头离屏模式（可选：--camera overview 第三人称视角，--record 录制 MP4）
MUJOCO_GL=egl python bridges/mujoco_bridge.py \
  --mjcf <你的模型场景路径.xml> \
  --camera overview \
  --headless \
  --record demo.mp4
```

---

## 按机器人大类选配环境（看表就行）

> **原则**：RoboBridge 本体仅依赖基础 Python 环境，**下载即可直接启动**。连接真机或仿真器时，按你的机器人所属大类补装对应驱动即可；如果本机已有装好驱动的 Python 环境，直接用 `ROBOBRIDGE_PYTHON=<你的python路径> bash start_linux.sh` 复用，无需重装。

| 机器人大类 | 典型代表 | 需要额外装什么？ | 关键提示 |
|---|---|---|---|
| **零硬件 / 通用 HTTP 系** | 内置模拟设备、任意自定义 HTTP/REST 机器人 | **无需额外安装** | 直接启动即可体验 |
| **ROS 2 生态全系** | 各类 ROS 2 移动底盘、机械臂（Nav2 / MoveIt2）、Isaac Sim、Gazebo | 系统已装 **ROS 2**（Humble / Jazzy） | `start_linux.sh` 自动加载 ROS 2 并扫描话题 |
| **宇树系（有线 SDK2）** | Unitree Go2 / G1 / H1 / B2 等网线直连 | 官方 `unitree_sdk2_python`（依赖 `cyclonedds`） | 网口设 `192.168.123.x`，客户端弹窗点「扫描网卡」 |
| **宇树系（无线 WebRTC）** | Unitree Go2 等 Wi-Fi / 热点无线直连 | `.venv/bin/pip install unitree-webrtc-connect` | Ubuntu 需先 `sudo apt install portaudio19-dev`；先关手机 App |
| **MuJoCo 仿真系** | 任意 MJCF 仿真模型（人形 / 四足 / 机械臂） | `.venv/bin/pip install mujoco` | 用 `bridges/mujoco_bridge.py` 加载模型即可自动发现 |
| **Isaac Sim 仿真系** | NVIDIA Isaac Sim 各类仿真机器人（四足 / 人形 / 机械臂） | Isaac Sim 启用内置 `ROS 2 Bridge` + 本机 **ROS 2** | 发布标准 ROS 2 话题并保持 `ROS_DOMAIN_ID` 一致，点自动扫描即连 |
| **串口 / 工业机械臂系** | 开源桌面臂、串口底盘、UR / 协作臂 | HTTP 桥接免装；串口补 `pip install pyserial` | 在客户端「+ 添加自定义设备」中接入 |

**常见 3 个新手小坑**：
1. **Ubuntu 首次启动缺窗口/虚拟环境库**：`sudo apt install -y python3-venv python3-tk`
2. **端口 `18765 / 18766` 被占用**：执行 `pkill -f 'python -m robobridge'` 清理旧进程后重启
3. **跨设备 / 虚拟机连不上 MCP**：在客户端「对外 IP」里选带 **`(默认局域网 · 推荐)`** 的地址即可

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
