"""Unitree official unitree_sdk2py (CycloneDDS) drivers for BOTH Go2 Quadruped and G1 Humanoid."""
from __future__ import annotations

import asyncio
import math
import threading
import time
from typing import Any

import numpy as np

from robobridge.core.capabilities import Capability, DeviceProfile, RobotCategory, RobotDriver
from robobridge.core.scanner import get_default_unitree_iface

try:
    import cv2
except ImportError:
    cv2 = None  # type: ignore

# CycloneDDS ChannelFactoryInitialize must only be invoked once per process
_DDS_INIT_LOCK = threading.Lock()
_DDS_INITIALIZED_IFACE: str | None = None


def _ensure_dds_init(iface: str) -> None:
    global _DDS_INITIALIZED_IFACE
    from unitree_sdk2py.core.channel import ChannelFactoryInitialize

    with _DDS_INIT_LOCK:
        if _DDS_INITIALIZED_IFACE is None:
            ChannelFactoryInitialize(0, iface)
            _DDS_INITIALIZED_IFACE = iface


def _wrap_angle(rad: float) -> float:
    return (rad + math.pi) % (2.0 * math.pi) - math.pi


class UnitreeGo2SDK2Driver(RobotDriver):
    driver_name = "unitree_go2_sdk2"
    category = RobotCategory.QUADRUPED
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.GESTURES}
    supported_actions = [
        "StandUp", "StandDown", "BalanceStand", "RecoveryStand",
        "Sit", "RiseSit", "Hello", "FingerHeart", "Heart", "Stretch",
        "Scrape", "WiggleHips", "Content", "Dance1", "Dance2", "StopMove", "Damp",
    ]
    _ACTION_ALIASES = {"FingerHeart": "Heart"}
    _GESTURE_ACTIONS = {"Hello", "FingerHeart", "Heart", "Stretch", "Scrape", "WiggleHips", "Content", "Dance1", "Dance2"}

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        self.iface = str(profile.params.get("iface") or "").strip() or get_default_unitree_iface()
        self._sport = None
        self._video = None
        self._odom_sub = None
        self._running = False
        self._walk_ready = False
        self._cancel_event = asyncio.Event()
        self._last_odom_time = 0.0

    @property
    def is_connected(self) -> bool:
        return self._running and self._sport is not None

    async def connect(self) -> None:
        try:
            from unitree_sdk2py.core.channel import ChannelSubscriber
            from unitree_sdk2py.go2.sport.sport_client import SportClient
            from unitree_sdk2py.go2.video.video_client import VideoClient
            from unitree_sdk2py.idl.unitree_go.msg.dds_ import SportModeState_
        except ImportError as exc:
            raise RuntimeError("未安装宇树官方 unitree_sdk2py；请先安装后再连接 Go2 SDK2") from exc

        _ensure_dds_init(self.iface)
        self._sport = SportClient()
        self._sport.SetTimeout(10.0)
        self._sport.Init()

        self._video = VideoClient()
        self._video.SetTimeout(3.0)
        self._video.Init()

        # Keep subscriber reference on self to prevent GC
        self._odom_sub = ChannelSubscriber("rt/sportmodestate", SportModeState_)
        self._odom_sub.Init(self._on_state, 10)
        self._running = True
        self._walk_ready = False
        threading.Thread(target=self._video_loop, daemon=True).start()

    def _on_state(self, msg) -> None:
        self.pose = (float(msg.position[0]), float(msg.position[1]), float(msg.imu_state.rpy[2]))
        self.body_height = float(msg.body_height)
        self._last_odom_time = time.monotonic()

    def _video_loop(self) -> None:
        while self._running and self._video is not None and cv2 is not None:
            try:
                code, data = self._video.GetImageSample()
                if code == 0 and data:
                    img = cv2.imdecode(np.frombuffer(bytes(data), dtype=np.uint8), cv2.IMREAD_COLOR)
                    if img is not None:
                        self.latest_frame = img
                        self.latest_frame_time = time.monotonic()
                        self.frame_count += 1
            except Exception:
                pass
            time.sleep(0.08)

    async def _ensure_walk_ready(self) -> None:
        assert self._sport is not None
        if not self._walk_ready:
            try:
                await asyncio.to_thread(self._sport.BalanceStand)
                await asyncio.sleep(0.25)
                self._walk_ready = True
            except Exception:
                pass

    async def disconnect(self) -> None:
        self._running = False
        self._walk_ready = False
        self._cancel_event.set()
        await self.stop()
        if self._odom_sub is not None:
            close_fn = getattr(self._odom_sub, "Close", None)
            if callable(close_fn):
                try:
                    close_fn()
                except Exception:
                    pass
            self._odom_sub = None

    async def stop(self) -> dict[str, Any]:
        self._cancel_event.set()
        self._walk_ready = False
        if self._sport is not None:
            try:
                await asyncio.to_thread(self._sport.StopMove)
            except Exception:
                pass
        return {"stopped": True}

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        """Send periodic 10Hz Move() commands (prevents Go2 ~0.5s watchdog halt) without 2s truncation."""
        assert self._sport is not None
        self._cancel_event.clear()
        await self._ensure_walk_ready()
        dur = max(0.15, min(15.0, float(duration)))
        t_end = time.monotonic() + dur
        while time.monotonic() < t_end and not self._cancel_event.is_set():
            await asyncio.to_thread(self._sport.Move, float(vx), float(vy), float(wz))
            await asyncio.sleep(0.1)
        await asyncio.to_thread(self._sport.StopMove)
        return {"status": "cancelled" if self._cancel_event.is_set() else "completed", "duration": round(dur, 2)}

    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        """Closed-loop yaw rotation using rt/sportmodestate when available, with 10Hz open-loop fallback."""
        assert self._sport is not None
        self._cancel_event.clear()
        await self._ensure_walk_ready()

        # Use closed-loop yaw if recent odom is available
        if self.pose is not None and (time.monotonic() - self._last_odom_time) < 1.5:
            target_yaw = _wrap_angle(self.pose[2] + math.radians(deg))
            tol_rad = math.radians(max(2.0, tolerance_deg))
            deadline = time.monotonic() + min(12.0, max(2.5, abs(deg) / 25.0 + 1.5))
            while time.monotonic() < deadline and not self._cancel_event.is_set():
                err = _wrap_angle(target_yaw - self.pose[2])
                if abs(err) <= tol_rad:
                    break
                wz = float(np.clip(1.6 * err, -0.8, 0.8))
                if abs(wz) < 0.25:
                    wz = 0.25 if err >= 0 else -0.25
                await asyncio.to_thread(self._sport.Move, 0.0, 0.0, wz)
                await asyncio.sleep(0.1)
            await asyncio.to_thread(self._sport.StopMove)
            rem_deg = math.degrees(_wrap_angle(target_yaw - self.pose[2])) if self.pose else 0.0
            return {
                "status": "cancelled" if self._cancel_event.is_set() else "completed",
                "remaining_deg": round(rem_deg, 1),
            }

        w = 0.6 if deg >= 0 else -0.6
        dur = min(10.0, abs(math.radians(deg)) / 0.6)
        return await self.nudge(0.0, 0.0, w, dur)

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        """Closed-loop relative waypoint navigation using rt/sportmodestate at 10Hz (with open-loop fallback)."""
        assert self._sport is not None
        spd = max(0.18, min(0.6, float(speed if speed is not None else 0.30)))
        dist = math.hypot(forward, left)
        if dist < 0.05:
            return {"status": "arrived", "distance_m": 0.0}

        self._cancel_event.clear()
        await self._ensure_walk_ready()

        # Closed-loop control when live odometry is streaming
        if self.pose is not None and (time.monotonic() - self._last_odom_time) < 1.5:
            x0, y0, yaw0 = self.pose
            gx = x0 + forward * math.cos(yaw0) - left * math.sin(yaw0)
            gy = y0 + forward * math.sin(yaw0) + left * math.cos(yaw0)
            deadline = time.monotonic() + min(20.0, dist / max(0.15, spd) + 3.5)
            while time.monotonic() < deadline and not self._cancel_event.is_set():
                cx, cy, cyaw = self.pose
                dx, dy = gx - cx, gy - cy
                rem = math.hypot(dx, dy)
                if rem < 0.08:
                    break
                # Transform world error into robot body frame
                bx = dx * math.cos(cyaw) + dy * math.sin(cyaw)
                by = -dx * math.sin(cyaw) + dy * math.cos(cyaw)
                scale = min(spd, max(0.18, 0.9 * rem)) / max(rem, 1e-6)
                vx = float(np.clip(bx * scale, -spd, spd))
                vy = float(np.clip(by * scale, -0.35, 0.35))
                await asyncio.to_thread(self._sport.Move, vx, vy, 0.0)
                await asyncio.sleep(0.1)
            await asyncio.to_thread(self._sport.StopMove)
            rem = math.hypot(gx - self.pose[0], gy - self.pose[1]) if self.pose else 0.0
            return {
                "status": "cancelled" if self._cancel_event.is_set() else ("arrived" if rem < 0.12 else "timeout"),
                "remaining_m": round(rem, 3),
            }

        dur = min(15.0, dist / spd)
        return await self.nudge(spd * forward / dist, spd * left / dist, 0.0, dur)

    async def action(self, name: str) -> dict[str, Any]:
        assert self._sport is not None
        sdk_name = self._ACTION_ALIASES.get(name, name)
        fn = getattr(self._sport, sdk_name, None)
        if fn is None:
            raise ValueError(f"Go2 SportClient 不支持动作: {name} (SDK2: {sdk_name})")
        if name in self._GESTURE_ACTIONS:
            await self._ensure_walk_ready()
        if name in ("StandDown", "Sit", "Damp"):
            self._walk_ready = False
        code = await asyncio.to_thread(fn)
        return {"action": name, "sdk_method": sdk_name, "code": code}


class UnitreeG1SDK2Driver(RobotDriver):
    """宇树 G1 人形机器人官方 SDK2 驱动（LocoClient 行走 + G1ArmActionClient 上肢手势动作）。"""

    driver_name = "unitree_g1_sdk2"
    category = RobotCategory.HUMANOID
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.GESTURES}
    supported_actions = ["StandUp", "Sit", "WaveHand", "ShakeHand", "HighFive", "Clap", "Heart", "StopMove"]

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        self.iface = str(profile.params.get("iface") or "").strip() or get_default_unitree_iface()
        self._loco = None
        self._arm_action = None
        self._running = False
        self._cancel_event = asyncio.Event()

    @property
    def is_connected(self) -> bool:
        return self._running and self._loco is not None

    async def connect(self) -> None:
        try:
            from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient
        except ImportError as exc:
            raise RuntimeError("未安装支持 G1 的宇树官方 unitree_sdk2py（含 g1.loco.g1_loco_client）") from exc

        _ensure_dds_init(self.iface)
        self._loco = LocoClient()
        self._loco.SetTimeout(10.0)
        self._loco.Init()

        try:
            from unitree_sdk2py.g1.arm.g1_arm_action_client import G1ArmActionClient
            self._arm_action = G1ArmActionClient()
            self._arm_action.SetTimeout(10.0)
            self._arm_action.Init()
        except Exception:
            self._arm_action = None
        self._running = True

    async def disconnect(self) -> None:
        self._running = False
        self._cancel_event.set()
        await self.stop()

    async def stop(self) -> dict[str, Any]:
        self._cancel_event.set()
        if self._loco is not None:
            try:
                await asyncio.to_thread(self._loco.StopMove)
            except Exception:
                pass
        return {"stopped": True}

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        assert self._loco is not None
        self._cancel_event.clear()
        dur = max(0.15, min(12.0, float(duration)))
        t_end = time.monotonic() + dur
        while time.monotonic() < t_end and not self._cancel_event.is_set():
            step = min(0.5, max(0.1, t_end - time.monotonic()))
            await asyncio.to_thread(self._loco.SetVelocity, float(vx), float(vy), float(wz), float(step))
            await asyncio.sleep(min(0.2, step))
        await asyncio.to_thread(self._loco.StopMove)
        return {"status": "cancelled" if self._cancel_event.is_set() else "completed"}

    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        w = 0.5 if deg >= 0 else -0.5
        dur = min(10.0, abs(math.radians(deg)) / 0.5)
        return await self.nudge(0.0, 0.0, w, dur)

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        spd = max(0.15, min(0.5, float(speed if speed is not None else 0.25)))
        dist = math.hypot(forward, left)
        if dist < 0.05:
            return {"status": "arrived"}
        return await self.nudge(spd * forward / dist, spd * left / dist, 0.0, min(12.0, dist / spd))

    async def action(self, name: str) -> dict[str, Any]:
        assert self._loco is not None
        if name == "StandUp":
            return {"action": name, "code": await asyncio.to_thread(self._loco.StandUp)}
        if name == "Sit":
            return {"action": name, "code": await asyncio.to_thread(self._loco.Sit)}
        if name == "WaveHand":
            return {"action": name, "code": await asyncio.to_thread(self._loco.WaveHand)}
        if name == "ShakeHand":
            return {"action": name, "code": await asyncio.to_thread(self._loco.ShakeHand)}
        if self._arm_action is not None and hasattr(self._arm_action, "ExecuteAction"):
            action_map = {"HighFive": 18, "Clap": 17, "Heart": 20, "FingerHeart": 20}
            if name in action_map:
                return {"action": name, "code": await asyncio.to_thread(self._arm_action.ExecuteAction, action_map[name])}
        raise ValueError(f"G1 暂未映射动作: {name}")
