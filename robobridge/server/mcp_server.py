"""Universal MCP Server for RoboBridge (multimodal ImageContent + locomotion + manipulation + hot-swap)."""
from __future__ import annotations

import base64
import json
import math
from typing import Any

from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent, TextContent

from robobridge.core.capabilities import DeviceProfile
from robobridge.core.registry import DeviceManager
from robobridge.core.scanner import run_full_scan
from robobridge.server.app import encode_frame_jpeg


def create_mcp_server(manager: DeviceManager) -> MCPServer:
    mcp = MCPServer(
        name="robobridge",
        title="RoboBridge Universal Embodied AI Gateway",
        description="Universal multimodal MCP gateway for quadrupeds (Go2), humanoids (G1), robotic arms, ROS 2, and custom robots.",
        instructions=(
            "You are connected to RoboBridge, a universal multi-robot gateway. "
            "Call robot_look first to inspect the active device's camera image, category (quadruped/humanoid/arm), "
            "and supported capabilities. Use locomotion tools (robot_turn, robot_goto, robot_nudge) for mobile bases, "
            "manipulation tools (arm_move_pose, arm_move_joints, arm_gripper, arm_home) for arms/humanoids, "
            "robot_action for named gestures, and robot_stop for emergency halt."
        ),
        version="0.1.0",
    )

    def _pack(extra: dict[str, Any] | None = None, include_image: bool = True) -> list[ImageContent | TextContent]:
        items: list[ImageContent | TextContent] = []
        if include_image:
            jpg = encode_frame_jpeg(manager)
            if jpg is not None:
                items.append(ImageContent(type="image", data=base64.b64encode(jpg).decode("ascii"), mime_type="image/jpeg"))
        payload = manager.status_summary()
        if extra:
            payload.update(extra)
        items.append(TextContent(type="text", text=json.dumps(payload, ensure_ascii=False, indent=2)))
        return items

    @mcp.tool(structured_output=False)
    async def robot_look(include_image: bool = True) -> list[ImageContent | TextContent]:
        """Observe the active robot's latest camera frame, capabilities, pose, arm joints, and gripper state."""
        return _pack(include_image=include_image)

    @mcp.tool(structured_output=False)
    async def robot_scan() -> list[TextContent]:
        """Scan LAN ports, local serial ports, active ROS 2 topics, and built-in device presets."""
        res = await run_full_scan()
        res["custom_devices"] = [d.to_dict() for d in manager.custom_devices]
        return [TextContent(type="text", text=json.dumps(res, ensure_ascii=False, indent=2))]

    @mcp.tool(structured_output=False)
    async def robot_switch_device(
        driver: str,
        name: str = "",
        category: str = "custom",
        params_json: str = "{}",
    ) -> list[ImageContent | TextContent]:
        """Hot-switch the active robot/arm driver (e.g. unitree_go2_webrtc, unitree_g1_sdk2, ros2_universal, mock_quadruped, mock_arm, mock_humanoid)."""
        params = json.loads(params_json) if params_json else {}
        prof = DeviceProfile(id=f"mcp_{driver}", name=name or driver, driver=driver, category=category, params=params)
        await manager.switch_device(prof)
        return _pack({"switched": True}, include_image=True)

    @mcp.tool(structured_output=False)
    async def robot_turn(deg: float, async_mode: bool = False, include_image: bool = True) -> list[ImageContent | TextContent]:
        """Rotate mobile base in place (+deg LEFT, -deg RIGHT). Set async_mode=True for non-blocking execution."""
        drv = manager.require_driver()
        if async_mode:
            rec = await manager.start_async_task("turn", lambda: drv.turn(deg))
            return _pack({"async": True, "task": rec}, include_image=False)
        await manager.cancel_active_task()
        async with manager.motion_lock:
            res = await drv.turn(deg)
        return _pack({"result": res}, include_image=include_image)

    @mcp.tool(structured_output=False)
    async def robot_goto(
        forward: float,
        left: float = 0.0,
        speed: float | None = None,
        async_mode: bool = False,
        include_image: bool = True,
    ) -> list[ImageContent | TextContent]:
        """Move mobile base relative to current pose (forward, left in meters; +left is LEFT).
        Set async_mode=True to return immediately so the agent can look & replan dynamically while moving."""
        if math.hypot(forward, left) > manager.max_dist:
            raise ValueError(f"Distance exceeds safety limit {manager.max_dist}m")
        spd = min(manager.max_speed, speed) if speed is not None else manager.max_speed
        drv = manager.require_driver()
        if async_mode:
            rec = await manager.start_async_task("goto", lambda: drv.goto(forward, left, spd))
            return _pack({"async": True, "task": rec}, include_image=False)
        await manager.cancel_active_task()
        async with manager.motion_lock:
            res = await drv.goto(forward, left, spd)
        return _pack({"result": res}, include_image=include_image)

    @mcp.tool(structured_output=False)
    async def robot_nudge(vx: float = 0.0, vy: float = 0.0, wz: float = 0.0, duration: float = 0.5, include_image: bool = True) -> list[ImageContent | TextContent]:
        """Short velocity pulse for mobile base fine adjustment."""
        drv = manager.require_driver()
        async with manager.motion_lock:
            res = await drv.nudge(vx, vy, wz, duration)
        return _pack({"result": res}, include_image=include_image)

    @mcp.tool(structured_output=False)
    async def arm_move_pose(
        x: float,
        y: float,
        z: float,
        roll: float = 0.0,
        pitch: float = 1.57,
        yaw: float = 0.0,
        speed: float = 0.3,
        include_image: bool = True,
    ) -> list[ImageContent | TextContent]:
        """Move robotic arm end-effector to Cartesian pose (meters, radians)."""
        drv = manager.require_driver()
        async with manager.motion_lock:
            res = await drv.arm_move_pose(x, y, z, roll, pitch, yaw, speed)
        return _pack({"result": res}, include_image=include_image)

    @mcp.tool(structured_output=False)
    async def arm_move_joints(joints: list[float], speed: float = 0.3, include_image: bool = True) -> list[ImageContent | TextContent]:
        """Move robotic arm joints to target angles in radians."""
        drv = manager.require_driver()
        async with manager.motion_lock:
            res = await drv.arm_move_joints(joints, speed)
        return _pack({"result": res}, include_image=include_image)

    @mcp.tool(structured_output=False)
    async def arm_gripper(open_ratio: float, force: float = 0.5, include_image: bool = True) -> list[ImageContent | TextContent]:
        """Control robotic gripper or dexterous hand (0.0=closed, 1.0=fully open)."""
        drv = manager.require_driver()
        async with manager.motion_lock:
            res = await drv.gripper(open_ratio, force)
        return _pack({"result": res}, include_image=include_image)

    @mcp.tool(structured_output=False)
    async def arm_home(include_image: bool = True) -> list[ImageContent | TextContent]:
        """Return robotic arm to its safe home posture."""
        drv = manager.require_driver()
        async with manager.motion_lock:
            res = await drv.arm_home()
        return _pack({"result": res}, include_image=include_image)

    @mcp.tool(structured_output=False)
    async def robot_action(name: str, include_image: bool = True) -> list[ImageContent | TextContent]:
        """Execute a named gesture or posture supported by the active device (e.g. Hello, FingerHeart, WaveHand, ShakeHand, StandUp, Home)."""
        drv = manager.require_driver()
        async with manager.motion_lock:
            res = await drv.action(name)
        return _pack({"result": res}, include_image=include_image)

    @mcp.tool(structured_output=False)
    async def robot_task_status(task_id: str = "") -> list[TextContent]:
        """Query L2 async task status (omit task_id to list recent tasks and active_task_id)."""
        return [TextContent(type="text", text=json.dumps(manager.get_task(task_id or None), ensure_ascii=False, indent=2))]

    @mcp.tool(structured_output=False)
    async def robot_stop() -> list[TextContent]:
        """Highest-priority emergency stop: cancels any running L2 async task and halts the active robot or arm."""
        await manager.cancel_active_task()
        drv = manager.require_driver()
        res = await drv.stop()
        return [TextContent(type="text", text=json.dumps({"ok": True, "result": res}, ensure_ascii=False))]

    return mcp
