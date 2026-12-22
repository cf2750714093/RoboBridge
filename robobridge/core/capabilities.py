"""Core capability abstractions for heterogeneous robots (quadrupeds, humanoids, arms, mobile manipulators)."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

import numpy as np


class Capability(str, Enum):
    PERCEPTION = "perception"          # Camera / depth / LiDAR
    LOCOMOTION = "locomotion"          # Mobile base (quadruped, wheeled, humanoid walk)
    MANIPULATION = "manipulation"      # Robotic arm + gripper / dexterous hand
    GESTURES = "gestures"              # Named posture / expressive actions


class RobotCategory(str, Enum):
    QUADRUPED = "quadruped"            # e.g. Unitree Go2, B2
    HUMANOID = "humanoid"              # e.g. Unitree G1, H1
    ARM = "arm"                        # e.g. UR, Piper, RealMan, xArm, MoveIt2
    MOBILE_MANIPULATOR = "mobile_manipulator"
    WHEELED = "wheeled"
    CUSTOM = "custom"


@dataclass
class DeviceProfile:
    id: str
    name: str
    driver: str
    category: str = RobotCategory.QUADRUPED.value
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""
    custom: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "driver": self.driver,
            "category": self.category,
            "params": self.params,
            "description": self.description,
            "custom": self.custom,
        }


class RobotDriver(ABC):
    """Unified driver interface. Any robot or arm implements only the capabilities it supports."""

    driver_name: str = "base"
    category: RobotCategory = RobotCategory.CUSTOM
    capabilities: set[Capability] = set()
    supported_actions: list[str] = []

    def __init__(self, profile: DeviceProfile) -> None:
        self.profile = profile
        self.pose: tuple[float, float, float] | None = None          # (x, y, yaw_rad)
        self.body_height: float | None = None
        self.points: np.ndarray | None = None                        # (N, 3) odom-frame obstacle points
        self.arm_joints: list[float] | None = None                   # radians
        self.arm_ee_pose: dict[str, float] | None = None             # {x, y, z, roll, pitch, yaw}
        self.gripper_open_ratio: float | None = None                 # 0.0 (closed) .. 1.0 (open)
        self.latest_frame: np.ndarray | None = None                  # BGR uint8
        self.latest_frame_time: float = 0.0
        self.frame_count: int = 0
        self.last_error: str | None = None

    @property
    @abstractmethod
    def is_connected(self) -> bool:
        ...

    @abstractmethod
    async def connect(self) -> None:
        ...

    @abstractmethod
    async def disconnect(self) -> None:
        ...

    @abstractmethod
    async def stop(self) -> dict[str, Any]:
        """Emergency stop — must be implemented by every driver."""

    # --- Locomotion primitives (quadruped / wheeled / humanoid) ---
    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        raise NotImplementedError(f"驱动 {self.driver_name} 不支持底盘转向 (turn)")

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        raise NotImplementedError(f"驱动 {self.driver_name} 不支持底盘导航 (goto)")

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        raise NotImplementedError(f"驱动 {self.driver_name} 不支持速度微移 (nudge)")

    # --- Manipulation primitives (arm / gripper / humanoid upper body) ---
    async def arm_move_pose(
        self,
        x: float,
        y: float,
        z: float,
        roll: float = 0.0,
        pitch: float = 0.0,
        yaw: float = 0.0,
        speed: float = 0.3,
    ) -> dict[str, Any]:
        raise NotImplementedError(f"驱动 {self.driver_name} 不支持机械臂末端位姿控制 (arm_move_pose)")

    async def arm_move_joints(self, joints: list[float], speed: float = 0.3) -> dict[str, Any]:
        raise NotImplementedError(f"驱动 {self.driver_name} 不支持机械臂关节控制 (arm_move_joints)")

    async def gripper(self, open_ratio: float, force: float = 0.5) -> dict[str, Any]:
        raise NotImplementedError(f"驱动 {self.driver_name} 不支持夹爪/灵巧手控制 (gripper)")

    async def arm_home(self) -> dict[str, Any]:
        raise NotImplementedError(f"驱动 {self.driver_name} 不支持机械臂归零 (arm_home)")

    # --- Expressive gestures / named actions ---
    async def action(self, name: str) -> dict[str, Any]:
        raise NotImplementedError(f"驱动 {self.driver_name} 不支持命名动作 ({name})")
