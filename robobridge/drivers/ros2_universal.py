"""Universal ROS 2 driver: supports mobile bases (/cmd_vel, /odom), arms (/joint_states, /arm/joint_cmd),
cameras (/camera/image_raw), LiDAR (/scan), Isaac Sim, Gazebo, and MoveIt2."""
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


class ROS2UniversalDriver(RobotDriver):
    driver_name = "ros2_universal"
    category = RobotCategory.MOBILE_MANIPULATOR
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.MANIPULATION, Capability.GESTURES}
    supported_actions = ["Home", "OpenGripper", "CloseGripper", "StopMove"]

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        p = profile.params
        self.cmd_vel_topic = str(p.get("cmd_vel_topic") or "/cmd_vel")
        self.odom_topic = str(p.get("odom_topic") or "/odom")
        self.image_topic = str(p.get("image_topic") or "/camera/image_raw")
        self.scan_topic = str(p.get("scan_topic") or "/scan")
        self.joint_states_topic = str(p.get("joint_states_topic") or "/joint_states")
        self.joint_cmd_topic = str(p.get("joint_cmd_topic") or "/arm/joint_cmd")
        self.gripper_topic = str(p.get("gripper_topic") or "/gripper/cmd")

        self._rclpy = None
        self._node = None
        self._Twist = None
        self._Float64MultiArray = None
        self._Float64 = None
        self._pub_cmd = None
        self._pub_joints = None
        self._pub_gripper = None
        self._running = False

    @property
    def is_connected(self) -> bool:
        return self._running and self._rclpy is not None and self._rclpy.ok()

    async def connect(self) -> None:
        try:
            import rclpy
            from geometry_msgs.msg import Twist
            from nav_msgs.msg import Odometry
            from sensor_msgs.msg import Image as RosImage
            from sensor_msgs.msg import JointState, LaserScan
            from std_msgs.msg import Float64, Float64MultiArray
        except ImportError as exc:
            raise RuntimeError("当前环境未检测到 ROS 2 (rclpy)；请在已 source ROS 2 的 Linux 环境下使用此驱动") from exc

        self._rclpy = rclpy
        self._Twist = Twist
        self._Float64MultiArray = Float64MultiArray
        self._Float64 = Float64

        if not rclpy.ok():
            try:
                from rclpy.signals import SignalHandlerOptions
                rclpy.init(signal_handler_options=SignalHandlerOptions.NO)
            except Exception:
                rclpy.init()

        self._node = rclpy.create_node("robobridge_ros2_driver")
        self._pub_cmd = self._node.create_publisher(Twist, self.cmd_vel_topic, 10)
        self._pub_joints = self._node.create_publisher(Float64MultiArray, self.joint_cmd_topic, 10)
        self._pub_gripper = self._node.create_publisher(Float64, self.gripper_topic, 10)

        self._node.create_subscription(Odometry, self.odom_topic, self._on_odom, 10)
        self._node.create_subscription(RosImage, self.image_topic, self._on_image, 5)
        self._node.create_subscription(LaserScan, self.scan_topic, self._on_scan, 5)
        self._node.create_subscription(JointState, self.joint_states_topic, self._on_joints, 10)

        self._running = True
        self._spin_thread = threading.Thread(target=self._spin, daemon=True)
        self._spin_thread.start()
        await asyncio.sleep(0.3)

    def _spin(self) -> None:
        while self._running and self._rclpy.ok():
            self._rclpy.spin_once(self._node, timeout_sec=0.05)

    def _on_odom(self, msg) -> None:
        p, q = msg.pose.pose.position, msg.pose.pose.orientation
        yaw = math.atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z))
        self.pose = (float(p.x), float(p.y), float(yaw))

    def _on_joints(self, msg) -> None:
        if msg.position:
            self.arm_joints = [float(v) for v in msg.position]

    def _on_image(self, msg) -> None:
        h, w = int(msg.height), int(msg.width)
        if h <= 0 or w <= 0:
            return
        buf = np.frombuffer(msg.data, dtype=np.uint8)
        enc = str(msg.encoding).lower()
        if enc in ("bgr8", "rgb8") and len(buf) >= h * w * 3:
            img = buf[: h * w * 3].reshape((h, w, 3)).copy()
            if enc == "rgb8" and cv2 is not None:
                img = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
            self.latest_frame = img
            self.latest_frame_time = time.monotonic()
            self.frame_count += 1

    def _on_scan(self, msg) -> None:
        x0, y0, yaw0 = self.pose or (0.0, 0.0, 0.0)
        ranges = np.asarray(msg.ranges, dtype=np.float32)
        angles = msg.angle_min + np.arange(len(ranges), dtype=np.float32) * msg.angle_increment
        valid = np.isfinite(ranges) & (ranges > 0.08) & (ranges < 10.0)
        if valid.any():
            r, a = ranges[valid], angles[valid] + yaw0
            self.points = np.stack([x0 + r * np.cos(a), y0 + r * np.sin(a), np.full_like(r, 0.3)], axis=1)

    async def disconnect(self) -> None:
        self._running = False
        await self.stop()
        if getattr(self, "_spin_thread", None) is not None:
            self._spin_thread.join(timeout=0.5)
        if self._node is not None:
            try:
                self._node.destroy_node()
            except Exception:
                pass
            self._node = None

    def _pub_twist(self, vx: float, vy: float, wz: float) -> None:
        if self._pub_cmd is None:
            return
        msg = self._Twist()
        msg.linear.x, msg.linear.y, msg.angular.z = float(vx), float(vy), float(wz)
        self._pub_cmd.publish(msg)

    async def stop(self) -> dict[str, Any]:
        self._pub_twist(0.0, 0.0, 0.0)
        return {"stopped": True}

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        end = time.monotonic() + max(0.15, min(2.0, duration))
        while time.monotonic() < end:
            self._pub_twist(vx, vy, wz)
            await asyncio.sleep(0.05)
        self._pub_twist(0.0, 0.0, 0.0)
        return {"status": "completed"}

    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        w = 0.6 if deg >= 0 else -0.6
        return await self.nudge(0.0, 0.0, w, min(6.0, abs(math.radians(deg)) / 0.6))

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        spd = max(0.15, min(0.6, float(speed or 0.25)))
        dist = math.hypot(forward, left)
        if dist < 0.05:
            return {"status": "arrived"}
        return await self.nudge(spd * forward / dist, spd * left / dist, 0.0, min(15.0, dist / spd))

    async def arm_move_joints(self, joints: list[float], speed: float = 0.3) -> dict[str, Any]:
        msg = self._Float64MultiArray()
        msg.data = [float(j) for j in joints]
        self._pub_joints.publish(msg)
        return {"status": "published", "topic": self.joint_cmd_topic, "joints": msg.data}

    async def gripper(self, open_ratio: float, force: float = 0.5) -> dict[str, Any]:
        self.gripper_open_ratio = max(0.0, min(1.0, float(open_ratio)))
        msg = self._Float64()
        msg.data = self.gripper_open_ratio
        self._pub_gripper.publish(msg)
        return {"status": "published", "gripper_open_ratio": self.gripper_open_ratio}

    async def arm_home(self) -> dict[str, Any]:
        n = len(self.arm_joints) if self.arm_joints else 6
        return await self.arm_move_joints([0.0] * n)

    async def action(self, name: str) -> dict[str, Any]:
        if name == "Home":
            return await self.arm_home()
        if name == "OpenGripper":
            return await self.gripper(1.0)
        if name == "CloseGripper":
            return await self.gripper(0.0)
        if name == "StopMove":
            return await self.stop()
        raise ValueError(f"ROS2 通用驱动暂未映射动作: {name}")
