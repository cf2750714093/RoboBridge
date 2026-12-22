"""Unified cross-platform CLI entrypoint: runs Client UI + OpenAPI REST (:18765) and MCP Server (:18766) in one process."""
from __future__ import annotations

import argparse
import asyncio
import webbrowser

import uvicorn

from robobridge.core.capabilities import DeviceProfile
from robobridge.core.registry import DeviceManager
from robobridge.core.scanner import get_local_ipv4_list
from robobridge.drivers import register_builtin_drivers
from robobridge.server.app import create_http_app
from robobridge.server.mcp_server import create_mcp_server


async def _serve_all(args: argparse.Namespace) -> None:
    register_builtin_drivers()
    manager = DeviceManager()

    # Connect initial device (defaults to mock_quadruped so beginners see a working preview immediately)
    if args.driver and args.driver != "none":
        init_params = {}
        if args.ip:
            init_params["ip"] = args.ip
        if args.iface:
            init_params["iface"] = args.iface
        prof = DeviceProfile(
            id=f"init_{args.driver}",
            name=f"初始设备 ({args.driver})",
            driver=args.driver,
            category="quadruped",
            params=init_params,
        )
        try:
            await manager.switch_device(prof)
        except Exception as exc:
            print(f"[RoboBridge] 初始驱动 {args.driver} 连接失败（可在客户端切换）: {exc}", flush=True)

    http_app = create_http_app(manager, rest_port=args.port, mcp_port=args.mcp_port)
    mcp_server = create_mcp_server(manager)
    mcp_app = mcp_server.streamable_http_app(
        streamable_http_path="/mcp",
        stateless_http=True,
        host=args.host,
    )

    cfg_http = uvicorn.Config(http_app, host=args.host, port=args.port, log_level="warning")
    cfg_mcp = uvicorn.Config(mcp_app, host=args.host, port=args.mcp_port, log_level="warning")
    srv_http = uvicorn.Server(cfg_http)
    srv_mcp = uvicorn.Server(cfg_mcp)

    ips = get_local_ipv4_list()
    print("============================================================", flush=True)
    print("  RoboBridge Universal Embodied Client & Agent Gateway", flush=True)
    print("============================================================", flush=True)
    print(f"  Client Console UI : http://127.0.0.1:{args.port}", flush=True)
    print(f"  OpenAPI 3.0 Schema: http://127.0.0.1:{args.port}/openapi.json", flush=True)
    print(f"  MCP Server (HTTP) : http://127.0.0.1:{args.mcp_port}/mcp", flush=True)
    for ip in ips:
        print(f"  LAN Client / MCP  : http://{ip}:{args.port}  |  http://{ip}:{args.mcp_port}/mcp", flush=True)
    print("============================================================", flush=True)

    if args.open:
        async def _open_browser():
            await asyncio.sleep(1.0)
            webbrowser.open(f"http://127.0.0.1:{args.port}")
        asyncio.create_task(_open_browser())

    await asyncio.gather(srv_http.serve(), srv_mcp.serve())


def main() -> None:
    parser = argparse.ArgumentParser(description="RoboBridge 通用多机器人/机械臂/人形智能体轻量客户端")
    parser.add_argument("--headless", action="store_true", help="无界面后台模式（仅启动 MCP :18766 + OpenAPI :18765）")
    parser.add_argument("--host", default="0.0.0.0", help="监听地址（默认 0.0.0.0）")
    parser.add_argument("--port", type=int, default=18765, help="OpenAPI REST 端口（默认 18765）")
    parser.add_argument("--mcp-port", type=int, default=18766, help="MCP Streamable HTTP 端口（默认 18766）")
    parser.add_argument("--driver", default="mock_quadruped", help="headless 模式默认连接的驱动")
    parser.add_argument("--ip", default="", help="可选：初始设备 IP")
    parser.add_argument("--iface", default="", help="可选：SDK2 网卡名")
    parser.add_argument("--open", action="store_true", help="headless 模式下打开浏览器")
    args = parser.parse_args()
    if not args.headless:
        from robobridge.desktop_client import RoboBridgeDesktopApp
        RoboBridgeDesktopApp(rest_port=args.port, mcp_port=args.mcp_port).run()
        return
    try:
        asyncio.run(_serve_all(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
