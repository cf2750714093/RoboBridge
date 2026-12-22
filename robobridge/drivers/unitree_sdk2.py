"""Unitree official unitree_sdk2py (CycloneDDS) drivers for BOTH Go2 Quadruped and G1 Humanoid."""
from __future__ import annotations

import asyncio
import math
import threading
import time
from typing import Any

import numpy as np

from robobridge.core.capabilities import Capability, DeviceProfile, RobotCategory, RobotDriver

try:
    import cv2
except ImportError:
    cv2 = None  # type: ignore


class UnitreeGo2SDK2Driver(RobotDriver):
    driver_name = "unitree_go2_sdk2"
    category = RobotCategory.QUADRUPED
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.GESTURES}
    supported_actions = ["StandUp", "StandDown", "BalanceStand", "RecoveryStand", "Sit", "Hello", "FingerHeart", "Stretch", "StopMove"]

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        self.iface = str(profile.params.get("iface") or "eth0")
        self._sport = None
        self._video = None
        self._running = False

    @property
    def is_connected(self) -> bool:
        return self._running and self._sport is not None

    async def connect(self) -> None:
        try:
            from unitree_sdk2py.core.channel import ChannelFactoryInitialize, ChannelSubscriber
            from unitree_sdk2py.go2.sport.sport_client import SportClient
            from unitree_sdk2py.go2.video.video_client import VideoClient
            from unitree_sdk2py.idl.unitree_go.msg.dds_ import SportModeState_
        except ImportError as exc:
            raise RuntimeError("未安装宇树官方 unitree_sdk2py；请先安装后再连接 Go2 SDK2") from exc

        ChannelFactoryInitialize(0, self.iface)
        self._sport = SportClient()
        self._sport.SetTimeout(3.0)
        self._sport.Init()

        self._video = VideoClient()
        self._video.SetTimeout(2.0)
        self._video.Init()

        sub = ChannelSubscriber("rt/sportmodestate", SportModeState_)
        sub.Init(self._on_state, 10)
        self._running = True
        threading.Thread(target=self._video_loop, daemon=True).start()

    def _on_state(self, msg) -> None:
        self.pose = (float(msg.position[0]), float(msg.position[1]), float(msg.imu_state.rpy[2]))
        self.body_height = float(msg.body_height)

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

    async def disconnect(self) -> None:
        self._running = False
        await self.stop()

    async def stop(self) -> dict[str, Any]:
        if self._sport is not None:
            await asyncio.to_thread(self._sport.StopMove)
        return {"stopped": True}

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        assert self._sport is not None
        await asyncio.to_thread(self._sport.Move, float(vx), float(vy), float(wz))
        await asyncio.sleep(max(0.15, min(2.0, duration)))
        await asyncio.to_thread(self._sport.StopMove)
        return {"status": "completed"}

    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        w = 0.6 if deg >= 0 else -0.6
        dur = min(6.0, abs(math.radians(deg)) / 0.6)
        return await self.nudge(0.0, 0.0, w, dur)

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        spd = max(0.2, min(0.6, float(speed or 0.3)))
        dist = math.hypot(forward, left)
        if dist < 0.05:
            return {"status": "arrived"}
        dur = min(15.0, dist / spd)
        return await self.nudge(spd * forward / dist, spd * left / dist, 0.0, dur)

    async def action(self, name: str) -> dict[str, Any]:
        assert self._sport is not None
        fn = getattr(self._sport, name, None)
        if fn is None:
            raise ValueError(f"Go2 SportClient 不支持动作: {name}")
        code = await asyncio.to_thread(fn)
        return {"action": name, "code": code}


class UnitreeG1SDK2Driver(RobotDriver):
    """宇树 G1 人形机器人官方 SDK2 驱动（LocoClient 行走 + G1ArmActionClient 上肢手势动作）。"""

    driver_name = "unitree_g1_sdk2"
    category = RobotCategory.HUMANOID
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.GESTURES}
    supported_actions = ["StandUp", "Sit", "WaveHand", "ShakeHand", "HighFive", "Clap", "Heart", "StopMove"]

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        self.iface = str(profile.params.get("iface") or "eth0")
        self._loco = None
        self._arm_action = None
        self._running = False

    @property
    def is_connected(self) -> bool:
        return self._running and self._loco is not None

    async def connect(self) -> None:
        try:
            from unitree_sdk2py.core.channel import ChannelFactoryInitialize
            from unitree_sdk2py.g1.loco.g1_loco_client import LocoClient
        except ImportError as exc:
            raise RuntimeError("未安装支持 G1 的宇树官方 unitree_sdk2py（含 g1.loco.g1_loco_client）") from exc

        ChannelFactoryInitialize(0, self.iface)
        self._loco = LocoClient()
        self._loco.SetTimeout(3.0)
        self._loco.Init()

        try:
            from unitree_sdk2py.g1.arm.g1_arm_action_client import G1ArmActionClient
            self._arm_action = G1ArmActionClient()
            self._arm_action.SetTimeout(3.0)
            self._arm_action.Init()
        except Exception:
            self._arm_action = None
        self._running = True

    async def disconnect(self) -> None:
        self._running = False
        await self.stop()

    async def stop(self) -> dict[str, Any]:
        if self._loco is not None:
            await asyncio.to_thread(self._loco.StopMove)
        return {"stopped": True}

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        assert self._loco is not None
        await asyncio.to_thread(self._loco.SetVelocity, float(vx), float(vy), float(wz), float(duration))
        await asyncio.sleep(max(0.15, min(2.0, duration)))
        await asyncio.to_thread(self._loco.StopMove)
        return {"status": "completed"}

    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        w = 0.5 if deg >= 0 else -0.5
        dur = min(6.0, abs(math.radians(deg)) / 0.5)
        return await self.nudge(0.0, 0.0, w, dur)

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        spd = max(0.15, min(0.5, float(speed or 0.25)))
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
            action_map = {"HighFive": 18, "Clap": 17, "Heart": 20}
            if name in action_map:
                return {"action": name, "code": await asyncio.to_thread(self._arm_action.ExecuteAction, action_map[name])}
        raise ValueError(f"G1 暂未映射动作: {name}")
