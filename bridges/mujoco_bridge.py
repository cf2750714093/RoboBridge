#!/usr/bin/env python3
"""Universal MuJoCo Bridge for RoboBridge.

Launches the standard interactive MuJoCo 3D viewer for ANY MJCF (.xml) model (Unitree G1, Go2,
robotic arms, dexterous hands, etc.) while exposing a standard HTTP robot interface on :8080 so
RoboBridge's Auto-Scanner discovers and connects to it automatically!

Usage:
  python bridges/mujoco_bridge.py \
      --mjcf /path/to/mujoco_menagerie/unitree_g1/scene_desk_cams.xml
"""
from __future__ import annotations

import argparse
import json
import math
import os
import signal
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import cv2
import mujoco
import mujoco.viewer
import numpy as np


class MuJoCoBridgeState:
    def __init__(self, mjcf_path: str, name: str, camera_name: str = "") -> None:
        self.mjcf_path = os.path.abspath(mjcf_path)
        self.name = name or f"MuJoCo ({os.path.basename(mjcf_path)})"
        self.model = mujoco.MjModel.from_xml_path(self.mjcf_path)
        self.data = mujoco.MjData(self.model)

        # If a "home" or initial keyframe exists, load it so G1 starts upright
        if self.model.nkey > 0:
            mujoco.mj_resetDataKeyframe(self.model, self.data, 0)
        mujoco.mj_forward(self.model, self.data)

        self.actuator_names = [
            mujoco.mj_id2name(self.model, mujoco.mjtObj.mjOBJ_ACTUATOR, i) or f"act_{i}"
            for i in range(self.model.nu)
        ]
        self.camera_names = [
            mujoco.mj_id2name(self.model, mujoco.mjtObj.mjOBJ_CAMERA, i) or f"cam_{i}"
            for i in range(self.model.ncam)
        ]
        if camera_name and camera_name in self.camera_names:
            self.active_camera = camera_name
        elif "head_cam" in self.camera_names:
            self.active_camera = "head_cam"
        elif self.camera_names:
            self.active_camera = self.camera_names[0]
        else:
            self.active_camera = ""

        self.home_ctrl = self.data.ctrl.copy() if self.model.nu > 0 else np.zeros(0)
        self.target_ctrl = self.home_ctrl.copy()
        self.lock = threading.Lock()
        self.latest_jpeg: bytes | None = None
        self.wave_until: float = 0.0
        self.last_cmd_label: str = "Ready (Waiting for Agent Command)"
        self.running = True

        # Detect category heuristically from model filename/actuators
        lower = (self.name + " " + self.mjcf_path).lower()
        if "g1" in lower or "h1" in lower or "humanoid" in lower:
            self.category = "humanoid"
        elif "go2" in lower or "quadruped" in lower:
            self.category = "quadruped"
        else:
            self.category = "arm"

    def _find_actuator(self, *keywords: str) -> int | None:
        for i, n in enumerate(self.actuator_names):
            nl = n.lower()
            if all(k in nl for k in keywords):
                return i
        return None

    def set_joints(self, joints: list[float] | dict[str, float]) -> dict[str, Any]:
        with self.lock:
            self.wave_until = 0.0
            self.last_cmd_label = "arm_move_joints"
            if isinstance(joints, dict):
                updated = []
                for k, v in joints.items():
                    if k in self.actuator_names:
                        idx = self.actuator_names.index(k)
                        self.target_ctrl[idx] = float(v)
                        updated.append(k)
                return {"status": "ok", "updated": updated}
            n = min(len(joints), self.model.nu)
            for i in range(n):
                self.target_ctrl[i] = float(joints[i])
            return {"status": "ok", "count": n}

    def set_gripper(self, open_ratio: float) -> dict[str, Any]:
        r = max(0.0, min(1.0, float(open_ratio)))
        with self.lock:
            self.wave_until = 0.0
            self.last_cmd_label = f"gripper(open={int(r*100)}%)"
            matched = []
            for i, name in enumerate(self.actuator_names):
                nl = name.lower()
                if any(k in nl for k in ("hand", "finger", "gripper", "thumb", "index", "middle")):
                    lo, hi = self.model.actuator_ctrlrange[i]
                    if hi > lo:
                        # open_ratio=1.0 -> open (lo or 0), open_ratio=0.0 -> closed (mid/hi)
                        self.target_ctrl[i] = lo + (1.0 - r) * (hi - lo) * 0.75
                    else:
                        self.target_ctrl[i] = 0.0 if r > 0.5 else 0.8
                    matched.append(name)
            return {"status": "ok", "open_ratio": r, "matched_actuators": len(matched)}

    def go_home(self) -> dict[str, Any]:
        with self.lock:
            self.wave_until = 0.0
            self.last_cmd_label = "Home"
            self.target_ctrl[:] = self.home_ctrl
        return {"status": "homed"}

    def stop(self) -> dict[str, Any]:
        with self.lock:
            self.wave_until = 0.0
            self.last_cmd_label = "E-STOP"
            if self.model.nu > 0:
                self.target_ctrl[:] = self.data.ctrl
        return {"stopped": True}

    def perform_action(self, name: str) -> dict[str, Any]:
        if name in ("Home", "StandUp"):
            return self.go_home()
        if name == "OpenGripper":
            return self.set_gripper(1.0)
        if name == "CloseGripper":
            return self.set_gripper(0.0)
        if name == "StopMove":
            return self.stop()

        with self.lock:
            self.last_cmd_label = f"action({name})"
            if name in ("WaveHand", "RaiseRightHand", "Hello", "HighFive"):
                sp = self._find_actuator("right", "shoulder", "pitch")
                sr = self._find_actuator("right", "shoulder", "roll")
                el = self._find_actuator("right", "elbow")
                if sp is not None:
                    self.target_ctrl[sp] = -1.25
                if sr is not None:
                    self.target_ctrl[sr] = -0.35
                if el is not None:
                    self.target_ctrl[el] = 0.45
                if name in ("WaveHand", "Hello"):
                    self.wave_until = time.monotonic() + 3.0
                return {"action": name, "status": "ok"}
            if name == "RaiseLeftHand":
                sp = self._find_actuator("left", "shoulder", "pitch")
                sr = self._find_actuator("left", "shoulder", "roll")
                el = self._find_actuator("left", "elbow")
                if sp is not None:
                    self.target_ctrl[sp] = -1.25
                if sr is not None:
                    self.target_ctrl[sr] = 0.35
                if el is not None:
                    self.target_ctrl[el] = 0.45
                return {"action": name, "status": "ok"}
        return {"action": name, "status": "ignored_unknown"}

    def step_control(self) -> None:
        with self.lock:
            if self.wave_until > time.monotonic():
                sr = self._find_actuator("right", "shoulder", "roll")
                el = self._find_actuator("right", "elbow")
                phase = math.sin(time.monotonic() * 6.0)
                if sr is not None:
                    self.target_ctrl[sr] = -0.35 + 0.25 * phase
                if el is not None:
                    self.target_ctrl[el] = 0.45 + 0.20 * phase
            if self.model.nu > 0:
                # Smooth slew-rate interpolation toward target_ctrl
                self.data.ctrl[:] = self.data.ctrl + 0.08 * (self.target_ctrl - self.data.ctrl)
            mujoco.mj_step(self.model, self.data)


def start_http_server(bridge: MuJoCoBridgeState, host: str, port: int) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:
            return

        def _send_json(self, obj: dict[str, Any], code: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(raw)

        def _read_json(self) -> dict[str, Any]:
            ln = int(self.headers.get("Content-Length", "0"))
            return json.loads(self.rfile.read(ln).decode("utf-8")) if ln > 0 else {}

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/health":
                self._send_json(
                    {
                        "ok": True,
                        "name": bridge.name,
                        "category": bridge.category,
                        "simulator": "mujoco",
                        "mjcf": bridge.mjcf_path,
                        "nu": bridge.model.nu,
                        "cameras": bridge.camera_names,
                        "active_camera": bridge.active_camera,
                    }
                )
            elif path in ("/image/raw.jpg", "/image/annotated.jpg", "/snapshot.jpg"):
                jpg = bridge.latest_jpeg
                if not jpg:
                    self._send_json({"ok": False, "error": "Renderer initializing"}, 503)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpg)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpg)
            else:
                self._send_json({"ok": False, "error": f"Unknown GET {path}"}, 404)

        def do_POST(self) -> None:
            path = self.path.split("?", 1)[0]
            try:
                body = self._read_json()
                if path == "/api/stop":
                    self._send_json(bridge.stop())
                elif path == "/api/shutdown":
                    bridge.running = False
                    self._send_json({"ok": True, "shutting_down": True})
                elif path == "/api/arm/home":
                    self._send_json(bridge.go_home())
                elif path == "/api/arm/joints":
                    self._send_json(bridge.set_joints(body["joints"]))
                elif path == "/api/arm/gripper":
                    self._send_json(bridge.set_gripper(float(body.get("open_ratio", 1.0))))
                elif path == "/api/action":
                    self._send_json(bridge.perform_action(str(body.get("name", "Home"))))
                else:
                    self._send_json({"ok": True, "note": f"No-op on MuJoCo bridge for {path}"})
            except Exception as exc:
                self._send_json({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, 400)

    srv = ThreadingHTTPServer((host, port), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main() -> None:
    parser = argparse.ArgumentParser(description="Universal MuJoCo 3D Viewer + RoboBridge HTTP Bridge")
    parser.add_argument("--mjcf", required=True, help="Path to MuJoCo MJCF .xml file")
    parser.add_argument("--name", default="", help="Display name shown in RoboBridge auto-scan")
    parser.add_argument("--camera", default="", help="Camera name ('overview' for 3rd-person demo camera, or 'head_cam')")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8080)
    parser.add_argument("--headless", action="store_true", help="Run without opening 3D viewer window")
    parser.add_argument("--record", default="", help="Optional MP4 output path to record demo video (20 FPS)")
    args = parser.parse_args()

    bridge = MuJoCoBridgeState(args.mjcf, name=args.name, camera_name="" if args.camera == "overview" else args.camera)

    def _on_sig(_signum, _frame):
        bridge.running = False

    signal.signal(signal.SIGTERM, _on_sig)
    signal.signal(signal.SIGINT, _on_sig)
    use_overview_cam = args.camera == "overview"
    srv = start_http_server(bridge, args.host, args.port)
    print(f"[MuJoCoBridge] 已加载模型: {bridge.name} (nu={bridge.model.nu}, cams={bridge.camera_names})", flush=True)
    print(f"[MuJoCoBridge] 接口已就绪: http://127.0.0.1:{args.port}/health", flush=True)

    render_w = min(640, int(bridge.model.vis.global_.offwidth or 640))
    render_h = min(480, int(bridge.model.vis.global_.offheight or 480))
    renderer = None
    overview_cam = None
    if use_overview_cam:
        overview_cam = mujoco.MjvCamera()
        overview_cam.type = mujoco.mjtCamera.mjCAMERA_FREE
        overview_cam.lookat[:] = [0.15, 0.0, 0.92]
        overview_cam.distance = 1.85
        overview_cam.azimuth = 142.0
        overview_cam.elevation = -16.0
    try:
        renderer = mujoco.Renderer(bridge.model, height=render_h, width=render_w)
    except Exception as exc:
        print(f"[MuJoCoBridge] 离屏渲染器初始化跳过: {exc}", flush=True)

    writer = None
    if args.record and renderer is not None:
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(args.record, fourcc, 20.0, (render_w, render_h))
        print(f"[MuJoCoBridge] 正在录制 Demo 视频 -> {args.record} (800x600 @ 20fps)", flush=True)

    def _render_once():
        if renderer is None:
            return
        try:
            with bridge.lock:
                if overview_cam is not None:
                    renderer.update_scene(bridge.data, camera=overview_cam)
                elif bridge.active_camera:
                    renderer.update_scene(bridge.data, camera=bridge.active_camera)
                else:
                    renderer.update_scene(bridge.data)
                rgb = renderer.render()
                cmd_lbl = bridge.last_cmd_label
            bgr = cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)
            # 底部简洁指令水印条
            cv2.rectangle(bgr, (0, render_h - 36), (render_w, render_h), (20, 24, 32), -1)
            cv2.putText(
                bgr,
                f"RoboBridge x MuJoCo G1  |  {cmd_lbl}",
                (14, render_h - 12),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.56,
                (235, 242, 250),
                1,
                cv2.LINE_AA,
            )
            if writer is not None:
                writer.write(bgr)
            ok, buf = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            if ok:
                bridge.latest_jpeg = buf.tobytes()
        except Exception:
            pass

    dt = bridge.model.opt.timestep
    render_period = 0.05 if writer is not None else 0.12
    last_render = 0.0
    try:
        if args.headless:
            while bridge.running:
                t0 = time.monotonic()
                bridge.step_control()
                if t0 - last_render >= render_period:
                    _render_once()
                    last_render = t0
                sleep_t = dt - (time.monotonic() - t0)
                if sleep_t > 0:
                    time.sleep(sleep_t)
        else:
            with mujoco.viewer.launch_passive(bridge.model, bridge.data) as viewer:
                while viewer.is_running() and bridge.running:
                    t0 = time.monotonic()
                    bridge.step_control()
                    viewer.sync()
                    if t0 - last_render >= render_period:
                        _render_once()
                        last_render = t0
                    sleep_t = dt - (time.monotonic() - t0)
                    if sleep_t > 0:
                        time.sleep(sleep_t)
    except KeyboardInterrupt:
        pass
    finally:
        bridge.running = False
        if writer is not None:
            writer.release()
            print(f"[MuJoCoBridge] Demo 视频已保存: {args.record}", flush=True)
        if renderer is not None:
            try:
                renderer.close()
            except Exception:
                pass
        srv.shutdown()


if __name__ == "__main__":
    main()
