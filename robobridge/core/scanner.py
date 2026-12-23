"""Cross-platform automatic discovery scanner: LAN robot/arm ports, serial ports, ROS 2 topics, and mock devices."""
from __future__ import annotations

import asyncio
import ipaddress
import os
import platform
import socket
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Any


# Known robot / manipulator LAN signatures: (port, driver, category, label)
PORT_SIGNATURES: list[tuple[int, str, str, str]] = [
    (9991, "unitree_go2_webrtc", "quadruped", "宇树 Go2 (WebRTC :9991)"),
    (30002, "custom_http", "arm", "UR / 工业机械臂接口 (:30002)"),
    (8080, "custom_http", "arm", "机械臂 / HTTP 机器人服务 (:8080)"),
    (18765, "custom_http", "quadruped", "远程 RoboBridge / Go2 网关 (:18765)"),
]


def get_local_ipv4_list() -> list[str]:
    ips: set[str] = set()
    primary_ip: str | None = None
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if not ip.startswith("127.") and not ip.startswith("169.254.") and not ip.startswith("198.18."):
                ips.add(ip)
    except Exception:
        pass
    # Probe default outbound route so the OS primary interface is ranked first
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        if not ip.startswith("127.") and not ip.startswith("198.18."):
            primary_ip = ip
            ips.add(ip)
    except Exception:
        pass
    if platform.system() != "Windows":
        try:
            out = subprocess.check_output(["hostname", "-I"], text=True, timeout=2)
            for tok in out.split():
                if "." in tok and not tok.startswith("127.") and not tok.startswith("198.18."):
                    ips.add(tok)
        except Exception:
            pass

    def _ip_sort_key(addr: str) -> tuple[int, str]:
        if primary_ip and addr == primary_ip:
            return (0, addr)
        if addr.startswith("192.168."):
            return (1, addr)
        if addr.startswith("172."):
            return (2, addr)
        if addr.startswith("10."):
            return (3, addr)
        return (4, addr)

    return sorted(ips, key=_ip_sort_key)


def get_network_interfaces() -> list[dict[str, str]]:
    """Return local network interfaces with name, IPv4, and state for SDK2/DDS selection."""
    results: list[dict[str, str]] = []
    if platform.system() == "Linux":
        try:
            out = subprocess.check_output(["ip", "-4", "-br", "addr"], text=True, timeout=2)
            for line in out.splitlines():
                parts = line.split()
                if len(parts) < 2:
                    continue
                name, state = parts[0], parts[1]
                if name == "lo" or name.startswith(("docker", "br-", "veth", "virbr")):
                    continue
                ip = parts[2].split("/")[0] if len(parts) >= 3 else ""
                results.append({"name": name, "ip": ip, "state": state})
        except Exception:
            pass
        # Also include UP/DOWN physical NICs without IPv4 yet (e.g. newly plugged Ethernet cable)
        try:
            seen = {r["name"] for r in results}
            for nic in sorted(os.listdir("/sys/class/net")):
                if nic in seen or nic == "lo" or nic.startswith(("docker", "br-", "veth", "virbr")):
                    continue
                state = "UNKNOWN"
                try:
                    with open(f"/sys/class/net/{nic}/operstate", "r", encoding="utf-8") as fh:
                        state = fh.read().strip().upper()
                except Exception:
                    pass
                results.append({"name": nic, "ip": "", "state": state})
        except Exception:
            pass
    elif platform.system() == "Windows":
        try:
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", "Get-NetIPAddress -AddressFamily IPv4 | ForEach-Object { \"$($_.InterfaceAlias)|$($_.IPAddress)\" }"],
                text=True,
                timeout=3,
            )
            seen: set[str] = set()
            for line in out.splitlines():
                if "|" not in line:
                    continue
                name, ip = [s.strip() for s in line.split("|", 1)]
                if not name or name in seen or ip.startswith(("127.", "169.254.")):
                    continue
                seen.add(name)
                results.append({"name": name, "ip": ip, "state": "UP"})
        except Exception:
            pass

    def _nic_rank(item: dict[str, str]) -> tuple[int, str]:
        ip = item.get("ip", "")
        state = item.get("state", "")
        if ip.startswith("192.168.123."):
            return (0, item["name"])  # Unitree wired default subnet
        if state == "UP" and ip:
            return (1, item["name"])
        if state == "UP":
            return (2, item["name"])
        return (3, item["name"])

    results.sort(key=_nic_rank)
    return results


def get_default_unitree_iface() -> str:
    """Auto-detect the best network interface for Unitree SDK2/DDS (prefers 192.168.123.x)."""
    nics = get_network_interfaces()
    if nics:
        return nics[0]["name"]
    return "eth0"


def _probe_tcp(ip: str, port: int, timeout: float = 0.22) -> bool:
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(timeout)
    try:
        return s.connect_ex((ip, port)) == 0
    except Exception:
        return False
    finally:
        s.close()


def _probe_go2_webrtc(ip: str, timeout: float = 0.35) -> bool:
    """Verify a real Unitree Go2 WebRTC signaling server on :9991 (filters out VPN/TUN fake TCP handshakes)."""
    import urllib.request

    try:
        req = urllib.request.Request(
            f"http://{ip}:9991/con_notify",
            data=b"{}",
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(256)
            return resp.status == 200 and len(body) > 4
    except Exception:
        return False


def _probe_http_gateway(ip: str, port: int, timeout: float = 0.30) -> dict[str, Any] | None:
    """Verify a real HTTP robot/arm/MuJoCo bridge responds to /health with JSON."""
    import json
    import urllib.request

    try:
        req = urllib.request.Request(f"http://{ip}:{port}/health", method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(1024).decode("utf-8", errors="ignore")
            if resp.status == 200 and "{" in body:
                data = json.loads(body)
                if isinstance(data, dict) and data.get("ok"):
                    return data
    except Exception:
        pass
    return None


def _candidate_lan_ips(local_ips: list[str]) -> list[str]:
    targets: list[str] = ["192.168.12.1", "172.20.10.2"]
    seen = set(targets)
    for lip in local_ips:
        try:
            net = ipaddress.ip_network(f"{lip}/24", strict=False)
            parts = lip.split(".")
            prefix = ".".join(parts[:3])
            host_num = int(parts[3])
            nums = list(range(1, 20)) + list(range(max(20, host_num - 5), min(254, host_num + 6))) + [100, 101, 128, 161, 164]
            for n in nums:
                cand = f"{prefix}.{n}"
                if cand != lip and cand not in seen and ipaddress.ip_address(cand) in net:
                    seen.add(cand)
                    targets.append(cand)
        except Exception:
            continue
    return targets


def scan_lan_sync(local_ips: list[str]) -> list[dict[str, Any]]:
    """Fast concurrent LAN probe with protocol-level verification (immune to Clash/TUN fake SYN-ACK)."""
    candidates = _candidate_lan_ips(local_ips)
    found: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=48) as pool:
        go2_futs = [(pool.submit(_probe_go2_webrtc, ip), ip) for ip in candidates]
        http_targets = [("127.0.0.1", p) for p in (8080, 8081, 8082)] + [
            (ip, port)
            for ip in candidates
            if ip.endswith((".1", ".2", ".10", ".100", ".101", ".128", ".161", ".164"))
            for port in (8080, 18765)
        ]
        http_futs = [(pool.submit(_probe_http_gateway, ip, port), ip, port) for ip, port in http_targets]
        for fut, ip in go2_futs:
            try:
                if fut.result():
                    found.append(
                        {
                            "id": f"auto_go2_{ip.replace('.', '_')}",
                            "name": f"宇树 Go2 (WebRTC {ip})",
                            "driver": "unitree_go2_webrtc",
                            "category": "quadruped",
                            "source": "lan_scan",
                            "params": {"ip": ip},
                            "description": f"局域网协议握手验证通过 {ip}:9991",
                        }
                    )
            except Exception:
                pass
        for fut, ip, port in http_futs:
            try:
                info = fut.result()
                if info:
                    dev_name = str(info.get("name") or f"HTTP 机器人网关 ({ip}:{port})")
                    dev_cat = str(info.get("category") or "custom")
                    sim_tag = f" ({info['simulator']})" if info.get("simulator") else ""
                    found.append(
                        {
                            "id": f"auto_http_{ip.replace('.', '_')}_{port}",
                            "name": f"{dev_name}{sim_tag}",
                            "driver": "custom_http",
                            "category": dev_cat,
                            "source": "lan_scan",
                            "params": {"base_url": f"http://{ip}:{port}"},
                            "description": f"自动发现 {ip}:{port}",
                        }
                    )
            except Exception:
                pass
    return found


def scan_serial_ports_sync() -> list[dict[str, Any]]:
    """Detect local USB/serial ports (Linux /dev/ttyUSB*, /dev/ttyACM*, Windows COM*)."""
    devices: list[dict[str, Any]] = []
    try:
        import serial.tools.list_ports  # type: ignore

        for p in serial.tools.list_ports.comports():
            # 过滤 Linux 内核占位串口 /dev/ttyS0..ttyS31 (n/a)，只保留真实 USB/ACM/COM 串口
            if str(p.device).startswith("/dev/ttyS") or (p.hwid == "n/a" and p.description == "n/a"):
                continue
            devices.append(
                {
                    "id": f"serial_{p.device.replace('/', '_')}",
                    "name": f"串口设备 {p.device} ({p.description})",
                    "driver": "custom_http",
                    "category": "arm",
                    "source": "serial",
                    "params": {"serial_port": p.device, "baudrate": 115200},
                    "description": f"检测到本地串口 {p.device}，可用于串口机械臂/夹爪/灵巧手",
                }
            )
        return devices
    except Exception:
        pass

    # Fallback without pyserial on Linux
    if platform.system() != "Windows" and os.path.isdir("/dev"):
        for fname in sorted(os.listdir("/dev")):
            if fname.startswith(("ttyUSB", "ttyACM")):
                dev = f"/dev/{fname}"
                devices.append(
                    {
                        "id": f"serial_{fname}",
                        "name": f"串口设备 {dev}",
                        "driver": "custom_http",
                        "category": "arm",
                        "source": "serial",
                        "params": {"serial_port": dev, "baudrate": 115200},
                        "description": f"检测到 Linux 串口 {dev}",
                    }
                )
    return devices


def scan_ros2_topics_sync() -> dict[str, Any]:
    """Detect active ROS 2 topics if ROS 2 CLI is available in environment."""
    result: dict[str, Any] = {"available": False, "topics": [], "suggested_devices": []}
    try:
        out = subprocess.check_output(["ros2", "topic", "list", "-t"], text=True, timeout=2.5, stderr=subprocess.DEVNULL)
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        result["available"] = True
        result["topics"] = lines

        cmd_vel = next((ln.split()[0] for ln in lines if "Twist" in ln), None)
        odom = next((ln.split()[0] for ln in lines if "Odometry" in ln), None)
        image = next((ln.split()[0] for ln in lines if "sensor_msgs/msg/Image" in ln), None)
        scan = next((ln.split()[0] for ln in lines if "LaserScan" in ln), None)
        points = next((ln.split()[0] for ln in lines if "PointCloud2" in ln), None)
        joints = next((ln.split()[0] for ln in lines if "JointState" in ln), None)

        if any([cmd_vel, odom, image, scan, points, joints]):
            cat = "mobile_manipulator" if (cmd_vel and joints) else ("arm" if joints else "quadruped")
            result["suggested_devices"].append(
                {
                    "id": "auto_ros2_active",
                    "name": f"活跃 ROS 2 机器人 ({'移动+机械臂' if cat=='mobile_manipulator' else ('机械臂' if cat=='arm' else '移动底盘')})",
                    "driver": "ros2_universal",
                    "category": cat,
                    "source": "ros2_scan",
                    "params": {
                        "cmd_vel_topic": cmd_vel or "/cmd_vel",
                        "odom_topic": odom or "/odom",
                        "image_topic": image or "/camera/image_raw",
                        "scan_topic": scan or "/scan",
                        "points_topic": points or "/go2/lidar/points",
                        "joint_states_topic": joints or "/joint_states",
                    },
                    "description": f"自动发现 {len(lines)} 个活跃 ROS 2 话题（兼容 unitree_ros2 / Isaac Sim / Gazebo / MoveIt2）",
                }
            )
    except Exception:
        pass
    return result


def get_builtin_presets() -> list[dict[str, Any]]:
    """Always-available ready-to-click presets (including mock quadruped, arm, humanoid & Unitree G1/Go2 templates)."""
    default_iface = get_default_unitree_iface()
    return [
        {
            "id": "preset_mock_quadruped",
            "name": "模拟四足机器狗 (Mock Go2)",
            "driver": "mock_quadruped",
            "category": "quadruped",
            "source": "preset",
            "params": {},
            "description": "离线模拟四足机器狗（带虚拟摄像头标尺与雷达点云），适合无真机联调智能体",
        },
        {
            "id": "preset_mock_arm",
            "name": "模拟 6 轴机械臂 + 夹爪 (Mock Arm)",
            "driver": "mock_arm",
            "category": "arm",
            "source": "preset",
            "params": {},
            "description": "离线模拟 6 轴机械臂与夹爪（支持末端 XYZ 位姿、关节角、夹爪开合、腕部相机）",
        },
        {
            "id": "preset_mock_humanoid",
            "name": "模拟人形机器人 (Mock 宇树 G1)",
            "driver": "mock_humanoid",
            "category": "humanoid",
            "source": "preset",
            "params": {},
            "description": "离线模拟宇树 G1 人形机器人（移动底盘 + 上半身手臂 + 挥手/握手等动作）",
        },
        {
            "id": "preset_unitree_g1_sdk2",
            "name": "宇树 G1 人形机器人 (官方 SDK2/DDS)",
            "driver": "unitree_g1_sdk2",
            "category": "humanoid",
            "source": "preset",
            "params": {"iface": default_iface},
            "description": f"通过宇树官方 unitree_sdk2py CycloneDDS 连接 G1 人形机器人 (默认网卡: {default_iface})",
        },
        {
            "id": "preset_unitree_go2_sdk2",
            "name": "宇树 Go2 四足狗 (官方 SDK2/DDS)",
            "driver": "unitree_go2_sdk2",
            "category": "quadruped",
            "source": "preset",
            "params": {"iface": default_iface},
            "description": f"通过宇树官方 unitree_sdk2py CycloneDDS 网线直连 Go2 Pro/EDU (默认网卡: {default_iface})",
        },
    ]


async def run_full_scan() -> dict[str, Any]:
    local_ips = get_local_ipv4_list()
    lan_task = asyncio.to_thread(scan_lan_sync, local_ips)
    serial_task = asyncio.to_thread(scan_serial_ports_sync)
    ros2_task = asyncio.to_thread(scan_ros2_topics_sync)
    lan_found, serial_found, ros2_info = await asyncio.gather(lan_task, serial_task, ros2_task)

    return {
        "ok": True,
        "platform": platform.system(),
        "python": sys.version.split()[0],
        "local_ips": local_ips,
        "ros2_available": ros2_info["available"],
        "ros2_topic_count": len(ros2_info["topics"]),
        "ros2_topics": ros2_info["topics"][:40],
        "discovered": lan_found + ros2_info["suggested_devices"] + serial_found,
        "presets": get_builtin_presets(),
    }
