"""Unitree Go2 WebRTC wireless driver (cross-platform, uses unitree_webrtc_connect when installed)."""
from __future__ import annotations

import asyncio
import math
import os
import time
from pathlib import Path
from typing import Any

import numpy as np

from robobridge.core.capabilities import Capability, DeviceProfile, RobotCategory, RobotDriver


def _wrap(angle: float) -> float:
    return (angle + math.pi) % (2 * math.pi) - math.pi


def _load_go2_env_fallback() -> dict[str, str]:
    env: dict[str, str] = {}
    for candidate in (Path.home() / "go2-webrtc2" / "go2.env", Path.cwd() / "go2.env"):
        if candidate.exists():
            for line in candidate.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip().strip('"').strip("'")
            break
    return env


class UnitreeGo2WebRTCDriver(RobotDriver):
    driver_name = "unitree_go2_webrtc"
    category = RobotCategory.QUADRUPED
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.GESTURES}
    supported_actions = [
        "StandUp", "StandDown", "BalanceStand", "RecoveryStand",
        "Sit", "RiseSit", "Hello", "Stretch", "Scrape",
        "FingerHeart", "WiggleHips", "Content", "Dance1", "Dance2", "StopMove", "Damp",
    ]

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        fallback = _load_go2_env_fallback()
        self.ip = str(profile.params.get("ip") or os.environ.get("GO2_IP") or fallback.get("GO2_IP") or "172.20.10.2")
        self.aes_key = str(profile.params.get("aes_key") or os.environ.get("GO2_AES_KEY") or fallback.get("GO2_AES_KEY") or "")
        self.conn = None
        self._cancel_event = asyncio.Event()
        self._walk_ready = False
        self._RTC_TOPIC = None
        self._SPORT_CMD = None
        self._OBSTACLES_AVOID_API = None

    @property
    def is_connected(self) -> bool:
        return bool(self.conn and self.conn.isConnected)

    async def connect(self) -> None:
        try:
            from unitree_webrtc_connect.constants import OBSTACLES_AVOID_API, RTC_TOPIC, SPORT_CMD, WebRTCConnectionMethod
            from unitree_webrtc_connect.webrtc_driver import UnitreeWebRTCConnection
        except ImportError as exc:
            raise RuntimeError("未安装 unitree_webrtc_connect；请在当前 Python 环境安装后再使用 Go2 WebRTC 驱动") from exc

        if not self.aes_key:
            raise RuntimeError("缺少 GO2_AES_KEY（可在设备参数中填写，或写入环境变量 / ~/go2-webrtc2/go2.env）")

        self._RTC_TOPIC = RTC_TOPIC
        self._SPORT_CMD = SPORT_CMD
        self._OBSTACLES_AVOID_API = OBSTACLES_AVOID_API

        if self.ip == "192.168.12.1":
            self.conn = UnitreeWebRTCConnection(WebRTCConnectionMethod.LocalAP, aes_128_key=self.aes_key)
        else:
            self.conn = UnitreeWebRTCConnection(WebRTCConnectionMethod.LocalSTA, ip=self.ip, aes_128_key=self.aes_key)
        await self.conn.connect()
        try:
            await self.conn.datachannel.disableTrafficSaving(True)
        except Exception:
            pass
        try:
            self.conn.datachannel.pub_sub.publish_without_callback("rt/utlidar/switch", "on")
        except Exception:
            pass
        self.conn.datachannel.pub_sub.subscribe("rt/lf/sportmodestate", self._on_sport)
        self.conn.datachannel.pub_sub.subscribe("rt/utlidar/voxel_map_compressed", self._on_lidar)
        self.conn.video.add_track_callback(self._on_video)
        self.conn.video.switchVideoChannel(True)
        await self._enable_avoid()

        for _ in range(50):
            await asyncio.sleep(0.1)
            if self.pose is not None and self.latest_frame is not None:
                break

    def _on_sport(self, message: dict) -> None:
        data = message.get("data", {})
        pos = data.get("position")
        rpy = (data.get("imu_state") or {}).get("rpy")
        if pos is not None and rpy is not None:
            self.pose = (float(pos[0]), float(pos[1]), float(rpy[2]))
        if data.get("body_height") is not None:
            self.body_height = float(data["body_height"])

    def _on_lidar(self, message: dict) -> None:
        data = message.get("data", {})
        positions = (data.get("data") or {}).get("positions")
        if positions is None:
            return
        pts = np.asarray(positions, dtype=np.float32)
        if pts.ndim == 1:
            pts = pts.reshape(-1, 3)
        origin, res = data.get("origin"), data.get("resolution")
        if origin is not None and res is not None:
            pts = pts * float(res) + np.asarray(origin, dtype=np.float32)
        self.points = pts

    async def _on_video(self, track) -> None:
        while True:
            try:
                frame = await track.recv()
            except Exception:
                break
            self.latest_frame = frame.to_ndarray(format="bgr24")
            self.latest_frame_time = time.monotonic()
            self.frame_count += 1

    async def _send_sp(self, name: str, parameter=None, timeout: float = 2.5) -> int | None:
        assert self.conn is not None
        opts: dict[str, Any] = {"api_id": self._SPORT_CMD[name]}
        if parameter is not None:
            opts["parameter"] = parameter
        resp = await self.conn.datachannel.pub_sub.publish_request_new(self._RTC_TOPIC["SPORT_MOD"], opts, timeout=timeout)
        try:
            return resp["data"]["header"]["status"]["code"]
        except Exception:
            return None

    async def _enable_avoid(self) -> None:
        try:
            await self.conn.datachannel.pub_sub.publish_request_new(
                self._RTC_TOPIC["OBSTACLES_AVOID"],
                {"api_id": self._OBSTACLES_AVOID_API["SWITCH_SET"], "parameter": {"enable": True}},
                timeout=2.0,
            )
        except Exception:
            pass

    async def disconnect(self) -> None:
        self._walk_ready = False
        if self.conn is not None:
            try:
                await self._send_sp("StopMove")
                await self.conn.disconnect()
            except Exception:
                pass

    async def stop(self) -> dict[str, Any]:
        self._cancel_event.set()
        self._walk_ready = False
        if self.conn is not None:
            for _ in range(2):
                try:
                    await self._send_sp("StopMove")
                except Exception:
                    pass
                await asyncio.sleep(0.05)
        return {"stopped": True}

    async def _ensure_walk(self) -> None:
        if self._walk_ready:
            return
        if self.body_height is not None and self.body_height < 0.18:
            await self._send_sp("StandUp")
            await asyncio.sleep(1.6)
        await self._enable_avoid()
        await self._send_sp("BalanceStand")
        await asyncio.sleep(0.2)
        self._walk_ready = True

    def _front_obstacle_dist(self) -> float | None:
        if self.points is None or self.pose is None:
            return None
        x, y, yaw = self.pose
        dx = self.points[:, 0] - x
        dy = self.points[:, 1] - y
        dist = np.hypot(dx, dy)
        ang = (np.arctan2(dy, dx) - yaw + np.pi) % (2 * np.pi) - np.pi
        mask = (dist > 0.45) & (dist < 2.0) & (self.points[:, 2] > 0.05) & (self.points[:, 2] < 1.2) & (np.abs(ang) < 0.45)
        return float(dist[mask].min()) if mask.any() else None

    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        self._cancel_event.clear()
        await self._ensure_walk()
        if self.pose is None:
            raise RuntimeError("未收到 Go2 位姿数据")
        _, _, yaw0 = self.pose
        target = _wrap(yaw0 + math.radians(deg))
        tol = math.radians(max(3.0, tolerance_deg))
        deadline = time.monotonic() + 18.0
        try:
            while time.monotonic() < deadline and not self._cancel_event.is_set():
                err = _wrap(target - self.pose[2])
                if abs(err) <= tol:
                    break
                w = (0.8 if abs(err) > 0.35 else 0.55) * (1.0 if err >= 0 else -1.0)
                await self._send_sp("Move", {"x": 0.0, "y": 0.0, "z": w})
                await asyncio.sleep(0.45 if abs(err) > 0.35 else 0.25)
                await self._send_sp("StopMove")
                await asyncio.sleep(0.22)
        finally:
            await self._send_sp("StopMove")
        return {"status": "completed", "actual_turned_deg": round(math.degrees(_wrap(self.pose[2] - yaw0)), 1)}

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        self._cancel_event.clear()
        await self._ensure_walk()
        if self.pose is None:
            raise RuntimeError("未收到 Go2 位姿数据")
        spd = max(0.2, min(0.6, float(speed or 0.25)))
        x0, y0, yaw0 = self.pose
        tx = x0 + forward * math.cos(yaw0) - left * math.sin(yaw0)
        ty = y0 + forward * math.sin(yaw0) + left * math.cos(yaw0)
        deadline = time.monotonic() + 60.0
        try:
            while time.monotonic() < deadline and not self._cancel_event.is_set():
                x, y, yaw = self.pose
                dist = math.hypot(tx - x, ty - y)
                if dist <= 0.25:
                    break
                err = _wrap(math.atan2(ty - y, tx - x) - yaw)
                if abs(err) > 0.45:
                    await self._send_sp("Move", {"x": 0.0, "y": 0.0, "z": 0.7 if err > 0 else -0.7})
                    await asyncio.sleep(0.45)
                else:
                    front_d = self._front_obstacle_dist()
                    if front_d is not None and front_d < 0.50:
                        await self._send_sp("StopMove")
                        return {"status": "obstacle_stopped", "front_m": round(front_d, 2)}
                    await self._send_sp("Move", {"x": spd, "y": 0.0, "z": max(-0.6, min(0.6, 1.2 * err))})
                    await asyncio.sleep(0.75)
                await self._send_sp("StopMove")
                await asyncio.sleep(0.20)
        finally:
            await self._send_sp("StopMove")
        return {"status": "arrived", "moved_m": round(math.hypot(self.pose[0] - x0, self.pose[1] - y0), 3)}

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        await self._ensure_walk()
        try:
            await self._send_sp("Move", {"x": max(-0.25, min(0.35, vx)), "y": max(-0.22, min(0.22, vy)), "z": max(-0.85, min(0.85, wz))})
            await asyncio.sleep(max(0.15, min(2.0, duration)))
        finally:
            await self._send_sp("StopMove")
        return {"status": "completed"}

    async def action(self, name: str) -> dict[str, Any]:
        if name not in self.supported_actions:
            raise ValueError(f"不支持的动作: {name}")
        if name in {"Hello", "Stretch", "Scrape", "FingerHeart", "WiggleHips", "Dance1", "Dance2"}:
            await self._send_sp("BalanceStand")
            await asyncio.sleep(0.25)
        code = await self._send_sp(name, timeout=8.0)
        await asyncio.sleep(1.5)
        return {"action": name, "code": code}
