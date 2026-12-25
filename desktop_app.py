#!/usr/bin/env python3
"""Native Windows desktop GUI matching the reference ADB Proxy Manager layout
with dark-synced Windows title bar (minimize/maximize/close) and SocksDroid backend.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import ctypes
from datetime import datetime
from pathlib import Path
import queue
import sys
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from socksdroid_core import (
    DeviceInfo,
    ProxyConfig,
    StepLog,
    check_device_ip,
    check_proxy_from_pc,
    configure_device,
    connect_adb_device,
    device_app_action,
    list_adb_devices,
    parse_proxy_lines,
    parse_proxy_string,
    read_device_xmls,
)

if sys.platform == "win32":
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass

# Dark charcoal-slate palette matching dark Windows title bar
BG = "#141820"
PANEL = "#1b212c"
SURFACE = "#252d3b"
SURFACE_HOVER = "#303a4d"
INPUT_BG = "#0f131a"
BORDER = "#334155"
TEXT = "#f1f5f9"
MUTED = "#94a3b8"
PRIMARY = "#3b82f6"
PRIMARY_ACTIVE = "#2563eb"
OK = "#22c55e"
OK_BG = "#12261e"
WARN = "#f59e0b"
WARN_BG = "#2a2113"
ERR = "#ef4444"
ERR_BG = "#2c171b"
INFO = "#60a5fa"

TITLEBAR_BGR = 0x00241C18  # #181c24 in BGR for Win11 DWMWA_CAPTION_COLOR


def apply_dark_titlebar(win: tk.Tk | tk.Toplevel) -> None:
    """Sync Windows native title bar (minimize/maximize/close) with the dark theme."""
    if sys.platform != "win32":
        return
    try:
        win.update_idletasks()
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()

        dark_val = ctypes.c_int(1)
        # 20 = DWMWA_USE_IMMERSIVE_DARK_MODE (Win10 2004+ / Win11)
        res = dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(dark_val), 4)
        if res != 0:
            # 19 = older Win10 1809-1909 builds
            dwmapi.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(dark_val), 4)

        # 35 = DWMWA_CAPTION_COLOR (Win11+)
        cap_color = ctypes.c_int(TITLEBAR_BGR)
        dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(cap_color), 4)

        # 36 = DWMWA_TEXT_COLOR (Win11+)
        txt_color = ctypes.c_int(0x00F9F5F1)  # #f1f5f9 in BGR
        dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(txt_color), 4)

        # Force immediate non-client frame repaint
        SWP_FLAGS = 0x0001 | 0x0002 | 0x0004 | 0x0020  # NOSIZE|NOMOVE|NOZORDER|FRAMECHANGED
        user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, SWP_FLAGS)
    except Exception:
        pass


def _now_ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


def _configure_styles(root: tk.Tk) -> None:
    style = ttk.Style(root)
    style.theme_use("clam")

    style.configure(".", background=BG, foreground=TEXT, font=("Segoe UI", 9))
    style.configure("TFrame", background=BG)
    style.configure("Panel.TFrame", background=PANEL)
    style.configure("Surface.TFrame", background=SURFACE)

    style.configure("TLabel", background=PANEL, foreground=TEXT, font=("Segoe UI", 9))
    style.configure("Bg.TLabel", background=BG, foreground=TEXT, font=("Segoe UI", 9))
    style.configure("HeaderInfo.TLabel", background=PANEL, foreground=INFO, font=("Segoe UI", 10, "bold"))
    style.configure("Muted.TLabel", background=PANEL, foreground=MUTED, font=("Segoe UI", 8))
    style.configure("BgMuted.TLabel", background=BG, foreground=MUTED, font=("Segoe UI", 8))
    style.configure("AuthOff.TLabel", background=SURFACE, foreground=MUTED, font=("Consolas", 9, "bold"))
    style.configure("AuthOn.TLabel", background="#14532d", foreground="#86efac", font=("Consolas", 9, "bold"))

    style.configure(
        "TLabelframe",
        background=PANEL,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        relief="groove",
    )
    style.configure(
        "TLabelframe.Label",
        background=PANEL,
        foreground=TEXT,
        font=("Segoe UI", 9, "bold"),
    )
    style.configure(
        "Bg.TLabelframe",
        background=BG,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        relief="groove",
    )
    style.configure(
        "Bg.TLabelframe.Label",
        background=BG,
        foreground=TEXT,
        font=("Segoe UI", 9, "bold"),
    )

    style.configure(
        "TEntry",
        fieldbackground=INPUT_BG,
        foreground=TEXT,
        insertcolor=TEXT,
        bordercolor=BORDER,
        lightcolor=BORDER,
        darkcolor=BORDER,
        padding=4,
    )
    style.map("TEntry", bordercolor=[("focus", PRIMARY)])

    style.configure(
        "TSpinbox",
        fieldbackground=INPUT_BG,
        background=SURFACE,
        foreground=TEXT,
        arrowcolor=TEXT,
        bordercolor=BORDER,
        padding=3,
    )

    style.configure(
        "TCombobox",
        fieldbackground=INPUT_BG,
        background=SURFACE,
        foreground=TEXT,
        arrowcolor=TEXT,
        bordercolor=BORDER,
        padding=3,
    )
    style.map(
        "TCombobox",
        fieldbackground=[("readonly", INPUT_BG)],
        foreground=[("readonly", TEXT)],
        selectbackground=[("readonly", INPUT_BG)],
        selectforeground=[("readonly", TEXT)],
    )

    style.configure("TCheckbutton", background=PANEL, foreground=TEXT, font=("Segoe UI", 9))
    style.map("TCheckbutton", background=[("active", PANEL)], foreground=[("active", TEXT)])

    style.configure(
        "Toolbar.TButton",
        background=SURFACE,
        foreground=TEXT,
        bordercolor=BORDER,
        borderwidth=1,
        font=("Segoe UI", 9),
        padding=(10, 5),
    )
    style.map(
        "Toolbar.TButton",
        background=[("active", SURFACE_HOVER), ("disabled", "#1a202c")],
        foreground=[("disabled", "#64748b")],
    )

    style.configure(
        "Primary.TButton",
        background=PRIMARY,
        foreground="#ffffff",
        bordercolor=PRIMARY,
        borderwidth=1,
        font=("Segoe UI", 9, "bold"),
        padding=(12, 5),
    )
    style.map(
        "Primary.TButton",
        background=[("active", PRIMARY_ACTIVE), ("disabled", "#334155")],
        foreground=[("disabled", MUTED)],
    )

    style.configure(
        "Danger.TButton",
        background="#3a1c22",
        foreground="#fca5a5",
        bordercolor="#7f1d1d",
        borderwidth=1,
        font=("Segoe UI", 9),
        padding=(10, 5),
    )
    style.map(
        "Danger.TButton",
        background=[("active", "#5b212a"), ("disabled", "#1a202c")],
        foreground=[("disabled", "#64748b")],
    )

    style.configure(
        "Treeview",
        background=INPUT_BG,
        fieldbackground=INPUT_BG,
        foreground=TEXT,
        bordercolor=BORDER,
        rowheight=28,
        font=("Segoe UI", 9),
    )
    style.configure(
        "Treeview.Heading",
        background=SURFACE,
        foreground=TEXT,
        font=("Segoe UI", 9, "bold"),
        bordercolor=BORDER,
        relief="flat",
        padding=(6, 5),
    )
    style.map("Treeview.Heading", background=[("active", SURFACE_HOVER)])
    style.map("Treeview", background=[("selected", "#1d4ed8")], foreground=[("selected", "#ffffff")])

    style.configure("TNotebook", background=PANEL, borderwidth=0)
    style.configure("TNotebook.Tab", background=SURFACE, foreground=MUTED, padding=(12, 5), font=("Segoe UI", 9, "bold"))
    style.map("TNotebook.Tab", background=[("selected", PRIMARY)], foreground=[("selected", "#ffffff")])

    style.configure("Vertical.TScrollbar", background=SURFACE, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)
    style.configure("Horizontal.TScrollbar", background=SURFACE, troughcolor=BG, bordercolor=BG, arrowcolor=MUTED)


def _center_over_parent(dialog: tk.Toplevel, parent: tk.Misc, min_w: int = 0, min_h: int = 0) -> None:
    dialog.update_idletasks()
    parent.update_idletasks()

    screen_w = dialog.winfo_screenwidth()
    screen_h = dialog.winfo_screenheight()
    max_w = max(320, screen_w - 60)
    max_h = max(320, screen_h - 90)

    req_w = dialog.winfo_reqwidth() + 24
    req_h = dialog.winfo_reqheight() + 24
    width = min(max_w, max(min_w, req_w))
    height = min(max_h, max(min_h, req_h))

    px = parent.winfo_rootx()
    py = parent.winfo_rooty()
    pw = parent.winfo_width()
    ph = parent.winfo_height()
    x = max(20, min(screen_w - width - 20, px + (pw - width) // 2))
    y = max(20, min(screen_h - height - 50, py + (ph - height) // 2))
    dialog.geometry(f"{width}x{height}+{x}+{y}")


class ConfigProxyDialog(tk.Toplevel):
    """Modal dialog mirroring the reference 'Cấu hình Proxy' popup with DPI-safe sizing & scrolling."""

    def __init__(self, parent: tk.Misc, device_count: int, on_apply):
        super().__init__(parent)
        self.withdraw()
        self.title("Cấu hình Proxy (SocksDroid)")
        self.configure(bg=PANEL)
        self.resizable(True, True)
        self.minsize(520, 420)
        self.transient(parent)
        self.grab_set()
        self._on_apply = on_apply

        self.var_profile = tk.StringVar(value="Proxy_PC")
        self.var_proto = tk.StringVar(value="socks5")
        self.var_quick = tk.StringVar()
        self.var_host = tk.StringVar()
        self.var_port = tk.StringVar()
        self.var_user = tk.StringVar()
        self.var_pass = tk.StringVar()
        self.var_show_pw = tk.BooleanVar(value=False)
        self.var_auth_status = tk.StringVar(value="auth_userpw: false")

        self.var_dns = tk.StringVar(value="8.8.8.8")
        self.var_dns_port = tk.StringVar(value="53")
        self.var_udp_gw = tk.StringVar(value="127.0.0.1:7300")
        self.var_udp = tk.BooleanVar(value=True)
        self.var_ipv6 = tk.BooleanVar(value=False)
        self.var_auto_connect = tk.BooleanVar(value=True)
        self.var_verify_ip = tk.BooleanVar(value=True)

        # Scrollable content area + pinned footer
        container = ttk.Frame(self, style="Panel.TFrame")
        container.pack(fill="both", expand=True)

        self._canvas = tk.Canvas(
            container,
            bg=PANEL,
            highlightthickness=0,
            bd=0,
        )
        self._vscroll = ttk.Scrollbar(container, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._vscroll.set)

        self._vscroll.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)

        body = ttk.Frame(self._canvas, style="Panel.TFrame", padding=(16, 14, 16, 10))
        self._body = body
        self._canvas_win = self._canvas.create_window((0, 0), window=body, anchor="nw")

        def _sync_scrollregion(_event=None) -> None:
            self._canvas.configure(scrollregion=self._canvas.bbox("all"))

        def _sync_body_width(event) -> None:
            self._canvas.itemconfigure(self._canvas_win, width=event.width)

        body.bind("<Configure>", _sync_scrollregion)
        self._canvas.bind("<Configure>", _sync_body_width)

        def _on_mousewheel(event) -> None:
            if not self._canvas.winfo_exists():
                return
            bbox = self._canvas.bbox("all")
            if not bbox:
                return
            content_h = bbox[3] - bbox[1]
            view_h = self._canvas.winfo_height()
            if content_h > view_h:
                step = int(-1 * (event.delta / 120)) if event.delta else 0
                if step == 0:
                    step = -1 if event.delta > 0 else 1
                self._canvas.yview_scroll(step, "units")

        self.bind("<MouseWheel>", _on_mousewheel)
        self.bind("<Escape>", lambda _e: self.destroy())

        # Header
        ttk.Label(body, text=f"Áp dụng cho {device_count} thiết bị đã chọn", style="HeaderInfo.TLabel").pack(anchor="w", pady=(0, 8))

        top_row = ttk.Frame(body, style="Panel.TFrame")
        top_row.pack(fill="x", pady=(0, 8))
        ttk.Label(top_row, text="Giao thức:").pack(side="left", padx=(0, 6))
        ttk.Combobox(top_row, textvariable=self.var_proto, values=("socks5",), state="readonly", width=10).pack(side="left", padx=(0, 16))
        ttk.Label(top_row, text="Profile Name:").pack(side="left", padx=(0, 6))
        ttk.Entry(top_row, textvariable=self.var_profile, width=18).pack(side="left", fill="x", expand=True)

        # Quick paste box
        qp_box = ttk.LabelFrame(body, text="Nhập nhanh (ip(host):port:username:password)", padding=9)
        qp_box.pack(fill="x", pady=(0, 8))
        qp_row = ttk.Frame(qp_box, style="Panel.TFrame")
        qp_row.pack(fill="x")
        qp_entry = ttk.Entry(qp_row, textvariable=self.var_quick)
        qp_entry.pack(side="left", fill="x", expand=True, padx=(0, 6))
        qp_entry.bind("<Return>", lambda _e: self._parse_quick())
        ttk.Button(qp_row, text="Dán", style="Toolbar.TButton", width=6, command=self._paste_clipboard).pack(side="left", padx=(0, 4))
        ttk.Button(qp_row, text="Xóa", style="Toolbar.TButton", width=6, command=self._clear_fields).pack(side="left")
        ttk.Label(
            qp_box,
            text="Hỗ trợ: ip:port, ip:port:user:pass hoặc socks5://user:pass@ip:port",
            style="Muted.TLabel",
            wraplength=520,
        ).pack(anchor="w", pady=(4, 0))

        # Individual fields box
        fields = ttk.LabelFrame(body, text="Thông tin từng mục", padding=9)
        fields.pack(fill="x", pady=(0, 8))
        fields.columnconfigure(0, weight=0)
        fields.columnconfigure(1, weight=1)
        fields.columnconfigure(2, weight=0)

        ttk.Label(fields, text="Host / IP:").grid(row=0, column=0, sticky="w", padx=(0, 10), pady=3)
        ttk.Entry(fields, textvariable=self.var_host).grid(row=0, column=1, columnspan=2, sticky="ew", pady=3)

        ttk.Label(fields, text="Port:").grid(row=1, column=0, sticky="w", padx=(0, 10), pady=3)
        ttk.Entry(fields, textvariable=self.var_port, width=14).grid(row=1, column=1, sticky="w", pady=3)
        self.lbl_auth = ttk.Label(fields, textvariable=self.var_auth_status, style="AuthOff.TLabel", padding=(8, 2))
        self.lbl_auth.grid(row=1, column=2, sticky="e", pady=3)

        ttk.Label(fields, text="Username:").grid(row=2, column=0, sticky="w", padx=(0, 10), pady=3)
        ttk.Entry(fields, textvariable=self.var_user).grid(row=2, column=1, columnspan=2, sticky="ew", pady=3)

        ttk.Label(fields, text="Password:").grid(row=3, column=0, sticky="w", padx=(0, 10), pady=3)
        self.pw_entry = ttk.Entry(fields, textvariable=self.var_pass, show="*")
        self.pw_entry.grid(row=3, column=1, sticky="ew", pady=3, padx=(0, 8))
        ttk.Checkbutton(fields, text="Hiện", variable=self.var_show_pw, command=self._toggle_pw).grid(row=3, column=2, sticky="e")

        # SocksDroid options (compact 2x2 checkbox grid)
        opts = ttk.LabelFrame(body, text="Tùy chọn SocksDroid", padding=9)
        opts.pack(fill="x", pady=(0, 4))

        dns_row = ttk.Frame(opts, style="Panel.TFrame")
        dns_row.pack(fill="x", pady=(0, 6))
        ttk.Label(dns_row, text="DNS:").pack(side="left", padx=(0, 4))
        ttk.Entry(dns_row, textvariable=self.var_dns, width=13).pack(side="left", padx=(0, 10))
        ttk.Label(dns_row, text="Port:").pack(side="left", padx=(0, 4))
        ttk.Entry(dns_row, textvariable=self.var_dns_port, width=6).pack(side="left", padx=(0, 10))
        ttk.Label(dns_row, text="UDP GW:").pack(side="left", padx=(0, 4))
        ttk.Entry(dns_row, textvariable=self.var_udp_gw, width=14).pack(side="left", fill="x", expand=True)

        chk_grid = ttk.Frame(opts, style="Panel.TFrame")
        chk_grid.pack(fill="x")
        chk_grid.columnconfigure(0, weight=1)
        chk_grid.columnconfigure(1, weight=1)
        ttk.Checkbutton(chk_grid, text="Bật UDP (dành cho SOCKS5)", variable=self.var_udp).grid(row=0, column=0, sticky="w", pady=2, padx=(0, 8))
        ttk.Checkbutton(chk_grid, text="Tự động kết nối (Auto Connect)", variable=self.var_auto_connect).grid(row=0, column=1, sticky="w", pady=2)
        ttk.Checkbutton(chk_grid, text="Bật IPv6 proxy", variable=self.var_ipv6).grid(row=1, column=0, sticky="w", pady=2, padx=(0, 8))
        ttk.Checkbutton(chk_grid, text="Xác minh IP đầu ra sau khi áp dụng", variable=self.var_verify_ip).grid(row=1, column=1, sticky="w", pady=2)

        # Pinned footer outside canvas (always visible)
        footer = ttk.Frame(self, style="Panel.TFrame", padding=(16, 8, 16, 12))
        self._footer = footer
        footer.pack(fill="x", side="bottom")
        ttk.Separator(footer, orient="horizontal").pack(fill="x", pady=(0, 8))
        btn_row = ttk.Frame(footer, style="Panel.TFrame")
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Hủy", style="Toolbar.TButton", width=10, command=self.destroy).pack(side="right")
        ttk.Button(btn_row, text="Áp dụng & Bật Proxy", style="Primary.TButton", command=self._submit).pack(side="right", padx=(0, 8))

        self.var_user.trace_add("write", lambda *_a: self._update_auth())
        self.var_pass.trace_add("write", lambda *_a: self._update_auth())
        self.var_quick.trace_add("write", lambda *_a: self._try_auto_parse())

        # Compute exact required height from body + footer (DPI-aware) and clamp to screen
        self.update_idletasks()
        needed_w = max(580, body.winfo_reqwidth() + 36)
        needed_h = body.winfo_reqheight() + footer.winfo_reqheight() + 36
        _center_over_parent(self, parent, min_w=needed_w, min_h=needed_h)
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

        apply_dark_titlebar(self)
        self.deiconify()
        qp_entry.focus_set()

    def _toggle_pw(self) -> None:
        self.pw_entry.configure(show="" if self.var_show_pw.get() else "*")

    def _update_auth(self) -> None:
        has_auth = bool(self.var_user.get().strip() or self.var_pass.get().strip())
        self.var_auth_status.set(f"auth_userpw: {'true' if has_auth else 'false'}")
        self.lbl_auth.configure(style="AuthOn.TLabel" if has_auth else "AuthOff.TLabel")

    def _paste_clipboard(self) -> None:
        try:
            clip = self.clipboard_get().strip()
        except tk.TclError:
            return
        if clip:
            self.var_quick.set(clip)
            self._parse_quick(show_error=True)

    def _clear_fields(self) -> None:
        self.var_quick.set("")
        self.var_host.set("")
        self.var_port.set("")
        self.var_user.set("")
        self.var_pass.set("")

    def _try_auto_parse(self) -> None:
        raw = self.var_quick.get().strip()
        if not raw or (":" not in raw and "@" not in raw):
            return
        try:
            p = parse_proxy_string(raw)
        except ValueError:
            return
        self.var_host.set(p["server_ip"])
        self.var_port.set(str(p["server_port"]))
        self.var_user.set(p["username"])
        self.var_pass.set(p["password"])

    def _parse_quick(self, show_error: bool = True) -> None:
        raw = self.var_quick.get().strip()
        if not raw:
            return
        try:
            p = parse_proxy_string(raw)
        except ValueError as exc:
            if show_error:
                messagebox.showerror("Định dạng không hợp lệ", str(exc), parent=self)
            return
        self.var_host.set(p["server_ip"])
        self.var_port.set(str(p["server_port"]))
        self.var_user.set(p["username"])
        self.var_pass.set(p["password"])

    def _submit(self) -> None:
        try:
            port = int(self.var_port.get().strip())
        except ValueError:
            messagebox.showerror("Lỗi", "Port phải là số nguyên từ 1 đến 65535.", parent=self)
            return
        try:
            dns_port = int(self.var_dns_port.get().strip() or 53)
        except ValueError:
            messagebox.showerror("Lỗi", "DNS Port phải là số nguyên từ 1 đến 65535.", parent=self)
            return

        cfg = ProxyConfig(
            profile_name=self.var_profile.get().strip() or "Proxy_PC",
            server_ip=self.var_host.get().strip(),
            server_port=port,
            username=self.var_user.get(),
            password=self.var_pass.get(),
            dns_server=self.var_dns.get().strip() or "8.8.8.8",
            dns_port=dns_port,
            udp_gw=self.var_udp_gw.get().strip() or "127.0.0.1:7300",
            udp=self.var_udp.get(),
            ipv6=self.var_ipv6.get(),
            auto_connect=self.var_auto_connect.get(),
        )
        try:
            cfg.validate()
        except ValueError as exc:
            messagebox.showerror("Cấu hình chưa hợp lệ", str(exc), parent=self)
            return

        verify_ip = self.var_verify_ip.get()
        self.destroy()
        self._on_apply(cfg, verify_ip)


class BulkAssignDialog(tk.Toplevel):
    """Modal dialog for 1-1 TXT/CSV batch proxy assignment."""

    def __init__(self, parent: tk.Misc, devices: list[DeviceInfo], on_apply):
        super().__init__(parent)
        self.withdraw()
        self.title("Gán hàng loạt Proxy (TXT/CSV)")
        self.configure(bg=PANEL)
        self.minsize(720, 560)
        self.transient(parent)
        self.grab_set()
        self._devices = devices
        self._on_apply = on_apply
        self._parsed: list[dict] = []
        self._errors: list[dict] = []

        self.var_profile = tk.StringVar(value="Proxy_PC")
        self.var_dns = tk.StringVar(value="8.8.8.8")
        self.var_dns_port = tk.StringVar(value="53")
        self.var_udp = tk.BooleanVar(value=True)
        self.var_ipv6 = tk.BooleanVar(value=False)
        self.var_auto = tk.BooleanVar(value=True)
        self.var_repeat = tk.BooleanVar(value=False)
        self.var_verify_ip = tk.BooleanVar(value=True)
        self.var_summary = tk.StringVar(value="Chưa nhập danh sách proxy.")

        body = ttk.Frame(self, style="Panel.TFrame", padding=14)
        body.pack(fill="both", expand=True)

        hdr = ttk.Frame(body, style="Panel.TFrame")
        hdr.pack(fill="x", pady=(0, 8))
        ttk.Label(hdr, text=f"Gán 1-1 cho {len(devices)} thiết bị đã chọn", style="HeaderInfo.TLabel").pack(side="left")
        ttk.Button(hdr, text="Xóa", style="Toolbar.TButton", command=self._clear).pack(side="right")
        ttk.Button(hdr, text="Dán clipboard", style="Toolbar.TButton", command=self._paste).pack(side="right", padx=(0, 6))
        ttk.Button(hdr, text="Tải file TXT/CSV", style="Toolbar.TButton", command=self._load_file).pack(side="right", padx=(0, 6))

        ttk.Label(body, text="Định dạng mỗi dòng: ip:port | ip:port:user:pass | socks5://user:pass@ip:port | CSV (ip,port,user,pass)", style="Muted.TLabel").pack(anchor="w")
        self.txt = tk.Text(
            body,
            height=6,
            bg=INPUT_BG,
            fg=TEXT,
            insertbackground=TEXT,
            font=("Consolas", 9),
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.txt.pack(fill="x", pady=(4, 6))
        self.txt.bind("<KeyRelease>", lambda _e: self._parse_now())

        opt_row = ttk.Frame(body, style="Panel.TFrame")
        opt_row.pack(fill="x", pady=(0, 6))
        ttk.Label(opt_row, text="Profile:").pack(side="left", padx=(0, 4))
        ttk.Entry(opt_row, textvariable=self.var_profile, width=14).pack(side="left", padx=(0, 12))
        ttk.Label(opt_row, text="DNS:").pack(side="left", padx=(0, 4))
        ttk.Entry(opt_row, textvariable=self.var_dns, width=12).pack(side="left", padx=(0, 8))
        ttk.Label(opt_row, text="Port:").pack(side="left", padx=(0, 4))
        ttk.Entry(opt_row, textvariable=self.var_dns_port, width=5).pack(side="left", padx=(0, 12))
        ttk.Checkbutton(opt_row, text="Bật UDP", variable=self.var_udp).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(opt_row, text="IPv6", variable=self.var_ipv6).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(opt_row, text="Auto Connect", variable=self.var_auto).pack(side="left")

        opt_row2 = ttk.Frame(body, style="Panel.TFrame")
        opt_row2.pack(fill="x", pady=(0, 6))
        ttk.Checkbutton(opt_row2, text="Lặp lại danh sách nếu ít proxy hơn số máy", variable=self.var_repeat, command=self._render_preview).pack(side="left", padx=(0, 14))
        ttk.Checkbutton(opt_row2, text="Xác minh IP đầu ra sau khi áp dụng", variable=self.var_verify_ip).pack(side="left")

        ttk.Label(body, textvariable=self.var_summary, style="Muted.TLabel").pack(anchor="w", pady=(0, 4))

        prev_frame = ttk.Frame(body, style="Panel.TFrame")
        prev_frame.pack(fill="both", expand=True, pady=(0, 10))
        self.tree = ttk.Treeview(prev_frame, columns=("idx", "serial", "model", "proxy", "auth"), show="headings")
        self.tree.heading("idx", text="#")
        self.tree.heading("serial", text="Serial")
        self.tree.heading("model", text="Tên máy")
        self.tree.heading("proxy", text="Proxy gán")
        self.tree.heading("auth", text="Auth")
        self.tree.column("idx", width=40, anchor="center", stretch=False)
        self.tree.column("serial", width=165, anchor="w")
        self.tree.column("model", width=130, anchor="w")
        self.tree.column("proxy", width=220, anchor="w")
        self.tree.column("auth", width=65, anchor="center", stretch=False)
        ys = ttk.Scrollbar(prev_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ys.pack(side="right", fill="y")

        btn_row = ttk.Frame(body, style="Panel.TFrame")
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Hủy", style="Toolbar.TButton", width=10, command=self.destroy).pack(side="right")
        ttk.Button(btn_row, text="Áp dụng hàng loạt", style="Primary.TButton", command=self._submit).pack(side="right", padx=(0, 8))

        self._render_preview()
        _center_over_parent(self, parent, min_w=780, min_h=600)
        apply_dark_titlebar(self)
        self.deiconify()

    def _load_file(self) -> None:
        path = filedialog.askopenfilename(
            parent=self,
            title="Chọn file danh sách proxy",
            filetypes=[("Proxy Lists", "*.txt *.csv"), ("All Files", "*.*")],
        )
        if not path:
            return
        try:
            content = Path(path).read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            messagebox.showerror("Lỗi đọc file", str(exc), parent=self)
            return
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", content)
        self._parse_now()

    def _paste(self) -> None:
        try:
            clip = self.clipboard_get()
        except tk.TclError:
            return
        if clip:
            self.txt.delete("1.0", "end")
            self.txt.insert("1.0", clip)
            self._parse_now()

    def _clear(self) -> None:
        self.txt.delete("1.0", "end")
        self._parse_now()

    def _parse_now(self) -> None:
        self._parsed, self._errors = parse_proxy_lines(self.txt.get("1.0", "end"))
        if self._errors:
            self.var_summary.set(f"Hợp lệ: {len(self._parsed)} • Lỗi {len(self._errors)} dòng (VD dòng {self._errors[0]['line']}: {self._errors[0]['error']})")
        else:
            self.var_summary.set(f"Đã nhận diện hợp lệ {len(self._parsed)} proxy.")
        self._render_preview()

    def _render_preview(self) -> None:
        for item in self.tree.get_children():
            self.tree.delete(item)
        repeat = self.var_repeat.get()
        for idx, dev in enumerate(self._devices):
            p = None
            if self._parsed:
                if idx < len(self._parsed):
                    p = self._parsed[idx]
                elif repeat:
                    p = self._parsed[idx % len(self._parsed)]
            p_str = f"{p['server_ip']}:{p['server_port']}" if p else "(Thiếu proxy)"
            auth_s = ("true" if (p["username"] or p["password"]) else "false") if p else "-"
            self.tree.insert("", "end", values=(idx + 1, dev.serial, dev.model or dev.device, p_str, auth_s))

    def _submit(self) -> None:
        self._parse_now()
        if self._errors:
            messagebox.showerror("Danh sách có dòng lỗi", self._errors[0]["error"], parent=self)
            return
        if not self._parsed:
            messagebox.showerror("Danh sách trống", "Vui lòng nhập hoặc tải file proxy.", parent=self)
            return
        repeat = self.var_repeat.get()
        if not repeat and len(self._parsed) < len(self._devices):
            messagebox.showerror("Thiếu proxy", "Số lượng proxy ít hơn số máy đã chọn. Hãy bổ sung hoặc tích 'Lặp lại danh sách'.", parent=self)
            return
        try:
            dns_port = int(self.var_dns_port.get().strip() or 53)
        except ValueError:
            messagebox.showerror("Lỗi", "DNS Port phải là số nguyên.", parent=self)
            return

        profile_name = self.var_profile.get().strip() or "Proxy_PC"
        assignments: list[tuple[str, ProxyConfig]] = []
        for idx, dev in enumerate(self._devices):
            p = self._parsed[idx % len(self._parsed)] if repeat else self._parsed[idx]
            cfg = ProxyConfig(
                profile_name=profile_name,
                server_ip=p["server_ip"],
                server_port=p["server_port"],
                username=p.get("username", ""),
                password=p.get("password", ""),
                dns_server=self.var_dns.get().strip() or "8.8.8.8",
                dns_port=dns_port,
                udp=self.var_udp.get(),
                ipv6=self.var_ipv6.get(),
                auto_connect=self.var_auto.get(),
            )
            try:
                cfg.validate()
            except ValueError as exc:
                messagebox.showerror("Lỗi cấu hình", str(exc), parent=self)
                return
            assignments.append((dev.serial, cfg))

        verify_ip = self.var_verify_ip.get()
        self.destroy()
        self._on_apply(assignments, verify_ip)


class ProxyCheckerDialog(tk.Toplevel):
    """Test SOCKS5 proxies directly from PC in parallel."""

    def __init__(self, parent: tk.Misc, workers: int = 8):
        super().__init__(parent)
        self.withdraw()
        self.title("Kiểm tra Proxy (PC)")
        self.configure(bg=PANEL)
        self.minsize(720, 520)
        self.transient(parent)
        self._workers = max(1, min(32, workers))
        self._q: queue.Queue = queue.Queue()
        self._live_raw: list[str] = []
        self._running = False

        self.var_status = tk.StringVar(value="Nhập danh sách proxy và nhấn 'Bắt đầu kiểm tra'.")

        body = ttk.Frame(self, style="Panel.TFrame", padding=14)
        body.pack(fill="both", expand=True)

        top = ttk.Frame(body, style="Panel.TFrame")
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="Danh sách SOCKS5 cần kiểm tra từ PC", style="HeaderInfo.TLabel").pack(side="left")
        ttk.Button(top, text="Tải file TXT/CSV", style="Toolbar.TButton", command=self._load_file).pack(side="right")
        ttk.Button(top, text="Dán", style="Toolbar.TButton", command=self._paste).pack(side="right", padx=(0, 6))

        self.txt = tk.Text(
            body,
            height=5,
            bg=INPUT_BG,
            fg=TEXT,
            insertbackground=TEXT,
            font=("Consolas", 9),
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        self.txt.pack(fill="x", pady=(0, 8))

        mid = ttk.Frame(body, style="Panel.TFrame")
        mid.pack(fill="x", pady=(0, 8))
        self.btn_start = ttk.Button(mid, text="Bắt đầu kiểm tra", style="Primary.TButton", command=self._start)
        self.btn_start.pack(side="left", padx=(0, 8))
        ttk.Button(mid, text="Sao chép Proxy Live", style="Toolbar.TButton", command=self._copy_live).pack(side="left", padx=(0, 8))
        ttk.Label(mid, textvariable=self.var_status, style="Muted.TLabel").pack(side="left")

        tbl_frame = ttk.Frame(body, style="Panel.TFrame")
        tbl_frame.pack(fill="both", expand=True, pady=(0, 8))
        self.tree = ttk.Treeview(tbl_frame, columns=("idx", "proxy", "res", "ip", "ping", "note"), show="headings")
        self.tree.heading("idx", text="#")
        self.tree.heading("proxy", text="Proxy")
        self.tree.heading("res", text="Kết quả")
        self.tree.heading("ip", text="IP đầu ra")
        self.tree.heading("ping", text="Ping (ms)")
        self.tree.heading("note", text="Ghi chú")
        self.tree.column("idx", width=40, anchor="center", stretch=False)
        self.tree.column("proxy", width=190, anchor="w")
        self.tree.column("res", width=80, anchor="center")
        self.tree.column("ip", width=130, anchor="center")
        self.tree.column("ping", width=80, anchor="center")
        self.tree.column("note", width=200, anchor="w")
        self.tree.tag_configure("live", foreground="#86efac")
        self.tree.tag_configure("die", foreground="#fca5a5")
        ys = ttk.Scrollbar(tbl_frame, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ys.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ys.pack(side="right", fill="y")

        ttk.Button(body, text="Đóng", style="Toolbar.TButton", width=10, command=self.destroy).pack(anchor="e")

        _center_over_parent(self, parent, min_w=780, min_h=560)
        apply_dark_titlebar(self)
        self.deiconify()
        self.after(60, self._drain)

    def _load_file(self) -> None:
        path = filedialog.askopenfilename(parent=self, filetypes=[("Proxy Lists", "*.txt *.csv"), ("All Files", "*.*")])
        if not path:
            return
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", Path(path).read_text(encoding="utf-8", errors="replace"))

    def _paste(self) -> None:
        try:
            clip = self.clipboard_get()
        except tk.TclError:
            return
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", clip)

    def _copy_live(self) -> None:
        if not self._live_raw:
            messagebox.showinfo("Trống", "Chưa có proxy Live nào.", parent=self)
            return
        self.clipboard_clear()
        self.clipboard_append("\n".join(self._live_raw))
        messagebox.showinfo("Đã sao chép", f"Đã sao chép {len(self._live_raw)} proxy Live.", parent=self)

    def _start(self) -> None:
        if self._running:
            return
        proxies, errors = parse_proxy_lines(self.txt.get("1.0", "end"))
        if errors:
            messagebox.showerror("Danh sách lỗi", errors[0]["error"], parent=self)
            return
        if not proxies:
            messagebox.showwarning("Trống", "Vui lòng nhập ít nhất 1 proxy.", parent=self)
            return
        for item in self.tree.get_children():
            self.tree.delete(item)
        self._live_raw.clear()
        self._running = True
        self.btn_start.configure(state="disabled")
        self.var_status.set(f"Đang kiểm tra 0/{len(proxies)}...")

        for idx, p in enumerate(proxies, start=1):
            self.tree.insert("", "end", iid=str(idx), values=(idx, f"{p['server_ip']}:{p['server_port']}", "Đang check...", "-", "-", ""))

        def worker() -> None:
            done = 0
            live = 0
            with ThreadPoolExecutor(max_workers=min(self._workers, len(proxies))) as pool:
                futs = {pool.submit(check_proxy_from_pc, p): (idx, p) for idx, p in enumerate(proxies, start=1)}
                for fut in as_completed(futs):
                    idx, p = futs[fut]
                    r = fut.result()
                    done += 1
                    if r["ok"]:
                        live += 1
                    self._q.put(("row", (idx, p, r, done, live, len(proxies))))
            self._q.put(("done", (live, len(proxies))))

        threading.Thread(target=worker, daemon=True).start()

    def _drain(self) -> None:
        while True:
            try:
                kind, payload = self._q.get_nowait()
            except queue.Empty:
                break
            if kind == "row":
                idx, p, r, done, live, total = payload
                label = "LIVE" if r["ok"] else "DIE"
                tag = "live" if r["ok"] else "die"
                if r["ok"]:
                    self._live_raw.append(p.get("raw", f"{p['server_ip']}:{p['server_port']}"))
                self.tree.item(
                    str(idx),
                    values=(idx, f"{p['server_ip']}:{p['server_port']}", label, r["ip"] or "-", r["latency_ms"] if r["ok"] else "-", r["error"] or "OK"),
                    tags=(tag,),
                )
                self.var_status.set(f"Đang kiểm tra {done}/{total} • Live: {live}")
            elif kind == "done":
                live, total = payload
                self._running = False
                self.btn_start.configure(state="normal")
                self.var_status.set(f"Hoàn tất: {live}/{total} proxy Live.")
        if self.winfo_exists():
            self.after(60, self._drain)


class XmlViewerDialog(tk.Toplevel):
    """Modal window showing both live SocksDroid XML files."""

    def __init__(self, parent: tk.Misc, serial: str, data: dict):
        super().__init__(parent)
        self.withdraw()
        self.title(f"XML SocksDroid — {serial}")
        self.configure(bg=PANEL)
        self.minsize(600, 420)
        self.transient(parent)
        self.grab_set()

        self._prefs_text = data.get("preferences_xml") or "(Không tìm thấy net.typeblog.socks_preferences.xml)"
        self._profile_text = data.get("profile_xml") or "(Không tìm thấy profile.xml)"
        uid_gid = data.get("uid_gid") or "không rõ"

        hdr = ttk.Frame(self, style="Panel.TFrame", padding=(14, 10))
        hdr.pack(fill="x")
        ttk.Label(hdr, text=f"Thiết bị: {serial}   •   UID:GID = {uid_gid}", style="HeaderInfo.TLabel").pack(side="left")
        ttk.Button(hdr, text="Đóng", style="Toolbar.TButton", command=self.destroy).pack(side="right")
        ttk.Button(hdr, text="Sao chép XML", style="Toolbar.TButton", command=self._copy_current).pack(side="right", padx=(0, 6))

        self.nb = ttk.Notebook(self)
        self.nb.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self._add_tab("net.typeblog.socks_preferences.xml", self._prefs_text)
        self._add_tab("profile.xml", self._profile_text)

        _center_over_parent(self, parent, min_w=800, min_h=540)
        apply_dark_titlebar(self)
        self.deiconify()

    def _add_tab(self, title: str, content: str) -> None:
        frame = ttk.Frame(self.nb, style="Panel.TFrame", padding=6)
        self.nb.add(frame, text=title)
        txt = tk.Text(
            frame,
            wrap="none",
            bg=INPUT_BG,
            fg="#cbd5e1",
            font=("Consolas", 10),
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
        )
        ys = ttk.Scrollbar(frame, orient="vertical", command=txt.yview)
        xs = ttk.Scrollbar(frame, orient="horizontal", command=txt.xview)
        txt.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        txt.insert("1.0", content)
        txt.configure(state="disabled")
        txt.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        frame.rowconfigure(0, weight=1)
        frame.columnconfigure(0, weight=1)

    def _copy_current(self) -> None:
        idx = self.nb.index(self.nb.select())
        content = self._prefs_text if idx == 0 else self._profile_text
        self.clipboard_clear()
        self.clipboard_append(content)
        messagebox.showinfo("Đã sao chép", "Đã sao chép nội dung XML vào clipboard.", parent=self)


class AdbProxyManagerApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.withdraw()
        self.root.title("ADB Proxy Manager — SocksDroid (Root)")
        self.root.geometry("1260x760")
        self.root.minsize(980, 620)
        self.root.configure(bg=BG)

        self.ui_queue: queue.Queue = queue.Queue()
        self.devices: list[DeviceInfo] = []
        self.device_ip_map: dict[str, str] = {}
        self.device_status_map: dict[str, str] = {}
        self.is_scanning = False
        self.is_busy = False

        self.var_threads = tk.IntVar(value=8)
        self.var_adb_addr = tk.StringVar()

        _configure_styles(self.root)
        self._build_layout()

        # Apply dark Windows title bar before showing window so there is no white flash
        apply_dark_titlebar(self.root)
        self.root.deiconify()

        self.root.after(60, self._drain_queue)
        self.root.after(150, self.refresh_devices)

    def _build_layout(self) -> None:
        # Top toolbar (2 rows matching screenshot 1)
        toolbar = ttk.Frame(self.root, style="TFrame", padding=(10, 10, 10, 6))
        toolbar.pack(fill="x")

        row1 = ttk.Frame(toolbar, style="TFrame")
        row1.pack(fill="x", pady=(0, 6))

        self.btn_refresh = ttk.Button(row1, text="Tải lại danh sách", style="Toolbar.TButton", command=self.refresh_devices)
        self.btn_refresh.pack(side="left", padx=(0, 6))
        self.btn_config = ttk.Button(row1, text="Config Proxy", style="Primary.TButton", command=self.open_config_dialog)
        self.btn_config.pack(side="left", padx=(0, 6))
        self.btn_stop = ttk.Button(row1, text="Tắt Proxy", style="Danger.TButton", command=lambda: self.bulk_app_action("stop"))
        self.btn_stop.pack(side="left", padx=(0, 6))
        self.btn_open = ttk.Button(row1, text="Bật Proxy", style="Toolbar.TButton", command=lambda: self.bulk_app_action("start_vpn"))
        self.btn_open.pack(side="left")

        # Right side of row1: Select all / Clear / Threads
        spin_frame = ttk.Frame(row1, style="TFrame")
        spin_frame.pack(side="right")
        ttk.Label(spin_frame, text="Luồng:", style="Bg.TLabel").pack(side="left", padx=(8, 4))
        ttk.Spinbox(spin_frame, from_=1, to=32, textvariable=self.var_threads, width=4).pack(side="left")
        ttk.Button(row1, text="Bỏ chọn", style="Toolbar.TButton", command=self.clear_selection).pack(side="right", padx=(6, 0))
        ttk.Button(row1, text="Chọn tất cả", style="Toolbar.TButton", command=self.select_all).pack(side="right")

        row2 = ttk.Frame(toolbar, style="TFrame")
        row2.pack(fill="x")

        ttk.Button(row2, text="Kiểm tra IP", style="Toolbar.TButton", command=self.check_selected_ips).pack(side="left", padx=(0, 6))
        ttk.Button(row2, text="Kiểm tra Proxy (PC)", style="Toolbar.TButton", command=self.open_proxy_checker).pack(side="left", padx=(0, 6))
        ttk.Button(row2, text="Gán hàng loạt (TXT/CSV)", style="Toolbar.TButton", command=self.open_bulk_assign).pack(side="left", padx=(0, 6))
        ttk.Button(row2, text="Xem XML", style="Toolbar.TButton", command=self.view_selected_xml).pack(side="left")

        conn_frame = ttk.Frame(row2, style="TFrame")
        conn_frame.pack(side="right")
        conn_entry = ttk.Entry(conn_frame, textvariable=self.var_adb_addr, width=20)
        conn_entry.pack(side="left", padx=(0, 6))
        conn_entry.bind("<Return>", lambda _e: self.on_connect_adb())
        ttk.Button(conn_frame, text="Kết nối ADB", style="Toolbar.TButton", command=self.on_connect_adb).pack(side="left")

        # Main vertical paned: Table (top) + Log (bottom)
        paned = ttk.PanedWindow(self.root, orient="vertical")
        paned.pack(fill="both", expand=True, padx=10, pady=(0, 10))

        # Device Table
        table_container = ttk.Frame(paned, style="TFrame")
        paned.add(table_container, weight=4)

        cols = ("serial", "model", "root", "socksdroid", "service", "proxy", "ip", "status")
        self.tree = ttk.Treeview(table_container, columns=cols, show="headings", selectmode="extended")
        self.tree.heading("serial", text="Serial")
        self.tree.heading("model", text="Tên máy")
        self.tree.heading("root", text="Root")
        self.tree.heading("socksdroid", text="SocksDroid")
        self.tree.heading("service", text="Dịch vụ")
        self.tree.heading("proxy", text="Proxy đang gán")
        self.tree.heading("ip", text="IP thực tế")
        self.tree.heading("status", text="Trạng thái")

        self.tree.column("serial", width=155, anchor="w")
        self.tree.column("model", width=120, anchor="w")
        self.tree.column("root", width=140, anchor="center")
        self.tree.column("socksdroid", width=95, anchor="center")
        self.tree.column("service", width=105, anchor="center")
        self.tree.column("proxy", width=240, anchor="w")
        self.tree.column("ip", width=130, anchor="center")
        self.tree.column("status", width=210, anchor="w")

        self.tree.tag_configure("ok", background=OK_BG, foreground="#86efac")
        self.tree.tag_configure("ready", background=INPUT_BG, foreground=TEXT)
        self.tree.tag_configure("warn", background=WARN_BG, foreground="#fcd34d")
        self.tree.tag_configure("err", background=ERR_BG, foreground="#fca5a5")

        y_scroll = ttk.Scrollbar(table_container, orient="vertical", command=self.tree.yview)
        x_scroll = ttk.Scrollbar(table_container, orient="horizontal", command=self.tree.xview)
        self.tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")
        table_container.rowconfigure(0, weight=1)
        table_container.columnconfigure(0, weight=1)

        self.tree.bind("<Double-1>", lambda _e: self.view_selected_xml())

        # Bottom Log Panel (matching screenshot 1)
        log_frame = ttk.LabelFrame(paned, text="Nhật ký hoạt động", style="Bg.TLabelframe", padding=8)
        paned.add(log_frame, weight=2)

        log_top = ttk.Frame(log_frame, style="TFrame")
        log_top.pack(fill="x", pady=(0, 4))
        ttk.Button(log_top, text="Xóa log", style="Toolbar.TButton", command=self.clear_log).pack(side="right")

        log_body = ttk.Frame(log_frame, style="TFrame")
        log_body.pack(fill="both", expand=True)
        self.log_text = tk.Text(
            log_body,
            height=7,
            bg=INPUT_BG,
            fg=TEXT,
            font=("Consolas", 9),
            relief="flat",
            highlightthickness=1,
            highlightbackground=BORDER,
            state="disabled",
            wrap="word",
        )
        ly = ttk.Scrollbar(log_body, orient="vertical", command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=ly.set)
        self.log_text.pack(side="left", fill="both", expand=True)
        ly.pack(side="right", fill="y")

        self.log_text.tag_configure("ok", foreground=OK)
        self.log_text.tag_configure("warn", foreground=WARN)
        self.log_text.tag_configure("error", foreground=ERR)
        self.log_text.tag_configure("running", foreground=INFO)
        self.log_text.tag_configure("muted", foreground=MUTED)

    # ---------- Logging & Helpers ----------

    def _log(self, msg: str, tag: str = "muted") -> None:
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{_now_ts()}] {msg}\n", tag)
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    def clear_log(self) -> None:
        self.log_text.configure(state="normal")
        self.log_text.delete("1.0", "end")
        self.log_text.configure(state="disabled")

    def _get_workers(self) -> int:
        try:
            return max(1, min(32, int(self.var_threads.get())))
        except (ValueError, tk.TclError):
            return 8

    def _selected_devices(self) -> list[DeviceInfo]:
        sel = set(self.tree.selection())
        return [d for d in self.devices if d.serial in sel]

    def _selected_serials(self) -> list[str]:
        return [d.serial for d in self._selected_devices()]

    def select_all(self) -> None:
        children = self.tree.get_children()
        if children:
            self.tree.selection_set(children)

    def clear_selection(self) -> None:
        self.tree.selection_remove(self.tree.selection())

    def _render_devices(self) -> None:
        prev_sel = set(self.tree.selection())
        for item in self.tree.get_children():
            self.tree.delete(item)

        for d in self.devices:
            model = d.model or d.device or "Android"
            root_txt = d.root_version if d.rooted else (d.state if d.state != "device" else "Chưa Root")
            pkg_txt = "Đã cài" if d.socksdroid_installed else "Chưa cài"
            svc_txt = d.service_status if d.socksdroid_installed else "-"
            if d.current_server:
                proxy_txt = f"{d.current_server}:{d.current_port} ({d.active_profile or 'Default'})"
            else:
                proxy_txt = "-"
            ip_txt = self.device_ip_map.get(d.serial) or d.public_ip or "-"

            custom_status = self.device_status_map.get(d.serial)
            if custom_status:
                status_txt = custom_status
            elif d.state != "device":
                status_txt = f"ADB: {d.state}"
            elif not d.rooted:
                status_txt = "Chưa cấp quyền Root (Magisk)"
            elif not d.socksdroid_installed:
                status_txt = "Chưa cài SocksDroid"
            else:
                status_txt = "Sẵn sàng"

            if custom_status and custom_status.startswith("Lỗi"):
                tag = "err"
            elif custom_status and "Thành công" in custom_status:
                tag = "ok"
            elif d.state != "device" or not d.rooted or not d.socksdroid_installed:
                tag = "err"
            elif d.service_status == "Đang bật VPN":
                tag = "ok"
            else:
                tag = "ready"

            self.tree.insert(
                "",
                "end",
                iid=d.serial,
                values=(d.serial, model, root_txt, pkg_txt, svc_txt, proxy_txt, ip_txt, status_txt),
                tags=(tag,),
            )

        restore = [s for s in prev_sel if self.tree.exists(s)]
        if restore:
            self.tree.selection_set(restore)

    # ---------- Async Actions ----------

    def refresh_devices(self) -> None:
        if self.is_scanning:
            return
        self.is_scanning = True
        self.btn_refresh.configure(state="disabled")
        self._log("Đang quét danh sách thiết bị ADB...", "running")

        workers = self._get_workers()

        def worker() -> None:
            try:
                devs = list_adb_devices(max_workers=workers)
                self.ui_queue.put(("devices_loaded", devs))
            except Exception as exc:
                self.ui_queue.put(("devices_error", str(exc)))

        threading.Thread(target=worker, daemon=True).start()

    def on_connect_adb(self) -> None:
        addr = self.var_adb_addr.get().strip()
        if not addr:
            return
        self._log(f"Đang kết nối ADB tới {addr}...", "running")

        def worker() -> None:
            ok, msg = connect_adb_device(addr)
            self.ui_queue.put(("adb_connect_done", (ok, msg)))

        threading.Thread(target=worker, daemon=True).start()

    def open_config_dialog(self) -> None:
        devs = self._selected_devices()
        if not devs:
            messagebox.showwarning("Chưa chọn thiết bị", "Vui lòng chọn ít nhất 1 thiết bị trong bảng.", parent=self.root)
            return
        ready_devs = [d for d in devs if d.state == "device" and d.rooted and d.socksdroid_installed]
        if not ready_devs:
            messagebox.showerror("Thiết bị chưa sẵn sàng", "Các thiết bị đã chọn cần có Root OK và đã cài SocksDroid.", parent=self.root)
            return

        def on_apply(cfg: ProxyConfig, verify_ip: bool) -> None:
            assignments = [(d.serial, cfg) for d in ready_devs]
            self._run_batch_assignments(assignments, verify_ip)

        ConfigProxyDialog(self.root, len(ready_devs), on_apply)

    def open_bulk_assign(self) -> None:
        devs = self._selected_devices()
        if not devs:
            messagebox.showwarning("Chưa chọn thiết bị", "Vui lòng chọn ít nhất 1 thiết bị trong bảng.", parent=self.root)
            return
        ready_devs = [d for d in devs if d.state == "device" and d.rooted and d.socksdroid_installed]
        if not ready_devs:
            messagebox.showerror("Thiết bị chưa sẵn sàng", "Các thiết bị đã chọn cần có Root OK và đã cài SocksDroid.", parent=self.root)
            return

        BulkAssignDialog(self.root, ready_devs, self._run_batch_assignments)

    def open_proxy_checker(self) -> None:
        ProxyCheckerDialog(self.root, workers=self._get_workers())

    def view_selected_xml(self) -> None:
        devs = self._selected_devices()
        if not devs:
            messagebox.showinfo("Xem XML", "Vui lòng chọn 1 thiết bị trong bảng.", parent=self.root)
            return
        dev = devs[0]
        if not dev.rooted:
            messagebox.showwarning("Chưa Root", f"{dev.serial} chưa cấp quyền Root để đọc XML.", parent=self.root)
            return

        self._log(f"Đang đọc XML SocksDroid trên {dev.serial}...", "running")

        def worker() -> None:
            try:
                data = read_device_xmls(dev.serial)
                self.ui_queue.put(("xml_loaded", (dev.serial, data)))
            except Exception as exc:
                self.ui_queue.put(("log", (f"[{dev.serial}] Lỗi đọc XML: {exc}", "error")))

        threading.Thread(target=worker, daemon=True).start()

    def bulk_app_action(self, action: str) -> None:
        serials = self._selected_serials()
        if not serials:
            messagebox.showwarning("Chưa chọn thiết bị", "Vui lòng chọn ít nhất 1 thiết bị.", parent=self.root)
            return
        if action == "stop":
            label = "Tắt Proxy (force-stop)"
        elif action == "start_vpn":
            label = "Bật Proxy (VPN)"
        else:
            label = "Mở SocksDroid"
        self._log(f"Đang {label} trên {len(serials)} thiết bị...", "running")
        workers = self._get_workers()

        def worker() -> None:
            ok_count = 0
            with ThreadPoolExecutor(max_workers=min(workers, len(serials))) as pool:
                futs = {pool.submit(device_app_action, s, action): s for s in serials}
                for fut in as_completed(futs):
                    s = futs[fut]
                    ok, msg = fut.result()
                    if ok:
                        ok_count += 1
                    if not ok:
                        st = f"Lỗi: {msg}"
                    elif action == "stop":
                        st = "Đã tắt"
                    elif action == "start_vpn":
                        st = "Đang bật VPN"
                    else:
                        st = "Đã mở app"
                    self.ui_queue.put(("dev_status", (s, st)))
                    self.ui_queue.put(("log", (f"[{s}] {label}: {msg if msg else ('OK' if ok else 'Thất bại')}", "ok" if ok else "error")))
            self.ui_queue.put(("log", (f"Hoàn tất {label}: {ok_count}/{len(serials)} thành công.", "ok" if ok_count == len(serials) else "warn")))
            self.ui_queue.put(("refresh_silent", None))

        threading.Thread(target=worker, daemon=True).start()

    def check_selected_ips(self) -> None:
        serials = self._selected_serials()
        if not serials:
            messagebox.showwarning("Chưa chọn thiết bị", "Vui lòng chọn ít nhất 1 thiết bị.", parent=self.root)
            return
        self._log(f"Đang kiểm tra IP đầu ra trên {len(serials)} thiết bị...", "running")
        workers = self._get_workers()

        def worker() -> None:
            with ThreadPoolExecutor(max_workers=min(workers, len(serials))) as pool:
                futs = {pool.submit(check_device_ip, s): s for s in serials}
                for fut in as_completed(futs):
                    s = futs[fut]
                    ok, val = fut.result()
                    if ok:
                        self.ui_queue.put(("dev_ip", (s, val)))
                        self.ui_queue.put(("log", (f"[{s}] IP thực tế: {val}", "ok")))
                    else:
                        self.ui_queue.put(("dev_ip", (s, "Lỗi IP")))
                        self.ui_queue.put(("log", (f"[{s}] Không kiểm tra được IP: {val}", "warn")))

        threading.Thread(target=worker, daemon=True).start()

    def _run_batch_assignments(self, assignments: list[tuple[str, ProxyConfig]], verify_ip: bool) -> None:
        if self.is_busy or not assignments:
            return
        self.is_busy = True
        self.btn_config.configure(state="disabled")
        workers = self._get_workers()
        total = len(assignments)
        self._log(f"Bắt đầu cấu hình SocksDroid (6 bước, không backup cũ) cho {total} thiết bị...", "running")

        for s, _ in assignments:
            self.device_status_map[s] = "Đang xếp hàng..."
        self._render_devices()

        def worker() -> None:
            ok_count = 0

            def run_one(serial: str, cfg: ProxyConfig) -> bool:
                self.ui_queue.put(("dev_status", (serial, "Đang cấu hình...")))

                def on_step(step: StepLog) -> None:
                    self.ui_queue.put(
                        (
                            "log",
                            (f"[{serial}] Bước {step.step}/6 ({step.status}): {step.title} — {step.detail}", step.status),
                        )
                    )

                res = configure_device(serial=serial, config=cfg, progress_cb=on_step, auto_start_vpn=True)
                if not res.success:
                    self.ui_queue.put(("dev_status", (serial, f"Lỗi: {res.error or 'Thất bại'}")))
                    return False

                if verify_ip:
                    ip_ok, ip_val = check_device_ip(serial)
                    if ip_ok:
                        self.ui_queue.put(("dev_ip", (serial, ip_val)))
                        self.ui_queue.put(("log", (f"[{serial}] Xác minh IP đầu ra: {ip_val}", "ok")))
                    else:
                        self.ui_queue.put(("log", (f"[{serial}] Chưa lấy được IP sau khi cấu hình: {ip_val}", "warn")))

                self.ui_queue.put(("dev_status", (serial, f"Thành công ({cfg.server_ip}:{cfg.server_port})")))
                return True

            with ThreadPoolExecutor(max_workers=min(workers, total)) as pool:
                futs = [pool.submit(run_one, s, c) for s, c in assignments]
                for fut in as_completed(futs):
                    try:
                        if fut.result():
                            ok_count += 1
                    except Exception as exc:
                        self.ui_queue.put(("log", (f"Lỗi luồng thực thi: {exc}", "error")))

            self.ui_queue.put(("batch_done", (ok_count, total)))

        threading.Thread(target=worker, daemon=True).start()

    # ---------- Queue Dispatcher ----------

    def _drain_queue(self) -> None:
        while True:
            try:
                kind, payload = self.ui_queue.get_nowait()
            except queue.Empty:
                break

            if kind == "devices_loaded":
                self.devices = payload
                self.is_scanning = False
                self.btn_refresh.configure(state="normal")
                self._render_devices()
                self._log(f"Phát hiện {len(self.devices)} thiết bị ADB.", "ok" if self.devices else "warn")
            elif kind == "devices_error":
                self.is_scanning = False
                self.btn_refresh.configure(state="normal")
                self._log(f"Lỗi quét ADB: {payload}", "error")
            elif kind == "refresh_silent":
                self.refresh_devices()
            elif kind == "adb_connect_done":
                ok, msg = payload
                self._log(msg, "ok" if ok else "error")
                if ok:
                    self.var_adb_addr.set("")
                    self.refresh_devices()
            elif kind == "dev_ip":
                serial, ip_val = payload
                self.device_ip_map[serial] = ip_val
                self._render_devices()
            elif kind == "dev_status":
                serial, st = payload
                self.device_status_map[serial] = st
                self._render_devices()
            elif kind == "xml_loaded":
                serial, data = payload
                XmlViewerDialog(self.root, serial, data)
            elif kind == "log":
                msg, tag = payload
                self._log(msg, tag)
            elif kind == "batch_done":
                ok_c, total = payload
                self.is_busy = False
                self.btn_config.configure(state="normal")
                self._log(
                    f"Hoàn tất cấu hình: {ok_c}/{total} thiết bị thành công.",
                    "ok" if ok_c == total else "warn",
                )
                self.refresh_devices()

        self.root.after(60, self._drain_queue)


def main() -> None:
    root = tk.Tk()
    AdbProxyManagerApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
