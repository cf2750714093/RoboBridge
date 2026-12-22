"""Starlette HTTP server: Client Console UI, Auto-Scanner API, Hot-Swap Device API, and OpenAPI 3.0 Control API."""
from __future__ import annotations

import asyncio
import base64
import json
import math
import time
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, Response
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from robobridge.core.capabilities import DeviceProfile
from robobridge.core.registry import DRIVER_CATALOG, DeviceManager
from robobridge.core.scanner import get_local_ipv4_list, run_full_scan

try:
    import cv2
except ImportError:
    cv2 = None  # type: ignore

UI_HTML_PATH = Path(__file__).resolve().parent.parent / "ui" / "index.html"


def encode_frame_jpeg(manager: DeviceManager) -> bytes | None:
    drv = manager.active_driver
    if drv is None or drv.latest_frame is None:
        return None
    if cv2 is not None:
        ok, buf = cv2.imencode(".jpg", drv.latest_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 86])
        if ok:
            return buf.tobytes()
    return None


def build_openapi_spec(server_url: str, manager: DeviceManager) -> dict[str, Any]:
    st = manager.status_summary()
    active_name = (st.get("active_device") or {}).get("name") or "未连接设备"
    caps = st.get("capabilities") or []
    return {
        "openapi": "3.0.3",
        "info": {
            "title": "RoboBridge Universal Robot & Manipulator API",
            "version": "0.1.0",
            "description": (
                f"通用多机器人/机械臂/人形机器人语义控制网关。当前连接设备: {active_name}，"
                f"当前激活能力: {caps}。坐标系：+forward 向前，+left/+deg 向左。"
            ),
        },
        "servers": [{"url": server_url}],
        "paths": {
            "/health": {"get": {"operationId": "robot_health", "summary": "健康检查", "responses": {"200": {"description": "OK"}}}},
            "/api/look": {
                "post": {
                    "operationId": "robot_look",
                    "summary": "获取当前设备画面、位姿/关节状态与能力清单",
                    "requestBody": {"required": False, "content": {"application/json": {"schema": {"type": "object", "properties": {"include_image_base64": {"type": "boolean", "default": False}}}}}},
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/turn": {
                "post": {
                    "operationId": "robot_turn",
                    "summary": "底盘原地转向 (+左 / -右，度)",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["deg"], "properties": {"deg": {"type": "number"}}}}}},
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/goto": {
                "post": {
                    "operationId": "robot_goto",
                    "summary": "底盘相对导航 (forward, left 米)",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["forward"], "properties": {"forward": {"type": "number"}, "left": {"type": "number", "default": 0.0}, "speed": {"type": "number"}}}}}},
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/nudge": {
                "post": {
                    "operationId": "robot_nudge",
                    "summary": "底盘短步微移 (vx, vy, wz, duration)",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "properties": {"vx": {"type": "number"}, "vy": {"type": "number"}, "wz": {"type": "number"}, "duration": {"type": "number", "default": 0.5}}}}}},
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/arm/pose": {
                "post": {
                    "operationId": "arm_move_pose",
                    "summary": "机械臂末端位姿控制 (x, y, z, roll, pitch, yaw)",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["x", "y", "z"], "properties": {"x": {"type": "number"}, "y": {"type": "number"}, "z": {"type": "number"}, "roll": {"type": "number", "default": 0.0}, "pitch": {"type": "number", "default": 1.57}, "yaw": {"type": "number", "default": 0.0}, "speed": {"type": "number", "default": 0.3}}}}}},
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/arm/joints": {
                "post": {
                    "operationId": "arm_move_joints",
                    "summary": "机械臂关节角控制（弧度数组）",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["joints"], "properties": {"joints": {"type": "array", "items": {"type": "number"}}, "speed": {"type": "number", "default": 0.3}}}}}},
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/arm/gripper": {
                "post": {
                    "operationId": "arm_gripper",
                    "summary": "夹爪 / 灵巧手开合控制 (0.0 闭合 ~ 1.0 张开)",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["open_ratio"], "properties": {"open_ratio": {"type": "number"}, "force": {"type": "number", "default": 0.5}}}}}},
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/arm/home": {"post": {"operationId": "arm_home", "summary": "机械臂一键回零", "responses": {"200": {"description": "OK"}}}},
            "/api/action": {
                "post": {
                    "operationId": "robot_action",
                    "summary": "执行设备命名动作（如 Hello / FingerHeart / WaveHand / ShakeHand / StandUp / Home）",
                    "requestBody": {"required": True, "content": {"application/json": {"schema": {"type": "object", "required": ["name"], "properties": {"name": {"type": "string"}, "async": {"type": "boolean", "default": False}}}}}},
                    "responses": {"200": {"description": "OK"}},
                }
            },
            "/api/tasks": {"get": {"operationId": "robot_tasks_list", "summary": "L2 查询异步任务列表", "responses": {"200": {"description": "OK"}}}},
            "/api/tasks/{task_id}": {"get": {"operationId": "robot_task_detail", "summary": "L2 查询指定异步任务状态", "responses": {"200": {"description": "OK"}}}},
            "/api/tasks/{task_id}/cancel": {"post": {"operationId": "robot_task_cancel", "summary": "L2 取消当前异步任务并停车", "responses": {"200": {"description": "OK"}}}},
            "/api/stop": {"post": {"operationId": "robot_stop", "summary": "全局最高优先级急停", "responses": {"200": {"description": "OK"}}}},
        },
    }


def create_http_app(manager: DeviceManager, rest_port: int = 18765, mcp_port: int = 18766) -> Starlette:
    def _authorized(request: Request) -> bool:
        if not manager.api_token:
            return True
        auth = request.headers.get("authorization", "")
        if auth.lower().startswith("bearer ") and auth[7:].strip() == manager.api_token:
            return True
        if request.headers.get("x-api-key", "").strip() == manager.api_token:
            return True
        return request.query_params.get("token", "").strip() == manager.api_token

    async def _body(request: Request) -> dict[str, Any]:
        raw = await request.body()
        return json.loads(raw.decode("utf-8")) if raw else {}

    async def ui_home(request: Request) -> Response:
        if UI_HTML_PATH.exists():
            return HTMLResponse(UI_HTML_PATH.read_text(encoding="utf-8"))
        return HTMLResponse("<h2>RoboBridge Client UI not found</h2>", status_code=404)

    async def health(request: Request) -> JSONResponse:
        return JSONResponse(manager.status_summary())

    async def openapi_json(request: Request) -> JSONResponse:
        host = request.headers.get("host") or f"127.0.0.1:{rest_port}"
        return JSONResponse(build_openapi_spec(f"http://{host}", manager))

    async def image_latest(request: Request) -> Response:
        if not _authorized(request):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        jpg = encode_frame_jpeg(manager)
        if jpg is None:
            return JSONResponse({"ok": False, "error": "No camera frame available yet"}, status_code=503)
        return Response(jpg, media_type="image/jpeg", headers={"Cache-Control": "no-store"})

    async def client_catalog(request: Request) -> JSONResponse:
        return JSONResponse(
            {
                "ok": True,
                "rest_port": rest_port,
                "mcp_port": mcp_port,
                "local_ips": get_local_ipv4_list(),
                "driver_catalog": DRIVER_CATALOG,
                "custom_devices": [d.to_dict() for d in manager.custom_devices],
                "status": manager.status_summary(),
            }
        )

    async def client_scan(request: Request) -> JSONResponse:
        res = await run_full_scan()
        res["custom_devices"] = [d.to_dict() for d in manager.custom_devices]
        return JSONResponse(res)

    async def client_switch(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        try:
            data = await _body(request)
            profile = DeviceProfile(
                id=str(data.get("id") or f"dev_{int(time.time())}"),
                name=str(data.get("name") or data["driver"]),
                driver=str(data["driver"]),
                category=str(data.get("category") or "custom"),
                params=dict(data.get("params") or {}),
                description=str(data.get("description") or ""),
                custom=bool(data.get("custom", False)),
            )
            st = await manager.switch_device(profile)
            return JSONResponse(st)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, status_code=400)

    async def client_add_device(request: Request) -> JSONResponse:
        try:
            data = await _body(request)
            profile = DeviceProfile(
                id=str(data.get("id") or f"custom_{int(time.time()*1000)}"),
                name=str(data["name"]).strip(),
                driver=str(data["driver"]).strip(),
                category=str(data.get("category") or "custom"),
                params=dict(data.get("params") or {}),
                description=str(data.get("description") or "用户自定义设备"),
                custom=True,
            )
            saved = manager.add_custom_device(profile)
            return JSONResponse({"ok": True, "device": saved.to_dict(), "custom_devices": [d.to_dict() for d in manager.custom_devices]})
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, status_code=400)

    async def client_del_device(request: Request) -> JSONResponse:
        dev_id = request.path_params["device_id"]
        removed = manager.remove_custom_device(dev_id)
        return JSONResponse({"ok": removed, "custom_devices": [d.to_dict() for d in manager.custom_devices]})

    async def client_safety(request: Request) -> JSONResponse:
        data = await _body(request)
        if "max_speed" in data:
            manager.max_speed = max(0.1, min(5.0, float(data["max_speed"])))
        if "max_dist" in data:
            manager.max_dist = max(0.5, min(20.0, float(data["max_dist"])))
        return JSONResponse({"ok": True, "safety": {"max_speed": manager.max_speed, "max_dist": manager.max_dist}})

    # --- Unified Robot Control Endpoints ---
    async def api_look(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        data = await _body(request) if request.method == "POST" else {}
        inc_b64 = bool(data.get("include_image_base64", False)) or request.query_params.get("base64") in ("1", "true")
        st = manager.status_summary()
        st["image_url"] = "/image/latest.jpg"
        if inc_b64:
            jpg = encode_frame_jpeg(manager)
            if jpg is not None:
                st["image_base64"] = base64.b64encode(jpg).decode("ascii")
        return JSONResponse(st)

    async def api_stop(request: Request) -> JSONResponse:
        await manager.cancel_active_task()
        manager.emit_event("API 急停 /api/stop")
        if manager.active_driver is None:
            return JSONResponse({"ok": True, "stopped": True, "connected": False})
        try:
            res = await manager.active_driver.stop()
            st = manager.status_summary()
            st["result"] = res
            return JSONResponse(st)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)

    async def api_tasks_list(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return JSONResponse(manager.get_task())

    async def api_task_detail(request: Request) -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        return JSONResponse(manager.get_task(request.path_params["task_id"]))

    async def api_task_cancel(request: Request) -> JSONResponse:
        cancelled = await manager.cancel_active_task()
        return JSONResponse({"ok": True, "cancelled": cancelled, "status": manager.status_summary()})

    async def _run_op(request: Request, fn, op_name: str = "motion") -> JSONResponse:
        if not _authorized(request):
            return JSONResponse({"ok": False, "error": "Unauthorized"}, status_code=401)
        try:
            data = await _body(request)
            drv = manager.require_driver()
            manager.emit_event(f"外部调用 /api/{op_name} {json.dumps(data, ensure_ascii=False)[:80]}")
            is_async = bool(data.get("async", False) or data.get("async_mode", False))
            if is_async:
                preempt = bool(data.get("preempt", True))
                rec = await manager.start_async_task(op_name, lambda: fn(drv, data), preempt=preempt)
                return JSONResponse({"ok": True, "async": True, "task": rec, "active_device": drv.profile.to_dict()})
            await manager.cancel_active_task()
            async with manager.motion_lock:
                res = await fn(drv, data)
            st = manager.status_summary()
            st["result"] = res
            return JSONResponse(st)
        except Exception as exc:
            return JSONResponse({"ok": False, "error": f"{type(exc).__name__}: {exc}"}, status_code=400)

    async def api_turn(request: Request) -> JSONResponse:
        return await _run_op(request, lambda d, p: d.turn(float(p["deg"]), float(p.get("tolerance_deg", 6.0))), "turn")

    async def api_goto(request: Request) -> JSONResponse:
        async def _go(d, p):
            fw, lf = float(p["forward"]), float(p.get("left", 0.0))
            if math.hypot(fw, lf) > manager.max_dist:
                raise ValueError(f"导航距离超过安全上限 {manager.max_dist}m")
            spd = min(manager.max_speed, float(p["speed"])) if p.get("speed") is not None else manager.max_speed
            return await d.goto(fw, lf, spd)
        return await _run_op(request, _go, "goto")

    async def api_nudge(request: Request) -> JSONResponse:
        return await _run_op(
            request,
            lambda d, p: d.nudge(float(p.get("vx", 0.0)), float(p.get("vy", 0.0)), float(p.get("wz", 0.0)), float(p.get("duration", 0.5))),
            "nudge",
        )

    async def api_arm_pose(request: Request) -> JSONResponse:
        return await _run_op(
            request,
            lambda d, p: d.arm_move_pose(
                float(p["x"]), float(p["y"]), float(p["z"]),
                float(p.get("roll", 0.0)), float(p.get("pitch", 1.57)), float(p.get("yaw", 0.0)),
                float(p.get("speed", 0.3)),
            ),
            "arm_pose",
        )

    async def api_arm_joints(request: Request) -> JSONResponse:
        return await _run_op(request, lambda d, p: d.arm_move_joints([float(v) for v in p["joints"]], float(p.get("speed", 0.3))), "arm_joints")

    async def api_arm_gripper(request: Request) -> JSONResponse:
        return await _run_op(request, lambda d, p: d.gripper(float(p["open_ratio"]), float(p.get("force", 0.5))), "arm_gripper")

    async def api_arm_home(request: Request) -> JSONResponse:
        return await _run_op(request, lambda d, _: d.arm_home(), "arm_home")

    async def api_action(request: Request) -> JSONResponse:
        return await _run_op(request, lambda d, p: d.action(str(p["name"])), "action")

    # --- L1 Low-Latency Bi-Directional WebSocket Stream (for VLA / RL / Custom Planners) ---
    async def ws_stream(websocket: WebSocket) -> None:
        if manager.api_token:
            tok = websocket.query_params.get("token", "").strip()
            if tok != manager.api_token:
                await websocket.close(code=4401)
                return
        await websocket.accept()
        cfg = {
            "hz": max(1.0, min(30.0, float(websocket.query_params.get("hz", "10")))),
            "image": websocket.query_params.get("image", "0") in ("1", "true"),
            "points": websocket.query_params.get("points", "0") in ("1", "true"),
        }

        async def _sender():
            while True:
                drv = manager.active_driver
                payload: dict[str, Any] = {
                    "type": "state",
                    "ts": round(time.time(), 3),
                    "connected": bool(drv and drv.is_connected),
                    "driver": drv.driver_name if drv else None,
                    "pose": list(drv.pose) if (drv and drv.pose is not None) else None,
                    "body_height": drv.body_height if drv else None,
                    "arm_joints": drv.arm_joints if drv else None,
                    "arm_ee_pose": drv.arm_ee_pose if drv else None,
                    "gripper_open_ratio": drv.gripper_open_ratio if drv else None,
                }
                if cfg["points"] and drv is not None and drv.points is not None:
                    step = max(1, len(drv.points) // 120)
                    payload["points_sample"] = drv.points[::step].round(3).tolist()
                if cfg["image"]:
                    jpg = encode_frame_jpeg(manager)
                    if jpg is not None:
                        payload["image_base64"] = base64.b64encode(jpg).decode("ascii")
                await websocket.send_text(json.dumps(payload, ensure_ascii=False))
                await asyncio.sleep(1.0 / cfg["hz"])

        async def _receiver():
            while True:
                raw = await websocket.receive_text()
                msg = json.loads(raw)
                mtype = str(msg.get("type", "")).lower()
                try:
                    if mtype == "config":
                        if "hz" in msg:
                            cfg["hz"] = max(1.0, min(30.0, float(msg["hz"])))
                        if "image" in msg:
                            cfg["image"] = bool(msg["image"])
                        if "points" in msg:
                            cfg["points"] = bool(msg["points"])
                        await websocket.send_text(json.dumps({"type": "ack", "config": cfg}))
                    elif mtype == "stop":
                        await manager.cancel_active_task()
                        res = await manager.require_driver().stop()
                        await websocket.send_text(json.dumps({"type": "ack", "cmd": "stop", "result": res}))
                    elif mtype == "cmd_vel":
                        drv = manager.require_driver()
                        vx = max(-manager.max_speed, min(manager.max_speed, float(msg.get("vx", 0.0))))
                        vy = max(-manager.max_speed, min(manager.max_speed, float(msg.get("vy", 0.0))))
                        wz = max(-1.5, min(1.5, float(msg.get("wz", 0.0))))
                        dur = max(0.05, min(1.0, float(msg.get("duration", 0.15))))
                        res = await drv.nudge(vx, vy, wz, dur)
                        await websocket.send_text(json.dumps({"type": "ack", "cmd": "cmd_vel", "result": res}))
                    elif mtype == "arm_joints":
                        drv = manager.require_driver()
                        res = await drv.arm_move_joints([float(v) for v in msg["joints"]], float(msg.get("speed", 0.4)))
                        await websocket.send_text(json.dumps({"type": "ack", "cmd": "arm_joints", "result": res}))
                    elif mtype == "arm_pose":
                        drv = manager.require_driver()
                        res = await drv.arm_move_pose(
                            float(msg["x"]), float(msg["y"]), float(msg["z"]),
                            float(msg.get("roll", 0.0)), float(msg.get("pitch", 1.57)), float(msg.get("yaw", 0.0)),
                            float(msg.get("speed", 0.4)),
                        )
                        await websocket.send_text(json.dumps({"type": "ack", "cmd": "arm_pose", "result": res}))
                    elif mtype == "gripper":
                        drv = manager.require_driver()
                        res = await drv.gripper(float(msg["open_ratio"]), float(msg.get("force", 0.5)))
                        await websocket.send_text(json.dumps({"type": "ack", "cmd": "gripper", "result": res}))
                except Exception as exc:
                    await websocket.send_text(json.dumps({"type": "error", "error": f"{type(exc).__name__}: {exc}"}))

        send_task = asyncio.create_task(_sender())
        try:
            await _receiver()
        except WebSocketDisconnect:
            pass
        finally:
            send_task.cancel()

    routes = [
        Route("/", ui_home, methods=["GET"]),
        Route("/docs", ui_home, methods=["GET"]),
        Route("/health", health, methods=["GET"]),
        Route("/openapi.json", openapi_json, methods=["GET"]),
        Route("/image/latest.jpg", image_latest, methods=["GET"]),
        Route("/image/annotated.jpg", image_latest, methods=["GET"]),
        Route("/client/catalog", client_catalog, methods=["GET"]),
        Route("/client/scan", client_scan, methods=["POST"]),
        Route("/client/switch", client_switch, methods=["POST"]),
        Route("/client/devices", client_add_device, methods=["POST"]),
        Route("/client/devices/{device_id}", client_del_device, methods=["DELETE"]),
        Route("/client/safety", client_safety, methods=["POST"]),
        Route("/api/look", api_look, methods=["GET", "POST"]),
        Route("/api/stop", api_stop, methods=["POST"]),
        Route("/api/tasks", api_tasks_list, methods=["GET"]),
        Route("/api/tasks/{task_id}", api_task_detail, methods=["GET"]),
        Route("/api/tasks/{task_id}/cancel", api_task_cancel, methods=["POST"]),
        Route("/api/turn", api_turn, methods=["POST"]),
        Route("/api/goto", api_goto, methods=["POST"]),
        Route("/api/nudge", api_nudge, methods=["POST"]),
        Route("/api/arm/pose", api_arm_pose, methods=["POST"]),
        Route("/api/arm/joints", api_arm_joints, methods=["POST"]),
        Route("/api/arm/gripper", api_arm_gripper, methods=["POST"]),
        Route("/api/arm/home", api_arm_home, methods=["POST"]),
        Route("/api/action", api_action, methods=["POST"]),
        WebSocketRoute("/ws/stream", ws_stream),
    ]
    app = Starlette(routes=routes)
    app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
    return app
