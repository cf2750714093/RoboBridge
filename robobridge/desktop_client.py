"""RoboBridge — Gemini-Inspired Light Minimalist Native Desktop Client (Cross-Platform Tkinter).

Palette inspired by Google Gemini / Antigravity Light UI:
  - Sidebar : #F0F4F9 (soft cool mist)
  - Canvas  : #FFFFFF (pure crisp white)
  - Surface : #F8FAFD (subtle elevated card)
  - Active  : #D3E3FD bg / #0B57D0 ink (Google Blue pill)
  - Hairline: #E8EAED
"""
from __future__ import annotations

import asyncio
import json
import platform
import queue
import shutil
import subprocess
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

import uvicorn

from robobridge.core.capabilities import DeviceProfile
from robobridge.core.registry import DRIVER_CATALOG, DeviceManager
from robobridge.core.scanner import get_local_ipv4_list, get_network_interfaces, run_full_scan
from robobridge.drivers import register_builtin_drivers
from robobridge.server.app import create_http_app
from robobridge.server.mcp_server import create_mcp_server

# --- Google Gemini / Antigravity Light Design Tokens ---
C_SIDEBAR = "#F0F4F9"
C_SIDEBAR_H = "#E3E9F2"
C_CANVAS = "#FFFFFF"
C_SURFACE = "#F8FAFD"
C_BORDER = "#E3E8EF"
C_DIVIDER = "#ECEFF3"

C_INK = "#1F1F1F"
C_SUB = "#5F6368"
C_MUTED = "#80868B"

C_BLUE = "#0B57D0"
C_BLUE_H = "#1A73E8"
C_BLUE_SOFT = "#D3E3FD"
C_BLUE_SOFT_H = "#C2D7FA"

C_GREEN = "#137333"
C_GREEN_SOFT = "#E6F4EA"

C_RED = "#C5221F"
C_RED_SOFT = "#FCE8E6"
C_RED_SOFT_H = "#FAD2CF"

FONT_UI = "Segoe UI" if platform.system() == "Windows" else "Noto Sans CJK SC"
FONT_MONO = "Consolas" if platform.system() == "Windows" else "DejaVu Sans Mono"

CAT_LABELS = {
    "quadruped": "四足",
    "humanoid": "人形",
    "arm": "机械臂",
    "mobile_manipulator": "复合",
    "wheeled": "轮式",
    "custom": "自定义",
}


def make_pill(
    parent: tk.Widget,
    text: str,
    command,
    bg: str = C_CANVAS,
    hover_bg: str = C_SIDEBAR_H,
    fg: str = C_INK,
    border: str | None = C_BORDER,
    padx: int = 14,
    pady: int = 7,
    font_size: int = 9,
    bold: bool = False,
    anchor: str = "center",
) -> tk.Label:
    lbl = tk.Label(
        parent,
        text=text,
        bg=bg,
        fg=fg,
        padx=padx,
        pady=pady,
        anchor=anchor,
        cursor="hand2",
        font=(FONT_UI, font_size, "bold" if bold else "normal"),
        highlightbackground=border if border else bg,
        highlightthickness=1 if border else 0,
    )
    lbl._bg = bg  # type: ignore[attr-defined]
    lbl._hover_bg = hover_bg  # type: ignore[attr-defined]
    lbl.bind("<Enter>", lambda _: lbl.config(bg=lbl._hover_bg))  # type: ignore[attr-defined]
    lbl.bind("<Leave>", lambda _: lbl.config(bg=lbl._bg))  # type: ignore[attr-defined]
    lbl.bind("<Button-1>", lambda _: command())
    return lbl


class GatewayThread(threading.Thread):
    def __init__(self, manager: DeviceManager, host: str = "0.0.0.0", rest_port: int = 18765, mcp_port: int = 18766) -> None:
        super().__init__(daemon=True)
        self.manager = manager
        self.host = host
        self.rest_port = rest_port
        self.mcp_port = mcp_port
        self.loop = asyncio.new_event_loop()
        self.ready = threading.Event()
        self._srv_http: uvicorn.Server | None = None
        self._srv_mcp: uvicorn.Server | None = None

    def run(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_until_complete(self._serve())

    async def _serve(self) -> None:
        http_app = create_http_app(self.manager, rest_port=self.rest_port, mcp_port=self.mcp_port)
        mcp_srv = create_mcp_server(self.manager)
        mcp_app = mcp_srv.streamable_http_app(streamable_http_path="/mcp", stateless_http=True, host=self.host)

        self._srv_http = uvicorn.Server(uvicorn.Config(http_app, host=self.host, port=self.rest_port, log_level="error"))
        self._srv_mcp = uvicorn.Server(uvicorn.Config(mcp_app, host=self.host, port=self.mcp_port, log_level="error"))

        try:
            await self.manager.switch_device(
                DeviceProfile(
                    id="preset_mock_quadruped",
                    name="模拟四足机器狗 (Mock Go2)",
                    driver="mock_quadruped",
                    category="quadruped",
                )
            )
        except Exception:
            pass
        self.ready.set()
        await asyncio.gather(self._srv_http.serve(), self._srv_mcp.serve())

    def submit(self, coro) -> Any:
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def shutdown(self) -> None:
        if self._srv_http:
            self._srv_http.should_exit = True
        if self._srv_mcp:
            self._srv_mcp.should_exit = True


class RoboBridgeDesktopApp:
    def __init__(self, rest_port: int = 18765, mcp_port: int = 18766) -> None:
        register_builtin_drivers()
        self.rest_port = rest_port
        self.mcp_port = mcp_port
        self.manager = DeviceManager()
        self.gateway = GatewayThread(self.manager, rest_port=rest_port, mcp_port=mcp_port)
        self.gateway.start()
        self.gateway.ready.wait(timeout=5.0)

        lan_ips = get_local_ipv4_list()
        self.local_ip_options: list[str] = []
        for idx, addr in enumerate(lan_ips):
            tag = "默认局域网 · 推荐" if idx == 0 else "其他网卡"
            self.local_ip_options.append(f"{addr}  ({tag})")
        self.local_ip_options.append("127.0.0.1  (仅本机智能体)")
        self.agent_tab = "mcp"  # "mcp" | "openapi" | "ws"
        self._ui_queue: queue.Queue = queue.Queue()
        self._closing = False

        self.manager.add_event_listener(lambda msg: self._post_ui(lambda m=msg: self._log(m)))

        self.root = tk.Tk()
        if platform.system() == "Windows":
            try:
                import ctypes
                ctypes.windll.shcore.SetProcessDpiAwareness(1)
            except Exception:
                pass
        self.root.title("RoboBridge")
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        win_w = min(1060, max(820, int(sw * 0.84)))
        win_h = min(660, max(540, int(sh * 0.80)))
        pos_x = max(16, (sw - win_w) // 2)
        pos_y = max(16, (sh - win_h) // 2)
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.root.minsize(740, 500)
        self.root.configure(bg=C_CANVAS)
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(700, lambda: self.root.attributes("-topmost", False))

        self._setup_ttk()
        self._build_ui()
        self._refresh_status()
        self._run_scan()
        self.root.after(50, self._drain_ui_queue)

    def _post_ui(self, fn) -> None:
        if not self._closing:
            self._ui_queue.put(fn)

    def _drain_ui_queue(self) -> None:
        if self._closing:
            return
        try:
            while True:
                fn = self._ui_queue.get_nowait()
                try:
                    fn()
                except Exception:
                    pass
        except queue.Empty:
            pass
        if not self._closing:
            self.root.after(50, self._drain_ui_queue)

    def _setup_ttk(self) -> None:
        style = ttk.Style()
        try:
            style.theme_use("clam")
        except Exception:
            pass
        style.configure(
            "Light.TCombobox",
            fieldbackground=C_CANVAS,
            background=C_CANVAS,
            foreground=C_INK,
            bordercolor=C_BORDER,
            arrowcolor=C_SUB,
            padding=4,
        )
        style.map("Light.TCombobox", fieldbackground=[("readonly", C_CANVAS)], foreground=[("readonly", C_INK)])

    def _build_ui(self) -> None:
        root_grid = tk.Frame(self.root, bg=C_CANVAS)
        root_grid.pack(fill="both", expand=True)
        root_grid.columnconfigure(0, weight=3, minsize=230)
        root_grid.columnconfigure(1, weight=7, minsize=480)
        root_grid.rowconfigure(0, weight=1)

        # ================= LEFT SIDEBAR (Gemini #F0F4F9) =================
        sidebar = tk.Frame(root_grid, bg=C_SIDEBAR, padx=14, pady=16)
        sidebar.grid(row=0, column=0, sticky="nsew")

        # Brand Row
        brand_row = tk.Frame(sidebar, bg=C_SIDEBAR)
        brand_row.pack(fill="x", pady=(0, 14))
        tk.Label(brand_row, text="✦  RoboBridge", bg=C_SIDEBAR, fg=C_INK, font=(FONT_UI, 12, "bold")).pack(side="left", padx=4)

        # Hero "+ 添加设备" White Pill (matching Gemini "+ 新建会话")
        make_pill(
            sidebar,
            "＋   添加自定义设备",
            self._open_add_dialog,
            bg=C_CANVAS,
            hover_bg=C_SURFACE,
            fg=C_INK,
            border=C_BORDER,
            padx=14,
            pady=9,
            font_size=10,
            bold=False,
            anchor="w",
        ).pack(fill="x", pady=(0, 8))

        # Clean Sidebar Action Row ("自动扫描设备", matching "自动化 / 插件")
        make_pill(
            sidebar,
            "⟳   自动扫描设备",
            self._run_scan,
            bg=C_SIDEBAR,
            hover_bg=C_SIDEBAR_H,
            fg=C_INK,
            border=None,
            padx=14,
            pady=7,
            font_size=10,
            bold=False,
            anchor="w",
        ).pack(fill="x", pady=(0, 6))

        self.scan_meta = tk.Label(sidebar, text="正在扫描局域网 / 串口 / ROS 2 ...", bg=C_SIDEBAR, fg=C_MUTED, anchor="w", padx=14, font=(FONT_UI, 8))
        self.scan_meta.pack(fill="x", pady=(0, 10))

        # Thin Divider
        tk.Frame(sidebar, bg=C_DIVIDER, height=1).pack(fill="x", pady=(0, 8))

        # Scrollable Sidebar Device List
        c_wrap = tk.Frame(sidebar, bg=C_SIDEBAR)
        c_wrap.pack(fill="both", expand=True)
        self.dev_canvas = tk.Canvas(c_wrap, bg=C_SIDEBAR, highlightthickness=0, bd=0)
        self.dev_scroll = tk.Scrollbar(c_wrap, orient="vertical", command=self.dev_canvas.yview)
        self.dev_inner = tk.Frame(self.dev_canvas, bg=C_SIDEBAR)
        self.dev_inner.bind("<Configure>", lambda _: self.dev_canvas.configure(scrollregion=self.dev_canvas.bbox("all")))
        self.dev_win = self.dev_canvas.create_window((0, 0), window=self.dev_inner, anchor="nw")
        self.dev_canvas.bind("<Configure>", lambda e: self.dev_canvas.itemconfig(self.dev_win, width=e.width))
        self.dev_canvas.configure(yscrollcommand=self.dev_scroll.set)
        self.dev_canvas.pack(side="left", fill="both", expand=True)
        self.dev_scroll.pack(side="right", fill="y")
        # 兼容 Windows & Linux 侧边栏鼠标滚轮
        self.dev_canvas.bind("<MouseWheel>", lambda e: self.dev_canvas.yview_scroll(int(-1 * (e.delta / 120)), "units"))
        self.dev_canvas.bind("<Button-4>", lambda _: self.dev_canvas.yview_scroll(-2, "units"))
        self.dev_canvas.bind("<Button-5>", lambda _: self.dev_canvas.yview_scroll(2, "units"))

        # ================= RIGHT MAIN CANVAS (Pure White) =================
        main = tk.Frame(root_grid, bg=C_CANVAS, padx=28, pady=22)
        main.grid(row=0, column=1, sticky="nsew")
        main.columnconfigure(0, weight=1)
        main.rowconfigure(3, weight=1)

        # Header Row: Active Device Title + Online Badge + E-STOP
        hdr = tk.Frame(main, bg=C_CANVAS)
        hdr.grid(row=0, column=0, sticky="ew", pady=(0, 18))

        title_col = tk.Frame(hdr, bg=C_CANVAS)
        title_col.pack(side="left", fill="x", expand=True)
        self.active_title = tk.Label(title_col, text="未连接设备", bg=C_CANVAS, fg=C_INK, font=(FONT_UI, 16, "bold"), anchor="w")
        self.active_title.pack(anchor="w")
        self.status_badge = tk.Label(title_col, text="● 正在初始化", bg=C_GREEN_SOFT, fg=C_GREEN, padx=8, pady=2, font=(FONT_UI, 8, "bold"))
        self.status_badge.pack(anchor="w", pady=(6, 0))

        make_pill(
            hdr,
            "急停  E-STOP",
            self._estop,
            bg=C_RED_SOFT,
            hover_bg=C_RED_SOFT_H,
            fg=C_RED,
            border=None,
            padx=16,
            pady=8,
            font_size=9,
            bold=True,
        ).pack(side="right", anchor="n")

        # 3 Clean Info Tiles (#F8FAFD, equal width + auto-wrapping on resize)
        tiles = tk.Frame(main, bg=C_CANVAS)
        tiles.grid(row=1, column=0, sticky="ew", pady=(0, 16))
        for i in range(3):
            tiles.columnconfigure(i, weight=1, uniform="tile")
        self.m_driver = self._tile(tiles, 0, "通信驱动", "--")
        self.m_caps = self._tile(tiles, 1, "开放能力", "--")
        self.m_layers = self._tile(tiles, 2, "接口层级", "L1 WS · L2 Async · L3 MCP")

        # Agent Connection Card
        agent_card = tk.Frame(main, bg=C_SURFACE, padx=18, pady=16, highlightbackground=C_BORDER, highlightthickness=1)
        agent_card.grid(row=2, column=0, sticky="ew", pady=(0, 16))

        a_hdr = tk.Frame(agent_card, bg=C_SURFACE)
        a_hdr.pack(fill="x", pady=(0, 10))
        tk.Label(a_hdr, text="接入智能体", bg=C_SURFACE, fg=C_INK, font=(FONT_UI, 11, "bold")).pack(side="left")
        tk.Label(a_hdr, text="   粘贴到智能体配置后即可直接对话控制", bg=C_SURFACE, fg=C_MUTED, font=(FONT_UI, 9)).pack(side="left")

        tab_row = tk.Frame(agent_card, bg=C_SURFACE)
        tab_row.pack(fill="x", pady=(0, 8))

        self.tab_btns: dict[str, tk.Label] = {}
        for key, label in (("mcp", "MCP 协议"), ("openapi", "OpenAPI 3.0"), ("ws", "L1 WebSocket")):
            btn = make_pill(
                tab_row,
                label,
                lambda k=key: self._set_tab(k),
                bg=C_BLUE_SOFT if key == "mcp" else C_SURFACE,
                hover_bg=C_BLUE_SOFT_H if key == "mcp" else C_SIDEBAR_H,
                fg=C_BLUE if key == "mcp" else C_SUB,
                border=None,
                padx=12,
                pady=5,
                font_size=9,
                bold=(key == "mcp"),
            )
            btn.pack(side="left", padx=(0, 4))
            self.tab_btns[key] = btn

        action_row = tk.Frame(agent_card, bg=C_SURFACE)
        action_row.pack(fill="x", pady=(0, 8))
        self.btn_copy = make_pill(
            action_row,
            "复制配置",
            self._copy_config,
            bg=C_BLUE,
            hover_bg=C_BLUE_H,
            fg="#FFFFFF",
            border=None,
            padx=14,
            pady=5,
            font_size=9,
            bold=True,
        )
        self.btn_copy.pack(side="right")
        tk.Label(action_row, text="对外 IP", bg=C_SURFACE, fg=C_MUTED, font=(FONT_UI, 9)).pack(side="left")
        self.ip_var = tk.StringVar(value=self.local_ip_options[0])
        cb_ip = ttk.Combobox(action_row, textvariable=self.ip_var, values=self.local_ip_options, state="readonly", width=26, style="Light.TCombobox")
        cb_ip.pack(side="left", fill="x", expand=True, padx=(6, 10))
        cb_ip.bind("<<ComboboxSelected>>", lambda _: self._render_code())

        self.code_box = tk.Text(
            agent_card,
            height=5,
            bg=C_CANVAS,
            fg=C_INK,
            relief="flat",
            highlightbackground=C_BORDER,
            highlightthickness=1,
            font=(FONT_MONO, 9),
            padx=12,
            pady=10,
            bd=0,
        )
        self.code_box.pack(fill="x")
        self._render_code()

        # Quiet Activity Log
        log_card = tk.Frame(main, bg=C_SURFACE, padx=16, pady=12, highlightbackground=C_BORDER, highlightthickness=1)
        log_card.grid(row=3, column=0, sticky="nsew")
        tk.Label(log_card, text="连接与调用记录", bg=C_SURFACE, fg=C_SUB, font=(FONT_UI, 9, "bold")).pack(anchor="w", pady=(0, 6))
        self.log_box = tk.Text(
            log_card,
            height=5,
            bg=C_SURFACE,
            fg=C_SUB,
            relief="flat",
            font=(FONT_MONO, 9),
            padx=2,
            pady=2,
            bd=0,
        )
        self.log_box.pack(fill="both", expand=True)

    def _tile(self, parent: tk.Frame, col: int, label: str, value: str) -> tk.Label:
        card = tk.Frame(parent, bg=C_SURFACE, padx=12, pady=10, highlightbackground=C_DIVIDER, highlightthickness=1)
        card.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 8, 0))
        lbl_k = tk.Label(card, text=label, bg=C_SURFACE, fg=C_MUTED, font=(FONT_UI, 8), anchor="w", justify="left")
        lbl_k.pack(fill="x", anchor="w")
        lbl_v = tk.Label(card, text=value, bg=C_SURFACE, fg=C_INK, font=(FONT_UI, 9, "bold"), anchor="w", justify="left")
        lbl_v.pack(fill="x", anchor="w", pady=(4, 0))

        last_wl = [0]

        def _resize(e):
            wl = max(70, e.width - 26)
            if abs(wl - last_wl[0]) >= 4:
                last_wl[0] = wl
                lbl_k.config(wraplength=wl)
                lbl_v.config(wraplength=wl)

        card.bind("<Configure>", _resize)
        return lbl_v

    def _log(self, msg: str) -> None:
        self.log_box.insert("1.0", f"{time.strftime('%H:%M:%S')}  {msg}\n")

    def _set_tab(self, tab: str) -> None:
        self.agent_tab = tab
        for k, btn in self.tab_btns.items():
            active = k == tab
            new_bg = C_BLUE_SOFT if active else C_SURFACE
            new_hover = C_BLUE_SOFT_H if active else C_SIDEBAR_H
            btn._bg = new_bg  # type: ignore[attr-defined]
            btn._hover_bg = new_hover  # type: ignore[attr-defined]
            btn.config(
                bg=new_bg,
                fg=C_BLUE if active else C_SUB,
                font=(FONT_UI, 9, "bold" if active else "normal"),
            )
        self._render_code()

    def _config_text(self) -> str:
        raw = (self.ip_var.get() or "127.0.0.1").strip()
        ip = raw.split()[0] if raw else "127.0.0.1"
        if self.agent_tab == "mcp":
            return json.dumps({"mcpServers": {"robobridge": {"url": f"http://{ip}:{self.mcp_port}/mcp"}}}, indent=2)
        if self.agent_tab == "openapi":
            return f"http://{ip}:{self.rest_port}/openapi.json"
        return f"ws://{ip}:{self.rest_port}/ws/stream?hz=20&image=1&points=1"

    def _render_code(self) -> None:
        self.code_box.configure(state="normal")
        self.code_box.delete("1.0", "end")
        self.code_box.insert("1.0", self._config_text())
        # 保持可选中、可手动 Ctrl+C，但阻止误编辑
        self.code_box.bind("<Key>", lambda e: None if (e.state & 0x4 and e.keysym.lower() in ("c", "a")) else "break")

    def _copy_config(self) -> None:
        text = self._config_text()
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.root.update_idletasks()
        except Exception:
            pass

        # 同步写入系统原生剪贴板（解决 Ubuntu Wayland / VMware 共享剪贴板不同步问题）
        def _sys_copy() -> None:
            try:
                if platform.system() == "Windows":
                    subprocess.run(["clip"], input=text.encode("utf-16le"), check=False)
                    return
                for cmd in (["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
                    if shutil.which(cmd[0]):
                        subprocess.run(cmd, input=text.encode("utf-8"), check=False)
                        return
                # Ubuntu GNOME 原生 GTK 剪贴板回退（直接同步 Wayland + VMware）
                if shutil.which("python3"):
                    code = (
                        "import sys, gi; gi.require_version('Gtk', '3.0'); "
                        "from gi.repository import Gtk, Gdk; "
                        "cb = Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD); "
                        "cb.set_text(sys.stdin.read(), -1); cb.store()"
                    )
                    subprocess.run(["python3", "-c", code], input=text.encode("utf-8"), check=False, timeout=2.0)
            except Exception:
                pass

        threading.Thread(target=_sys_copy, daemon=True).start()
        self.code_box.tag_add("sel", "1.0", "end")
        self.btn_copy.config(text="✓ 已复制")
        self.root.after(1400, lambda: self.btn_copy.config(text="复制配置"))
        self._log(f"已复制 {self.agent_tab.upper()} 接入配置")

    def _run_scan(self) -> None:
        self.scan_meta.config(text="正在扫描局域网 / USB 串口 / ROS 2 ...")
        fut = self.gateway.submit(run_full_scan())
        fut.add_done_callback(lambda f: self._post_ui(lambda: self._on_scan_done(f)))

    def _on_scan_done(self, fut) -> None:
        try:
            res = fut.result()
        except Exception as exc:
            self._log(f"扫描异常: {exc}")
            return

        disc = res.get("discovered") or []
        customs = [d.to_dict() for d in self.manager.custom_devices]
        presets = res.get("presets") or []
        active_id = (self.manager.status_summary().get("active_device") or {}).get("id")

        ros_s = f"ROS 2 ({res.get('ros2_topic_count', 0)})" if res.get("ros2_available") else "无 ROS 2"
        self.scan_meta.config(text=f"在线 {len(disc)}  ·  自定义 {len(customs)}  ·  {ros_s}")

        for w in self.dev_inner.winfo_children():
            w.destroy()

        for sec_title, items in (("在线发现", disc), ("我的设备", customs), ("内置预设", presets)):
            if not items:
                continue
            tk.Label(self.dev_inner, text=sec_title, bg=C_SIDEBAR, fg=C_MUTED, padx=12, font=(FONT_UI, 8, "bold")).pack(anchor="w", pady=(8, 4))
            for d in items:
                self._add_sidebar_item(d, is_active=(d.get("id") == active_id))

    def _add_sidebar_item(self, d: dict[str, Any], is_active: bool) -> None:
        bg = C_BLUE_SOFT if is_active else C_SIDEBAR
        fg = C_BLUE if is_active else C_INK

        row = tk.Frame(self.dev_inner, bg=bg, padx=12, pady=8, cursor="hand2")
        row.pack(fill="x", pady=1)

        top = tk.Frame(row, bg=bg)
        top.pack(fill="x")
        lbl_name = tk.Label(top, text=d["name"], bg=bg, fg=fg, font=(FONT_UI, 9, "bold" if is_active else "normal"), anchor="w")
        lbl_name.pack(side="left", fill="x", expand=True)

        cat = CAT_LABELS.get(d.get("category", "custom"), "设备")
        lbl_cat = tk.Label(top, text=cat, bg=bg, fg=C_BLUE if is_active else C_MUTED, font=(FONT_UI, 8))
        lbl_cat.pack(side="right")

        sub = tk.Frame(row, bg=bg)
        sub.pack(fill="x", pady=(2, 0))
        lbl_drv = tk.Label(sub, text=d["driver"], bg=bg, fg=C_BLUE if is_active else C_MUTED, font=(FONT_MONO, 8), anchor="w")
        lbl_drv.pack(side="left")

        if d.get("custom"):
            del_btn = tk.Label(sub, text="删除", bg=bg, fg=C_RED, font=(FONT_UI, 8), cursor="hand2")
            del_btn.pack(side="right")
            del_btn.bind("<Button-1>", lambda _, did=d["id"], dn=d["name"]: self._del_custom(did, dn))

        def _hover(on: bool):
            if is_active:
                return
            c = C_SIDEBAR_H if on else C_SIDEBAR
            for w in (row, top, sub, lbl_name, lbl_cat, lbl_drv):
                w.config(bg=c)

        for w in (row, top, sub, lbl_name, lbl_cat, lbl_drv):
            w.bind("<Enter>", lambda _: _hover(True))
            w.bind("<Leave>", lambda _: _hover(False))
            w.bind("<Button-1>", lambda _, dev=d: self._switch_to(dev))

    def _switch_to(self, d: dict[str, Any]) -> None:
        prof = DeviceProfile(
            id=d["id"], name=d["name"], driver=d["driver"],
            category=d.get("category", "custom"), params=d.get("params", {}),
            description=d.get("description", ""), custom=bool(d.get("custom", False)),
        )
        self._log(f"切换驱动 → {prof.name}")
        fut = self.gateway.submit(self.manager.switch_device(prof))

        def _done(f):
            try:
                f.result()
                self._post_ui(lambda: (self._refresh_status(), self._run_scan()))
            except Exception as exc:
                self._post_ui(lambda e=exc: (self._log(f"连接失败: {e}"), messagebox.showerror("连接失败", str(e))))

        fut.add_done_callback(_done)

    def _del_custom(self, dev_id: str, name: str) -> None:
        self.manager.remove_custom_device(dev_id)
        self._log(f"已删除自定义设备 {name}")
        self._run_scan()

    def _refresh_status(self) -> None:
        st = self.manager.status_summary()
        dev = st.get("active_device") or {}
        online = bool(st.get("connected"))
        self.active_title.config(text=dev.get("name", "未连接设备"))
        self.status_badge.config(
            text="● 已连接 · 等待智能体指令" if online else "○ 未连接",
            bg=C_GREEN_SOFT if online else C_SIDEBAR,
            fg=C_GREEN if online else C_MUTED,
        )
        self.m_driver.config(text=st.get("driver") or "--")
        cap_cn = {"perception": "视觉", "locomotion": "移动", "manipulation": "机械臂", "gestures": "动作"}
        caps = st.get("capabilities") or []
        self.m_caps.config(text=" · ".join(cap_cn.get(c, c) for c in caps) or "--")

    def _estop(self) -> None:
        async def _op():
            await self.manager.cancel_active_task()
            return await self.manager.require_driver().stop()

        self.gateway.submit(_op())
        self._log("已触发全局急停 E-STOP")

    def _open_add_dialog(self) -> None:
        win = tk.Toplevel(self.root)
        win.title("添加自定义设备")
        win.geometry("460x520")
        win.minsize(420, 420)
        win.configure(bg=C_CANVAS)
        win.transient(self.root)

        wrap = tk.Frame(win, bg=C_CANVAS, padx=24, pady=20)
        wrap.pack(fill="both", expand=True)

        tk.Label(wrap, text="添加自定义设备", bg=C_CANVAS, fg=C_INK, font=(FONT_UI, 13, "bold")).pack(anchor="w", pady=(0, 14))

        tk.Label(wrap, text="设备名称", bg=C_CANVAS, fg=C_SUB, font=(FONT_UI, 9)).pack(anchor="w")
        e_name = tk.Entry(wrap, bg=C_SURFACE, fg=C_INK, insertbackground=C_INK, relief="flat", highlightbackground=C_BORDER, highlightthickness=1, font=(FONT_UI, 10))
        e_name.pack(fill="x", ipady=6, pady=(4, 12))

        tk.Label(wrap, text="通信驱动协议", bg=C_CANVAS, fg=C_SUB, font=(FONT_UI, 9)).pack(anchor="w")
        drv_items = [f"{c['label']}  [{c['driver']}]" for c in DRIVER_CATALOG]
        label_to_driver = {f"{c['label']}  [{c['driver']}]": c["driver"] for c in DRIVER_CATALOG}
        v_drv = tk.StringVar(value=drv_items[0])
        cb = ttk.Combobox(wrap, textvariable=v_drv, values=drv_items, state="readonly", style="Light.TCombobox")
        cb.pack(fill="x", pady=(4, 10))

        fields_box = tk.Frame(wrap, bg=C_CANVAS)
        fields_box.pack(fill="both", expand=True)
        entries: dict[str, tk.Entry] = {}

        def _selected_driver() -> str:
            return label_to_driver.get(v_drv.get(), DRIVER_CATALOG[0]["driver"])

        def _render_fields(*_):
            for w in fields_box.winfo_children():
                w.destroy()
            entries.clear()
            drv = _selected_driver()
            meta = next((c for c in DRIVER_CATALOG if c["driver"] == drv), {"fields": []})
            for f in meta.get("fields", []):
                tk.Label(fields_box, text=f["label"], bg=C_CANVAS, fg=C_MUTED, font=(FONT_UI, 8)).pack(anchor="w", pady=(4, 2))
                if f["key"] == "iface":
                    row_nic = tk.Frame(fields_box, bg=C_CANVAS)
                    row_nic.pack(fill="x")
                    v_nic = tk.StringVar()
                    cb_nic = ttk.Combobox(row_nic, textvariable=v_nic, style="Light.TCombobox", font=(FONT_MONO, 9))
                    cb_nic.pack(side="left", fill="x", expand=True, padx=(0, 6))

                    def _scan_nics(combo=cb_nic, var=v_nic, fallback=str(f.get("default", "eth0"))):
                        nics = get_network_interfaces()
                        opts = [
                            f"{n['name']}  ({n['ip']} · {n['state']})" if n["ip"] else f"{n['name']}  ({n['state']})"
                            for n in nics
                        ]
                        if not opts:
                            opts = [fallback]
                        combo["values"] = opts
                        if not var.get().strip() or var.get() not in opts:
                            var.set(opts[0])

                    make_pill(
                        row_nic,
                        "扫描网卡",
                        _scan_nics,
                        bg=C_SURFACE,
                        hover_bg=C_SIDEBAR_H,
                        fg=C_INK,
                        border=C_BORDER,
                        padx=10,
                        pady=4,
                        font_size=8,
                    ).pack(side="right")
                    _scan_nics()
                    entries[f["key"]] = cb_nic
                else:
                    ent = tk.Entry(fields_box, bg=C_SURFACE, fg=C_INK, insertbackground=C_INK, relief="flat", highlightbackground=C_BORDER, highlightthickness=1, font=(FONT_MONO, 9))
                    ent.insert(0, str(f.get("default", "")))
                    ent.pack(fill="x", ipady=5)
                    entries[f["key"]] = ent

        cb.bind("<<ComboboxSelected>>", _render_fields)
        _render_fields()

        def _save():
            name = e_name.get().strip()
            if not name:
                messagebox.showwarning("提示", "请先填写设备名称", parent=win)
                return
            drv = _selected_driver()
            meta = next((c for c in DRIVER_CATALOG if c["driver"] == drv), {"category": "custom"})
            params: dict[str, str] = {}
            for k, ent in entries.items():
                val = ent.get().strip()
                if not val:
                    continue
                if k == "iface":
                    val = val.split()[0]
                params[k] = val
            prof = DeviceProfile(
                id=f"custom_{int(time.time()*1000)}",
                name=name,
                driver=drv,
                category=meta.get("category", "custom"),
                params=params,
                description="用户自定义设备",
                custom=True,
            )
            self.manager.add_custom_device(prof)
            win.destroy()
            self._log(f"已添加自定义设备 {name}")
            self._run_scan()

        make_pill(wrap, "保存并加入列表", _save, bg=C_BLUE, hover_bg=C_BLUE_H, fg="#FFFFFF", border=None, pady=8, font_size=10, bold=True).pack(fill="x", pady=(12, 0))

        # On Linux/XWayland, grab_set must happen AFTER the dialog is mapped/viewable
        def _safe_grab():
            try:
                win.wait_visibility()
                win.grab_set()
                e_name.focus_set()
            except Exception:
                pass

        win.after(20, _safe_grab)

    def _on_close(self) -> None:
        self._closing = True
        self.gateway.shutdown()
        self.root.destroy()

    def run(self) -> None:
        self.root.mainloop()


def main() -> None:
    RoboBridgeDesktopApp().run()


if __name__ == "__main__":
    main()
