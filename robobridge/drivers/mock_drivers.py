"""Offline mock drivers for quadruped (Go2), 6-DOF arm + gripper, and humanoid (Unitree G1)."""
from __future__ import annotations

import math
import time
from typing import Any

import numpy as np

from robobridge.core.capabilities import Capability, DeviceProfile, RobotCategory, RobotDriver

try:
    import cv2
except ImportError:
    cv2 = None  # type: ignore


def _make_mock_canvas(title: str, lines: list[str], accent=(100, 235, 255)) -> np.ndarray:
    img = np.zeros((540, 960, 3), dtype=np.uint8)
    img[:] = (26, 30, 38)
    if cv2 is not None:
        cv2.rectangle(img, (0, 0), (960, 56), (16, 18, 24), -1)
        cv2.putText(img, title, (20, 36), cv2.FONT_HERSHEY_SIMPLEX, 0.85, accent, 2, cv2.LINE_AA)
        for i, line in enumerate(lines):
            cv2.putText(img, line, (28, 110 + i * 42), cv2.FONT_HERSHEY_SIMPLEX, 0.68, (230, 235, 240), 1, cv2.LINE_AA)
        # Subtle angle guide lines
        for frac, lbl in ((0.2, "L+30d"), (0.5, "CTR 0d"), (0.8, "R-30d")):
            x = int(960 * frac)
            color = (0, 255, 255) if frac == 0.5 else (80, 95, 110)
            cv2.line(img, (x, 56), (x, 500), color, 1)
            cv2.putText(img, lbl, (x - 28, 526), cv2.FONT_HERSHEY_SIMPLEX, 0.52, color, 1, cv2.LINE_AA)
    return img


class MockQuadrupedDriver(RobotDriver):
    driver_name = "mock_quadruped"
    category = RobotCategory.QUADRUPED
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.GESTURES}
    supported_actions = ["StandUp", "StandDown", "BalanceStand", "Sit", "Hello", "FingerHeart", "Stretch", "Dance1", "StopMove"]

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _refresh_frame(self, note: str = "Ready") -> None:
        x, y, yaw = self.pose or (0.0, 0.0, 0.0)
        self.latest_frame = _make_mock_canvas(
            f"MOCK QUADRUPED ({self.profile.name})",
            [
                f"Pose: x={x:+.2f}m  y={y:+.2f}m  yaw={math.degrees(yaw):+.1f} deg",
                f"Body Height: {self.body_height or 0.32:.2f} m | LiDAR Points: {len(self.points) if self.points is not None else 0}",
                f"Status: {note}",
            ],
            accent=(90, 255, 150),
        )
        self.latest_frame_time = time.monotonic()
        self.frame_count += 1

    async def connect(self) -> None:
        self.pose = (0.0, 0.0, 0.0)
        self.body_height = 0.32
        ys = np.linspace(-2.0, 2.0, 80, dtype=np.float32)
        self.points = np.stack([np.full_like(ys, 2.4), ys, np.full_like(ys, 0.35)], axis=1)
        self._connected = True
        self._refresh_frame("Connected (Mock Go2)")

    async def disconnect(self) -> None:
        self._connected = False

    async def stop(self) -> dict[str, Any]:
        self._refresh_frame("E-STOPPED")
        return {"stopped": True}

    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        x, y, yaw = self.pose or (0.0, 0.0, 0.0)
        nyaw = (yaw + math.radians(deg) + math.pi) % (2 * math.pi) - math.pi
        self.pose = (x, y, nyaw)
        self._refresh_frame(f"Turned {deg:+.1f} deg")
        return {"status": "completed", "requested_deg": deg, "actual_turned_deg": deg}

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        x, y, yaw = self.pose or (0.0, 0.0, 0.0)
        nx = x + forward * math.cos(yaw) - left * math.sin(yaw)
        ny = y + forward * math.sin(yaw) + left * math.cos(yaw)
        self.pose = (nx, ny, yaw)
        self._refresh_frame(f"Navigated forward={forward:+.2f}m left={left:+.2f}m")
        return {"status": "arrived", "moved_m": round(math.hypot(forward, left), 3)}

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        return await self.goto(vx * duration, vy * duration)

    async def action(self, name: str) -> dict[str, Any]:
        if name not in self.supported_actions:
            raise ValueError(f"动作 {name} 不在支持列表: {self.supported_actions}")
        self._refresh_frame(f"Performed gesture: {name}")
        return {"action": name, "code": 0}


class MockArmDriver(RobotDriver):
    driver_name = "mock_arm"
    category = RobotCategory.ARM
    capabilities = {Capability.PERCEPTION, Capability.MANIPULATION, Capability.GESTURES}
    supported_actions = ["Home", "Ready", "OpenGripper", "CloseGripper", "StopMove"]

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _refresh_frame(self, note: str = "Ready") -> None:
        ee = self.arm_ee_pose or {"x": 0.35, "y": 0.0, "z": 0.30, "roll": 0.0, "pitch": 1.57, "yaw": 0.0}
        j_str = ", ".join(f"{v:+.2f}" for v in (self.arm_joints or [0.0] * 6))
        self.latest_frame = _make_mock_canvas(
            f"MOCK 6-DOF ARM ({self.profile.name})",
            [
                f"EE Pose: x={ee['x']:+.3f} y={ee['y']:+.3f} z={ee['z']:+.3f} (r={ee['roll']:+.2f} p={ee['pitch']:+.2f} y={ee['yaw']:+.2f})",
                f"Joints (rad): [{j_str}]",
                f"Gripper Open: {int((self.gripper_open_ratio or 0.0) * 100)}% | Status: {note}",
            ],
            accent=(255, 195, 80),
        )
        self.latest_frame_time = time.monotonic()
        self.frame_count += 1

    async def connect(self) -> None:
        self.arm_joints = [0.0, -0.45, 0.90, 0.0, 0.60, 0.0]
        self.arm_ee_pose = {"x": 0.35, "y": 0.0, "z": 0.30, "roll": 0.0, "pitch": 1.57, "yaw": 0.0}
        self.gripper_open_ratio = 1.0
        self._connected = True
        self._refresh_frame("Connected (Mock 6-DOF Arm)")

    async def disconnect(self) -> None:
        self._connected = False

    async def stop(self) -> dict[str, Any]:
        self._refresh_frame("ARM E-STOPPED")
        return {"stopped": True}

    async def arm_move_pose(self, x: float, y: float, z: float, roll: float = 0.0, pitch: float = 1.57, yaw: float = 0.0, speed: float = 0.3) -> dict[str, Any]:
        self.arm_ee_pose = {"x": round(x, 4), "y": round(y, 4), "z": round(z, 4), "roll": round(roll, 3), "pitch": round(pitch, 3), "yaw": round(yaw, 3)}
        self._refresh_frame(f"Moved EE -> ({x:+.3f}, {y:+.3f}, {z:+.3f})")
        return {"status": "arrived", "ee_pose": self.arm_ee_pose}

    async def arm_move_joints(self, joints: list[float], speed: float = 0.3) -> dict[str, Any]:
        self.arm_joints = [round(float(j), 4) for j in joints]
        self._refresh_frame(f"Moved {len(self.arm_joints)} joints")
        return {"status": "arrived", "joints": self.arm_joints}

    async def gripper(self, open_ratio: float, force: float = 0.5) -> dict[str, Any]:
        self.gripper_open_ratio = max(0.0, min(1.0, float(open_ratio)))
        self._refresh_frame(f"Gripper -> {int(self.gripper_open_ratio * 100)}%")
        return {"status": "completed", "gripper_open_ratio": self.gripper_open_ratio}

    async def arm_home(self) -> dict[str, Any]:
        self.arm_joints = [0.0, -0.45, 0.90, 0.0, 0.60, 0.0]
        self.arm_ee_pose = {"x": 0.35, "y": 0.0, "z": 0.30, "roll": 0.0, "pitch": 1.57, "yaw": 0.0}
        self._refresh_frame("Returned to Home")
        return {"status": "homed", "ee_pose": self.arm_ee_pose}

    async def action(self, name: str) -> dict[str, Any]:
        if name == "Home":
            return await self.arm_home()
        if name == "OpenGripper":
            return await self.gripper(1.0)
        if name == "CloseGripper":
            return await self.gripper(0.0)
        self._refresh_frame(f"Action: {name}")
        return {"action": name, "code": 0}


class MockHumanoidDriver(MockQuadrupedDriver):
    driver_name = "mock_humanoid"
    category = RobotCategory.HUMANOID
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.MANIPULATION, Capability.GESTURES}
    supported_actions = ["StandUp", "Sit", "WaveHand", "ShakeHand", "HighFive", "Clap", "Heart", "Bow", "StopMove"]

    async def connect(self) -> None:
        self.pose = (0.0, 0.0, 0.0)
        self.body_height = 1.27
        self.arm_joints = [0.0, 0.2, 0.0, 0.5, 0.0, 0.0, 0.0]
        self.arm_ee_pose = {"x": 0.32, "y": -0.18, "z": 0.85, "roll": 0.0, "pitch": 0.0, "yaw": 0.0}
        self.gripper_open_ratio = 1.0
        ys = np.linspace(-2.5, 2.5, 80, dtype=np.float32)
        self.points = np.stack([np.full_like(ys, 2.8), ys, np.full_like(ys, 1.0)], axis=1)
        self._connected = True
        self._refresh_frame("Connected (Mock Unitree G1 Humanoid)")

    def _refresh_frame(self, note: str = "Ready") -> None:
        x, y, yaw = self.pose or (0.0, 0.0, 0.0)
        self.latest_frame = _make_mock_canvas(
            f"MOCK HUMANOID G1 ({self.profile.name})",
            [
                f"Base Pose: x={x:+.2f}m  y={y:+.2f}m  yaw={math.degrees(yaw):+.1f} deg | H={self.body_height:.2f}m",
                f"Right Hand EE: {self.arm_ee_pose} | Hand Open: {int((self.gripper_open_ratio or 1.0)*100)}%",
                f"Status: {note}",
            ],
            accent=(160, 180, 255),
        )
        self.latest_frame_time = time.monotonic()
        self.frame_count += 1

    async def arm_move_pose(self, x: float, y: float, z: float, roll: float = 0.0, pitch: float = 0.0, yaw: float = 0.0, speed: float = 0.3) -> dict[str, Any]:
        self.arm_ee_pose = {"x": round(x, 4), "y": round(y, 4), "z": round(z, 4), "roll": round(roll, 3), "pitch": round(pitch, 3), "yaw": round(yaw, 3)}
        self._refresh_frame(f"G1 Hand -> ({x:+.3f}, {y:+.3f}, {z:+.3f})")
        return {"status": "arrived", "ee_pose": self.arm_ee_pose}

    async def arm_move_joints(self, joints: list[float], speed: float = 0.3) -> dict[str, Any]:
        self.arm_joints = [round(float(j), 4) for j in joints]
        self._refresh_frame(f"G1 Arm Joints updated")
        return {"status": "arrived", "joints": self.arm_joints}

    async def gripper(self, open_ratio: float, force: float = 0.5) -> dict[str, Any]:
        self.gripper_open_ratio = max(0.0, min(1.0, float(open_ratio)))
        self._refresh_frame(f"G1 Hand -> {int(self.gripper_open_ratio * 100)}%")
        return {"status": "completed", "gripper_open_ratio": self.gripper_open_ratio}

    async def arm_home(self) -> dict[str, Any]:
        self.arm_joints = [0.0, 0.2, 0.0, 0.5, 0.0, 0.0, 0.0]
        self._refresh_frame("G1 Arms Homed")
        return {"status": "homed"}
