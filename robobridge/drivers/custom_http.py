"""Generic HTTP/REST driver: connects ANY user-added HTTP robot, robotic arm, or remote RoboBridge/Go2 gateway."""
from __future__ import annotations

import asyncio
import json
import time
import urllib.request
from typing import Any

import numpy as np

from robobridge.core.capabilities import Capability, DeviceProfile, RobotCategory, RobotDriver

try:
    import cv2
except ImportError:
    cv2 = None  # type: ignore


class CustomHTTPDriver(RobotDriver):
    driver_name = "custom_http"
    category = RobotCategory.CUSTOM
    capabilities = {Capability.PERCEPTION, Capability.LOCOMOTION, Capability.MANIPULATION, Capability.GESTURES}
    supported_actions = ["StandUp", "Sit", "Hello", "FingerHeart", "Home", "StopMove"]

    def __init__(self, profile: DeviceProfile) -> None:
        super().__init__(profile)
        self.base_url = str(profile.params.get("base_url") or "http://127.0.0.1:18765").rstrip("/")
        self.api_key = str(profile.params.get("api_key") or "").strip()
        self._connected = False

    @property
    def is_connected(self) -> bool:
        return self._connected

    def _headers(self, is_json: bool = True) -> dict[str, str]:
        h: dict[str, str] = {}
        if is_json:
            h["Content-Type"] = "application/json"
        if self.api_key:
            h["Authorization"] = f"Bearer {self.api_key}"
            h["X-API-Key"] = self.api_key
        return h

    def _req_json(self, method: str, path: str, payload: dict[str, Any] | None = None, timeout: float = 30.0) -> dict[str, Any]:
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(f"{self.base_url}{path}", data=data, headers=self._headers(data is not None), method=method)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def _fetch_img(self) -> None:
        if cv2 is None:
            return
        for path in ("/image/annotated.jpg", "/image/raw.jpg", "/snapshot.jpg"):
            try:
                req = urllib.request.Request(f"{self.base_url}{path}", headers=self._headers(False), method="GET")
                with urllib.request.urlopen(req, timeout=3.0) as resp:
                    img = cv2.imdecode(np.frombuffer(resp.read(), dtype=np.uint8), cv2.IMREAD_COLOR)
                    if img is not None:
                        self.latest_frame = img
                        self.latest_frame_time = time.monotonic()
                        self.frame_count += 1
                        return
            except Exception:
                continue

    async def connect(self) -> None:
        res = await asyncio.to_thread(self._req_json, "GET", "/health", None, 4.0)
        if not res.get("ok", True):
            raise RuntimeError(f"远端设备健康检查失败: {res}")
        await asyncio.to_thread(self._fetch_img)
        self._connected = True

    async def disconnect(self) -> None:
        self._connected = False

    async def stop(self) -> dict[str, Any]:
        return await asyncio.to_thread(self._req_json, "POST", "/api/stop", {}, 10.0)

    async def turn(self, deg: float, tolerance_deg: float = 6.0) -> dict[str, Any]:
        res = await asyncio.to_thread(self._req_json, "POST", "/api/turn", {"deg": deg, "tolerance_deg": tolerance_deg}, 30.0)
        await asyncio.to_thread(self._fetch_img)
        return res

    async def goto(self, forward: float, left: float = 0.0, speed: float | None = None) -> dict[str, Any]:
        payload: dict[str, Any] = {"forward": forward, "left": left}
        if speed is not None:
            payload["speed"] = speed
        res = await asyncio.to_thread(self._req_json, "POST", "/api/goto", payload, 120.0)
        await asyncio.to_thread(self._fetch_img)
        return res

    async def nudge(self, vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5) -> dict[str, Any]:
        res = await asyncio.to_thread(self._req_json, "POST", "/api/nudge", {"vx": vx, "vy": vy, "wz": wz, "duration": duration}, 15.0)
        await asyncio.to_thread(self._fetch_img)
        return res

    async def arm_move_pose(self, x: float, y: float, z: float, roll: float = 0.0, pitch: float = 0.0, yaw: float = 0.0, speed: float = 0.3) -> dict[str, Any]:
        return await asyncio.to_thread(
            self._req_json, "POST", "/api/arm/pose",
            {"x": x, "y": y, "z": z, "roll": roll, "pitch": pitch, "yaw": yaw, "speed": speed}, 30.0,
        )

    async def arm_move_joints(self, joints: list[float], speed: float = 0.3) -> dict[str, Any]:
        return await asyncio.to_thread(self._req_json, "POST", "/api/arm/joints", {"joints": joints, "speed": speed}, 30.0)

    async def gripper(self, open_ratio: float, force: float = 0.5) -> dict[str, Any]:
        return await asyncio.to_thread(self._req_json, "POST", "/api/arm/gripper", {"open_ratio": open_ratio, "force": force}, 15.0)

    async def arm_home(self) -> dict[str, Any]:
        return await asyncio.to_thread(self._req_json, "POST", "/api/arm/home", {}, 30.0)

    async def action(self, name: str) -> dict[str, Any]:
        res = await asyncio.to_thread(self._req_json, "POST", "/api/action", {"name": name}, 20.0)
        await asyncio.to_thread(self._fetch_img)
        return res
