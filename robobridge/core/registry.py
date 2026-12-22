"""Driver registry, hot-swap DeviceManager, and user-defined custom device persistence (devices.json)."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any, Callable

from robobridge.core.capabilities import DeviceProfile, RobotDriver

DRIVER_FACTORIES: dict[str, Callable[[DeviceProfile], RobotDriver]] = {}

DRIVER_CATALOG: list[dict[str, Any]] = [
    {
        "driver": "unitree_go2_webrtc",
        "label": "宇树 Go2 (WebRTC 无线直连)",
        "category": "quadruped",
        "fields": [
            {"key": "ip", "label": "Go2 IP 地址", "default": "172.20.10.2"},
            {"key": "aes_key", "label": "GO2_AES_KEY (留空读环境变量)", "default": ""},
        ],
    },
    {
        "driver": "unitree_go2_sdk2",
        "label": "宇树 Go2 (官方 SDK2 / CycloneDDS)",
        "category": "quadruped",
        "fields": [{"key": "iface", "label": "网卡名 (如 eth0)", "default": "eth0"}],
    },
    {
        "driver": "unitree_g1_sdk2",
        "label": "宇树 G1 人形机器人 (官方 SDK2 / DDS)",
        "category": "humanoid",
        "fields": [{"key": "iface", "label": "网卡名 (如 eth0)", "default": "eth0"}],
    },
    {
        "driver": "ros2_universal",
        "label": "通用 ROS 2 (底盘/机械臂/Isaac Sim/Gazebo/MoveIt2)",
        "category": "mobile_manipulator",
        "fields": [
            {"key": "cmd_vel_topic", "label": "底盘速度话题", "default": "/cmd_vel"},
            {"key": "odom_topic", "label": "里程计话题", "default": "/odom"},
            {"key": "image_topic", "label": "相机图像话题", "default": "/camera/image_raw"},
            {"key": "scan_topic", "label": "2D 激光话题", "default": "/scan"},
            {"key": "joint_states_topic", "label": "机械臂关节状态话题", "default": "/joint_states"},
            {"key": "joint_cmd_topic", "label": "机械臂关节指令话题", "default": "/arm/joint_cmd"},
        ],
    },
    {
        "driver": "custom_http",
        "label": "通用自定义 HTTP/REST 机器人或机械臂",
        "category": "arm",
        "fields": [
            {"key": "base_url", "label": "目标设备 HTTP 地址", "default": "http://192.168.1.100:8080"},
            {"key": "api_key", "label": "可选 API Key", "default": ""},
        ],
    },
    {
        "driver": "mock_quadruped",
        "label": "模拟四足机器狗 (Mock Go2)",
        "category": "quadruped",
        "fields": [],
    },
    {
        "driver": "mock_arm",
        "label": "模拟 6 轴机械臂 + 夹爪 (Mock Arm)",
        "category": "arm",
        "fields": [],
    },
    {
        "driver": "mock_humanoid",
        "label": "模拟宇树 G1 人形机器人 (Mock G1)",
        "category": "humanoid",
        "fields": [],
    },
]


def register_driver(name: str, factory: Callable[[DeviceProfile], RobotDriver]) -> None:
    DRIVER_FACTORIES[name] = factory


class DeviceManager:
    """Manages active robot driver with hot-swapping, safety guardrails, and custom device persistence."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = data_dir or (Path.home() / ".robobridge")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.devices_file = self.data_dir / "devices.json"

        self.active_driver: RobotDriver | None = None
        self.switch_lock = asyncio.Lock()
        self.motion_lock = asyncio.Lock()
        self.max_speed: float = float(os.environ.get("ROBOBRIDGE_MAX_SPEED", "0.60"))
        self.max_dist: float = float(os.environ.get("ROBOBRIDGE_MAX_DIST", "5.0"))
        self.api_token: str = os.environ.get("ROBOBRIDGE_API_TOKEN", "").strip()
        self.started_at = time.monotonic()

        # L2 Async Task Management (for non-blocking visual servoing & dynamic replanning)
        self._tasks: dict[str, dict[str, Any]] = {}
        self._active_bg_task: asyncio.Task | None = None
        self._active_task_id: str | None = None
        self._event_listeners: list[Callable[[str], None]] = []

        self.custom_devices: list[DeviceProfile] = self._load_custom_devices()

    def add_event_listener(self, fn: Callable[[str], None]) -> None:
        self._event_listeners.append(fn)

    def emit_event(self, message: str) -> None:
        for fn in list(self._event_listeners):
            try:
                fn(message)
            except Exception:
                pass

    def _load_custom_devices(self) -> list[DeviceProfile]:
        if not self.devices_file.exists():
            return []
        try:
            raw = json.loads(self.devices_file.read_text(encoding="utf-8"))
            return [DeviceProfile(**item) for item in raw if isinstance(item, dict)]
        except Exception:
            return []

    def _save_custom_devices(self) -> None:
        self.devices_file.write_text(
            json.dumps([d.to_dict() for d in self.custom_devices], ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def add_custom_device(self, profile: DeviceProfile) -> DeviceProfile:
        profile.custom = True
        self.custom_devices = [d for d in self.custom_devices if d.id != profile.id]
        self.custom_devices.append(profile)
        self._save_custom_devices()
        return profile

    def remove_custom_device(self, device_id: str) -> bool:
        before = len(self.custom_devices)
        self.custom_devices = [d for d in self.custom_devices if d.id != device_id]
        if len(self.custom_devices) != before:
            self._save_custom_devices()
            return True
        return False

    async def switch_device(self, profile: DeviceProfile) -> dict[str, Any]:
        if profile.driver not in DRIVER_FACTORIES:
            raise ValueError(f"未注册的驱动类型: {profile.driver}（可用: {sorted(DRIVER_FACTORIES.keys())}）")

        async with self.switch_lock:
            await self.cancel_active_task()
            if self.active_driver is not None:
                try:
                    await self.active_driver.stop()
                    await self.active_driver.disconnect()
                except Exception:
                    pass
                self.active_driver = None

            driver = DRIVER_FACTORIES[profile.driver](profile)
            await driver.connect()
            self.active_driver = driver
            self.emit_event(f"驱动已切换 → {profile.name} ({profile.driver})")
            return self.status_summary()

    def require_driver(self) -> RobotDriver:
        if self.active_driver is None:
            raise RuntimeError("当前尚未连接任何设备，请先在客户端选择或切换一个设备驱动")
        return self.active_driver

    # --- L2 Async Preemptible Task Runner ---
    async def cancel_active_task(self) -> bool:
        cancelled = False
        if self._active_bg_task is not None and not self._active_bg_task.done():
            self._active_bg_task.cancel()
            try:
                await self._active_bg_task
            except (asyncio.CancelledError, Exception):
                pass
            if self._active_task_id and self._active_task_id in self._tasks:
                self._tasks[self._active_task_id]["status"] = "cancelled"
                self._tasks[self._active_task_id]["finished_at"] = round(time.time(), 3)
            cancelled = True
        self._active_bg_task = None
        self._active_task_id = None
        if self.active_driver is not None:
            try:
                await self.active_driver.stop()
            except Exception:
                pass
        return cancelled

    async def start_async_task(self, op_name: str, coro_factory: Callable[[], Any], preempt: bool = True) -> dict[str, Any]:
        if preempt and self._active_bg_task is not None and not self._active_bg_task.done():
            await self.cancel_active_task()

        tid = f"task_{int(time.time() * 1000)}"
        record: dict[str, Any] = {
            "task_id": tid,
            "op": op_name,
            "status": "running",
            "started_at": round(time.time(), 3),
            "finished_at": None,
            "result": None,
            "error": None,
        }
        self._tasks[tid] = record
        # Keep only last 30 task records
        if len(self._tasks) > 30:
            oldest = list(self._tasks.keys())[:-30]
            for k in oldest:
                self._tasks.pop(k, None)

        async def _runner():
            try:
                async with self.motion_lock:
                    res = await coro_factory()
                record["status"] = "completed"
                record["result"] = res
            except asyncio.CancelledError:
                record["status"] = "cancelled"
                raise
            except Exception as exc:
                record["status"] = "failed"
                record["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                record["finished_at"] = round(time.time(), 3)

        self._active_task_id = tid
        self._active_bg_task = asyncio.create_task(_runner())
        return dict(record)

    def get_task(self, task_id: str | None = None) -> dict[str, Any]:
        if task_id:
            rec = self._tasks.get(task_id)
            if rec is None:
                return {"ok": False, "error": f"未找到任务 {task_id}"}
            return {"ok": True, "task": rec}
        return {
            "ok": True,
            "active_task_id": self._active_task_id,
            "tasks": list(self._tasks.values())[-10:],
        }

    def status_summary(self) -> dict[str, Any]:
        drv = self.active_driver
        if drv is None:
            return {
                "ok": True,
                "connected": False,
                "active_device": None,
                "capabilities": [],
                "supported_actions": [],
                "safety": {"max_speed": self.max_speed, "max_dist": self.max_dist},
            }
        pose_dict = None
        if drv.pose is not None:
            import math
            pose_dict = {
                "x": round(drv.pose[0], 3),
                "y": round(drv.pose[1], 3),
                "yaw_rad": round(drv.pose[2], 4),
                "yaw_deg": round(math.degrees(drv.pose[2]), 1),
            }
        return {
            "ok": True,
            "connected": drv.is_connected,
            "active_device": drv.profile.to_dict(),
            "driver": drv.driver_name,
            "category": drv.category.value,
            "capabilities": sorted(c.value for c in drv.capabilities),
            "supported_actions": drv.supported_actions,
            "pose": pose_dict,
            "body_height_m": round(drv.body_height, 3) if drv.body_height is not None else None,
            "arm_joints_rad": [round(j, 3) for j in drv.arm_joints] if drv.arm_joints is not None else None,
            "arm_ee_pose": drv.arm_ee_pose,
            "gripper_open_ratio": round(drv.gripper_open_ratio, 2) if drv.gripper_open_ratio is not None else None,
            "point_count": int(len(drv.points)) if drv.points is not None else 0,
            "frame_count": drv.frame_count,
            "frame_age_s": round(time.monotonic() - drv.latest_frame_time, 3) if drv.latest_frame is not None else None,
            "safety": {"max_speed": self.max_speed, "max_dist": self.max_dist},
            "last_error": drv.last_error,
        }
