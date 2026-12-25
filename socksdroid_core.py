#!/usr/bin/env python3
"""Core ADB and SocksDroid (net.typeblog.socks) configuration engine."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import datetime
import ipaddress
from pathlib import Path
import re
import shlex
import socket
import struct
import subprocess
import sys
import tempfile
import time
from typing import Callable
from urllib.parse import unquote, urlparse
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape as xml_escape, quoteattr

PACKAGE_NAME = "net.typeblog.socks"
APP_DATA_DIR = f"/data/data/{PACKAGE_NAME}"
SHARED_PREFS_DIR = f"{APP_DATA_DIR}/shared_prefs"
PREFS_XML_NAME = f"{PACKAGE_NAME}_preferences.xml"
PROFILE_XML_NAME = "profile.xml"
PREFS_XML_PATH = f"{SHARED_PREFS_DIR}/{PREFS_XML_NAME}"
PROFILE_XML_PATH = f"{SHARED_PREFS_DIR}/{PROFILE_XML_NAME}"
TMP_PREFS_PATH = "/sdcard/tmp_socks.xml"
TMP_PROFILE_PATH = "/sdcard/tmp_socks_profile.xml"

_ADB_DEVICE_LINE_RE = re.compile(
    r"^(\S+)\s+(device|offline|unauthorized|recovery|authorizing|sideload)\b(.*)$"
)
_KV_RE = re.compile(r"([a-zA-Z0-9_]+):(\S+)")
_USER_ID_RE = re.compile(r"\buserId=(\d+)\b")
_UID_GID_RE = re.compile(r"^(\d+):(\d+)$")
_BOUNDS_RE = re.compile(r"\[(\d+),(\d+)\]\[(\d+),(\d+)\]")
_FATAL_RE = re.compile(r"FATAL EXCEPTION.*|AndroidRuntime.*net\.typeblog\.socks", re.IGNORECASE)
VPN_SERVICE_COMPONENT = f"{PACKAGE_NAME}/.SocksVpnService"
MAIN_ACTIVITY_COMPONENT = f"{PACKAGE_NAME}/.MainActivity"
TMP_UI_DUMP_PATH = "/sdcard/tmp_socks_ui.xml"

_SUBPROCESS_KWARGS: dict = {}
if sys.platform == "win32":
    _SUBPROCESS_KWARGS["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def _now_ts() -> str:
    return datetime.now().strftime("%H:%M:%S")


@dataclass
class ProxyConfig:
    profile_name: str = "Proxy_PC"
    server_ip: str = ""
    server_port: int = 1080
    username: str = ""
    password: str = ""
    dns_server: str = "8.8.8.8"
    dns_port: int = 53
    ipv6: bool = False
    udp: bool = True
    udp_gw: str = "127.0.0.1:7300"
    auto_connect: bool = True
    route: str = "all"
    per_app: bool = False
    app_bypass: bool = False
    app_list: str = ""

    @property
    def is_auth(self) -> bool:
        return bool(self.username.strip() or self.password.strip())

    def validate(self) -> None:
        if not self.profile_name or not self.profile_name.strip():
            raise ValueError("Profile Name không được để trống.")
        if "\n" in self.profile_name or "\r" in self.profile_name:
            raise ValueError("Profile Name không được chứa ký tự xuống dòng.")
        if not self.server_ip or not self.server_ip.strip():
            raise ValueError("Server IP không được để trống.")
        if not isinstance(self.server_port, int) or not (1 <= self.server_port <= 65535):
            raise ValueError(f"Port không hợp lệ: {self.server_port} (phải từ 1 đến 65535).")
        if not self.dns_server or not self.dns_server.strip():
            raise ValueError("DNS Server không được để trống.")
        if not isinstance(self.dns_port, int) or not (1 <= self.dns_port <= 65535):
            raise ValueError(f"DNS Port không hợp lệ: {self.dns_port} (phải từ 1 đến 65535).")

    @classmethod
    def from_dict(cls, data: dict) -> "ProxyConfig":
        def _to_bool(val, default: bool) -> bool:
            if val is None:
                return default
            if isinstance(val, bool):
                return val
            return str(val).strip().lower() in ("1", "true", "yes", "on")

        def _to_int(val, field_name: str, default: int | None = None) -> int:
            if val is None or str(val).strip() == "":
                if default is not None:
                    return default
                raise ValueError(f"{field_name} không được để trống.")
            try:
                return int(str(val).strip())
            except ValueError as exc:
                raise ValueError(f"{field_name} phải là số nguyên: {val!r}") from exc

        return cls(
            profile_name=str(data.get("profile_name", "Proxy_PC")).strip(),
            server_ip=str(data.get("server_ip", "")).strip(),
            server_port=_to_int(data.get("server_port"), "Port"),
            username=str(data.get("username", "")),
            password=str(data.get("password", "")),
            dns_server=str(data.get("dns_server", "8.8.8.8")).strip() or "8.8.8.8",
            dns_port=_to_int(data.get("dns_port"), "DNS Port", 53),
            ipv6=_to_bool(data.get("ipv6"), False),
            udp=_to_bool(data.get("udp"), True),
            udp_gw=str(data.get("udp_gw", "127.0.0.1:7300")).strip() or "127.0.0.1:7300",
            auto_connect=_to_bool(data.get("auto_connect"), True),
            route=str(data.get("route", "all")).strip() or "all",
            per_app=_to_bool(data.get("per_app"), False),
            app_bypass=_to_bool(data.get("app_bypass"), False),
            app_list=str(data.get("app_list", "")),
        )


@dataclass
class DeviceInfo:
    serial: str
    state: str
    model: str = ""
    product: str = ""
    device: str = ""
    transport_id: str = ""
    rooted: bool = False
    root_detail: str = ""
    root_version: str = ""
    socksdroid_installed: bool = False
    uid_gid: str = ""
    service_status: str = "Đã tắt"
    active_profile: str = ""
    current_server: str = ""
    current_port: int | None = None
    current_auth: bool = False
    current_username: str = ""
    public_ip: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class StepLog:
    step: int
    title: str
    status: str  # running | ok | warn | error
    detail: str
    timestamp: str = field(default_factory=_now_ts)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class ConfigResult:
    serial: str
    success: bool
    steps: list[StepLog] = field(default_factory=list)
    error: str | None = None
    verified_server: str | None = None
    verified_port: int | None = None

    def to_dict(self) -> dict:
        return {
            "serial": self.serial,
            "success": self.success,
            "steps": [s.to_dict() for s in self.steps],
            "error": self.error,
            "verified_server": self.verified_server,
            "verified_port": self.verified_port,
        }


def pref_prefix(name: str) -> str:
    """Replicate net.typeblog.socks.util.Profile.prefPrefix(String)."""
    return name.replace("_", "__").replace(" ", "_")


def parse_proxy_string(line: str) -> dict:
    """Parse proxy strings in common formats.

    Supported formats:
      - ip:port
      - ip:port:user:pass (colons inside password allowed)
      - user:pass@ip:port
      - socks5://[user:pass@]ip:port
    """
    raw = (line or "").strip()
    if not raw:
        raise ValueError("Chuỗi proxy trống.")

    username = ""
    password = ""
    host = ""
    port_str = ""

    if raw.lower().startswith(("socks5://", "socks://", "socks4://", "http://", "https://")):
        parsed = urlparse(raw)
        if not parsed.hostname or parsed.port is None:
            raise ValueError(f"Định dạng URL proxy không hợp lệ: {raw}")
        host = parsed.hostname
        port_str = str(parsed.port)
        username = unquote(parsed.username or "")
        password = unquote(parsed.password or "")
    elif "@" in raw:
        auth_part, host_part = raw.rsplit("@", 1)
        if ":" not in host_part:
            raise ValueError(f"Thiếu port trong chuỗi proxy: {raw}")
        host, port_str = host_part.rsplit(":", 1)
        if ":" in auth_part:
            username, password = auth_part.split(":", 1)
        else:
            username = auth_part
    else:
        parts = raw.split(":", 3)
        if len(parts) == 2:
            host, port_str = parts
        elif len(parts) == 4:
            host, port_str, username, password = parts
        else:
            raise ValueError(
                f"Không nhận diện được định dạng proxy: {raw} "
                "(hỗ trợ ip:port, ip:port:user:pass, user:pass@ip:port, socks5://user:pass@ip:port)"
            )

    host = host.strip()
    port_str = port_str.strip()
    if not host:
        raise ValueError(f"Thiếu IP/Host trong chuỗi proxy: {raw}")
    try:
        port = int(port_str)
    except ValueError as exc:
        raise ValueError(f"Port không hợp lệ trong '{raw}': {port_str!r}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"Port nằm ngoài khoảng 1-65535: {port}")

    return {
        "server_ip": host,
        "server_port": port,
        "username": username,
        "password": password,
    }


def parse_proxy_lines(text: str) -> tuple[list[dict], list[dict]]:
    """Parse multi-line TXT or CSV proxy lists.

    Supports:
      - ip:port
      - ip:port:user:pass
      - user:pass@ip:port
      - socks5://[user:pass@]ip:port
      - CSV: ip,port[,user,pass]
    """
    parsed: list[dict] = []
    errors: list[dict] = []
    header_tokens = {"host", "ip", "server", "server_ip", "address", "proxy"}

    for idx, raw_line in enumerate((text or "").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue

        # Handle CSV rows when commas are present and no URL/colon-port format
        if "," in line and "://" not in line and "@" not in line:
            cols = [c.strip() for c in line.split(",")]
            if cols and cols[0].lower() in header_tokens:
                continue
            if len(cols) == 2:
                candidate = f"{cols[0]}:{cols[1]}"
            elif len(cols) >= 4:
                candidate = f"{cols[0]}:{cols[1]}:{cols[2]}:{cols[3]}"
            else:
                errors.append({"line": idx, "raw": line, "error": f"Dòng CSV không hợp lệ: {line}"})
                continue
        else:
            candidate = line

        try:
            item = parse_proxy_string(candidate)
            item["line"] = idx
            item["raw"] = line
            parsed.append(item)
        except ValueError as exc:
            errors.append({"line": idx, "raw": line, "error": str(exc)})

    return parsed, errors


def check_device_ip(serial: str, timeout: int = 12) -> tuple[bool, str]:
    """Check outbound public IP directly from the Android device."""
    cmd = (
        "curl -s --max-time 6 https://api.ipify.org || "
        "curl -s --max-time 6 http://api.ipify.org || "
        "wget -qO- -T 6 http://api.ipify.org"
    )
    try:
        res = _run_adb(serial, ["shell", cmd], timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, "Quá thời gian kiểm tra IP"
    candidate = (res.stdout or "").strip().splitlines()
    text = candidate[-1].strip() if candidate else ""
    try:
        ipaddress.ip_address(text)
        return True, text
    except ValueError:
        err = (res.stderr or res.stdout or "").strip()
        return False, err or "Không lấy được IP đầu ra"


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise ConnectionError("Proxy đóng kết nối đột ngột.")
        buf.extend(chunk)
    return bytes(buf)


def check_proxy_from_pc(proxy: dict, timeout: float = 8.0) -> dict:
    """Verify a SOCKS5 proxy from the PC using pure stdlib sockets (RFC 1928/1929)."""
    host = str(proxy.get("server_ip", "")).strip()
    port = int(proxy.get("server_port", 0))
    username = str(proxy.get("username", ""))
    password = str(proxy.get("password", ""))
    use_auth = bool(username or password)

    if not host or not (1 <= port <= 65535):
        return {"ok": False, "ip": "", "latency_ms": 0, "error": "Host/Port không hợp lệ"}

    start = time.monotonic()
    sock: socket.socket | None = None
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
        sock.settimeout(timeout)

        # Greeting
        if use_auth:
            sock.sendall(b"\x05\x02\x00\x02")
        else:
            sock.sendall(b"\x05\x01\x00")
        ver, method = _recv_exact(sock, 2)
        if ver != 0x05:
            return {"ok": False, "ip": "", "latency_ms": 0, "error": "Không phải phản hồi SOCKS5"}
        if method == 0xFF:
            return {"ok": False, "ip": "", "latency_ms": 0, "error": "Proxy từ chối phương thức xác thực"}

        # Username/password auth (RFC 1929)
        if method == 0x02:
            u_b = username.encode("utf-8")
            p_b = password.encode("utf-8")
            if len(u_b) > 255 or len(p_b) > 255:
                return {"ok": False, "ip": "", "latency_ms": 0, "error": "Username/Password quá dài"}
            sock.sendall(b"\x01" + bytes([len(u_b)]) + u_b + bytes([len(p_b)]) + p_b)
            auth_ver, auth_status = _recv_exact(sock, 2)
            if auth_ver != 0x01 or auth_status != 0x00:
                return {"ok": False, "ip": "", "latency_ms": 0, "error": "Sai Username hoặc Password"}
        elif method != 0x00:
            return {"ok": False, "ip": "", "latency_ms": 0, "error": f"Phương thức auth không hỗ trợ: {method}"}

        # CONNECT api.ipify.org:80
        target = b"api.ipify.org"
        sock.sendall(b"\x05\x01\x00\x03" + bytes([len(target)]) + target + struct.pack("!H", 80))
        rep_hdr = _recv_exact(sock, 4)
        if rep_hdr[0] != 0x05 or rep_hdr[1] != 0x00:
            return {"ok": False, "ip": "", "latency_ms": 0, "error": f"SOCKS5 CONNECT thất bại (code={rep_hdr[1]})"}

        atyp = rep_hdr[3]
        if atyp == 0x01:
            _recv_exact(sock, 4 + 2)
        elif atyp == 0x03:
            dlen = _recv_exact(sock, 1)[0]
            _recv_exact(sock, dlen + 2)
        elif atyp == 0x04:
            _recv_exact(sock, 16 + 2)

        # HTTP GET /
        req = b"GET / HTTP/1.1\r\nHost: api.ipify.org\r\nConnection: close\r\n\r\n"
        sock.sendall(req)
        resp_chunks: list[bytes] = []
        while True:
            chunk = sock.recv(4096)
            if not chunk:
                break
            resp_chunks.append(chunk)
        resp = b"".join(resp_chunks).decode("utf-8", errors="replace")
        body = resp.split("\r\n\r\n", 1)[-1].strip()
        ipaddress.ip_address(body)
        latency_ms = int((time.monotonic() - start) * 1000)
        return {"ok": True, "ip": body, "latency_ms": latency_ms, "error": ""}
    except ValueError:
        return {"ok": False, "ip": "", "latency_ms": 0, "error": "Phản hồi IP không hợp lệ"}
    except Exception as exc:
        return {"ok": False, "ip": "", "latency_ms": 0, "error": str(exc)}
    finally:
        if sock:
            try:
                sock.close()
            except Exception:
                pass


def parse_adb_devices_output(output: str) -> list[dict]:
    """Parse `adb devices -l` output, including custom header lines."""
    devices: list[dict] = []
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices"):
            continue
        match = _ADB_DEVICE_LINE_RE.match(line)
        if not match:
            continue
        serial, state, rest = match.group(1), match.group(2), match.group(3)
        meta = dict(_KV_RE.findall(rest or ""))
        devices.append(
            {
                "serial": serial,
                "state": state,
                "model": meta.get("model", ""),
                "product": meta.get("product", ""),
                "device": meta.get("device", ""),
                "transport_id": meta.get("transport_id", ""),
            }
        )
    return devices


def _run_adb(serial: str | None, args: list[str], timeout: int = 20) -> subprocess.CompletedProcess:
    cmd = ["adb"]
    if serial:
        cmd.extend(["-s", serial])
    cmd.extend(args)
    try:
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            **_SUBPROCESS_KWARGS,
        )
    except FileNotFoundError:
        return subprocess.CompletedProcess(
            cmd,
            127,
            "",
            "Không tìm thấy lệnh 'adb' trong PATH hệ thống. Vui lòng cài đặt Android Platform Tools.",
        )


def _run_su(serial: str, cmd: str, timeout: int = 20) -> subprocess.CompletedProcess:
    escaped = cmd.replace("'", "'\"'\"'")
    return _run_adb(serial, ["shell", f"su -c '{escaped}'"], timeout=timeout)


def _parse_android_map_xml(xml_text: str | None) -> list[tuple[str, str, str]]:
    """Parse Android SharedPreferences <map> XML into list of (tag, name, value)."""
    if not xml_text or not xml_text.strip():
        return []
    text = xml_text.strip()
    start = text.find("<map")
    if start > 0:
        prefix = text[:start]
        if "<?xml" not in prefix:
            text = text[start:]
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []

    entries: list[tuple[str, str, str]] = []
    for child in root:
        name = child.attrib.get("name")
        if name is None:
            continue
        tag = child.tag
        if tag == "string":
            entries.append((tag, name, child.text if child.text is not None else ""))
        elif tag in ("boolean", "int", "long", "float"):
            entries.append((tag, name, child.attrib.get("value", "")))
        elif tag == "set":
            inner = "".join(ET.tostring(sub, encoding="unicode") for sub in child)
            entries.append((tag, name, inner))
    return entries


def _render_android_map_xml(entries: list[tuple[str, str, str]]) -> str:
    lines = ["<?xml version='1.0' encoding='utf-8' standalone='yes' ?>", "<map>"]
    for tag, name, value in entries:
        attr_name = quoteattr(name)
        if tag == "string":
            if value == "":
                lines.append(f"    <string name={attr_name}></string>")
            else:
                lines.append(f"    <string name={attr_name}>{xml_escape(value)}</string>")
        elif tag in ("boolean", "int", "long", "float"):
            lines.append(f"    <{tag} name={attr_name} value={quoteattr(str(value))} />")
        elif tag == "set":
            lines.append(f"    <set name={attr_name}>{value}</set>")
    lines.append("</map>")
    return "\n".join(lines) + "\n"


def _upsert_entries(
    existing: list[tuple[str, str, str]],
    updates: list[tuple[str, str, str]],
) -> list[tuple[str, str, str]]:
    """Preserve existing order and unknown keys while updating/appending target keys."""
    update_map = {name: (tag, value) for tag, name, value in updates}
    result: list[tuple[str, str, str]] = []
    seen: set[str] = set()

    for tag, name, value in existing:
        if name in update_map:
            if name not in seen:
                new_tag, new_val = update_map[name]
                result.append((new_tag, name, new_val))
                seen.add(name)
        else:
            result.append((tag, name, value))

    for tag, name, value in updates:
        if name not in seen:
            result.append((tag, name, value))
            seen.add(name)

    return result


def _bool_str(val: bool) -> str:
    return "true" if val else "false"


def build_preferences_xml(config: ProxyConfig, existing_xml: str | None = None) -> str:
    """Build net.typeblog.socks_preferences.xml matching SocksDroid v1.0.3 schema."""
    existing = _parse_android_map_xml(existing_xml)
    updates: list[tuple[str, str, str]] = [
        ("string", "profile", config.profile_name),
        ("string", "server_ip", config.server_ip),
        ("string", "server_port", str(config.server_port)),
        ("boolean", "auth_userpw", _bool_str(config.is_auth)),
        ("string", "auth_username", config.username),
        ("string", "auth_password", config.password),
        ("string", "adv_route", config.route),
        ("string", "adv_dns", config.dns_server),
        ("string", "adv_dns_port", str(config.dns_port)),
        ("boolean", "adv_per_app", _bool_str(config.per_app)),
        ("boolean", "adv_app_bypass", _bool_str(config.app_bypass)),
        ("string", "adv_app_list", config.app_list),
        ("boolean", "ipv6_proxy", _bool_str(config.ipv6)),
        ("boolean", "udp_proxy", _bool_str(config.udp)),
        ("string", "udp_gw", config.udp_gw),
        ("boolean", "adv_auto_connect", _bool_str(config.auto_connect)),
    ]
    return _render_android_map_xml(_upsert_entries(existing, updates))


def build_profile_xml(config: ProxyConfig, existing_xml: str | None = None) -> str:
    """Build profile.xml (source of truth for ProfileManager in SocksDroid v1.0.3)."""
    existing = _parse_android_map_xml(existing_xml)
    existing_map = {name: (tag, value) for tag, name, value in existing}

    raw_profiles = existing_map.get("profile", ("string", ""))[1]
    custom_profiles: list[str] = []
    for p in raw_profiles.splitlines():
        p_clean = p.strip()
        if p_clean and p_clean != "Default" and p_clean not in custom_profiles:
            custom_profiles.append(p_clean)

    if config.profile_name != "Default" and config.profile_name not in custom_profiles:
        custom_profiles.append(config.profile_name)

    prefix = pref_prefix(config.profile_name)
    updates: list[tuple[str, str, str]] = [
        ("string", "last_profile", config.profile_name),
        ("string", f"{prefix}server", config.server_ip),
        ("int", f"{prefix}port", str(config.server_port)),
        ("boolean", f"{prefix}userpw", _bool_str(config.is_auth)),
        ("string", f"{prefix}username", config.username),
        ("string", f"{prefix}password", config.password),
        ("string", f"{prefix}route", config.route),
        ("string", f"{prefix}dns", config.dns_server),
        ("int", f"{prefix}dns_port", str(config.dns_port)),
        ("boolean", f"{prefix}perapp", _bool_str(config.per_app)),
        ("boolean", f"{prefix}appbypass", _bool_str(config.app_bypass)),
        ("string", f"{prefix}applist", config.app_list),
        ("boolean", f"{prefix}ipv6", _bool_str(config.ipv6)),
        ("boolean", f"{prefix}udp", _bool_str(config.udp)),
        ("string", f"{prefix}udpgw", config.udp_gw),
        ("boolean", f"{prefix}auto", _bool_str(config.auto_connect)),
    ]
    if custom_profiles:
        updates.insert(0, ("string", "profile", "\n".join(custom_profiles)))

    return _render_android_map_xml(_upsert_entries(existing, updates))


def _extract_current_proxy(prefs_xml: str | None, profile_xml: str | None) -> dict:
    prof_entries = {name: val for _, name, val in _parse_android_map_xml(profile_xml)}
    pref_entries = {name: val for _, name, val in _parse_android_map_xml(prefs_xml)}

    active_profile = (
        prof_entries.get("last_profile")
        or pref_entries.get("profile")
        or ("Default" if prof_entries or pref_entries else "")
    )
    server = ""
    port: int | None = None
    auth = False
    username = ""

    if prof_entries:
        p = pref_prefix(active_profile or "Default")
        server = prof_entries.get(f"{p}server", "")
        port_raw = prof_entries.get(f"{p}port", "")
        if port_raw.isdigit():
            port = int(port_raw)
        auth = prof_entries.get(f"{p}userpw", "false").lower() == "true"
        username = prof_entries.get(f"{p}username", "")

    if not server and pref_entries:
        server = pref_entries.get("server_ip", "")
        port_raw = pref_entries.get("server_port", "")
        if port_raw.isdigit():
            port = int(port_raw)
        auth = pref_entries.get("auth_userpw", "false").lower() == "true"
        username = pref_entries.get("auth_username", "")
    elif port is None and pref_entries:
        port_raw = pref_entries.get("server_port", "")
        if port_raw.isdigit():
            port = int(port_raw)

    return {
        "active_profile": active_profile,
        "current_server": server,
        "current_port": port,
        "current_auth": auth,
        "current_username": username,
    }


def _resolve_uid_gid(serial: str) -> str:
    res = _run_su(serial, f"stat -c %u:%g {APP_DATA_DIR}")
    candidate = res.stdout.strip()
    if res.returncode == 0 and _UID_GID_RE.match(candidate):
        return candidate

    dump = _run_adb(serial, ["shell", "dumpsys", "package", PACKAGE_NAME])
    m = _USER_ID_RE.search(dump.stdout)
    if m:
        uid = m.group(1)
        return f"{uid}:{uid}"
    return ""


def read_device_xmls(serial: str) -> dict:
    """Read both SocksDroid XML files and UID/GID from a rooted device (in memory only)."""
    prefs_res = _run_su(serial, f"cat {PREFS_XML_PATH}")
    prof_res = _run_su(serial, f"cat {PROFILE_XML_PATH}")
    uid_gid = _resolve_uid_gid(serial)

    prefs_xml = prefs_res.stdout if prefs_res.returncode == 0 and "<map" in prefs_res.stdout else None
    prof_xml = prof_res.stdout if prof_res.returncode == 0 and "<map" in prof_res.stdout else None

    return {
        "preferences_xml": prefs_xml,
        "profile_xml": prof_xml,
        "uid_gid": uid_gid or None,
    }


def inspect_device(basic_dev: dict) -> DeviceInfo:
    info = DeviceInfo(
        serial=basic_dev["serial"],
        state=basic_dev["state"],
        model=basic_dev.get("model", ""),
        product=basic_dev.get("product", ""),
        device=basic_dev.get("device", ""),
        transport_id=basic_dev.get("transport_id", ""),
    )
    if info.state != "device":
        info.root_detail = f"Trạng thái ADB: {info.state}"
        return info

    try:
        model_res = _run_adb(info.serial, ["shell", "getprop", "ro.product.model"], timeout=6)
        clean_model = model_res.stdout.strip()
        if model_res.returncode == 0 and clean_model:
            info.model = clean_model
        elif info.model:
            info.model = info.model.replace("_", " ")

        pkg_res = _run_adb(info.serial, ["shell", "pm", "path", PACKAGE_NAME], timeout=10)
        info.socksdroid_installed = pkg_res.returncode == 0 and "package:" in pkg_res.stdout

        su_res = _run_su(info.serial, "id", timeout=10)
        su_out = (su_res.stdout + " " + su_res.stderr).strip()
        if su_res.returncode == 0 and "uid=0" in su_out:
            info.rooted = True
            info.root_detail = su_res.stdout.strip()
            ver_res = _run_adb(info.serial, ["shell", "su", "-v"], timeout=6)
            ver_txt = ver_res.stdout.strip()
            if ver_res.returncode == 0 and ver_txt:
                if "magisk" in ver_txt.lower() and not ver_txt.lower().startswith("magisk"):
                    info.root_version = f"Magisk {ver_txt}"
                else:
                    info.root_version = ver_txt
            else:
                info.root_version = "Root OK"
        else:
            info.rooted = False
            info.root_detail = su_out or "Không có quyền root (Permission denied)"
            info.root_version = "Chưa Root"

        if info.socksdroid_installed:
            svc_res = _run_adb(
                info.serial,
                ["shell", f"ip addr show tun0 2>/dev/null; echo ---PID---; pidof {PACKAGE_NAME} 2>/dev/null"],
                timeout=8,
            )
            svc_out = svc_res.stdout or ""
            tun_part, _, pid_part = svc_out.partition("---PID---")
            if "inet " in tun_part:
                info.service_status = "Đang bật VPN"
            elif pid_part.strip():
                info.service_status = "Đã mở app"
            else:
                info.service_status = "Đã tắt"

        if info.rooted and info.socksdroid_installed:
            xml_data = read_device_xmls(info.serial)
            info.uid_gid = xml_data.get("uid_gid") or ""
            cur = _extract_current_proxy(xml_data.get("preferences_xml"), xml_data.get("profile_xml"))
            info.active_profile = cur["active_profile"]
            info.current_server = cur["current_server"]
            info.current_port = cur["current_port"]
            info.current_auth = cur["current_auth"]
            info.current_username = cur["current_username"]
    except subprocess.TimeoutExpired:
        info.root_detail = "Quá thời gian phản hồi ADB"
    except Exception as exc:  # pragma: no cover - defensive
        info.root_detail = f"Lỗi kiểm tra: {exc}"

    return info


def list_adb_devices(max_workers: int = 8) -> list[DeviceInfo]:
    res = _run_adb(None, ["devices", "-l"], timeout=15)
    raw_devices = parse_adb_devices_output(res.stdout)
    if not raw_devices:
        return []

    results: list[DeviceInfo] = []
    workers = max(1, min(max_workers, len(raw_devices)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        future_map = {pool.submit(inspect_device, d): idx for idx, d in enumerate(raw_devices)}
        ordered: list[DeviceInfo | None] = [None] * len(raw_devices)
        for fut in as_completed(future_map):
            ordered[future_map[fut]] = fut.result()
        results = [item for item in ordered if item is not None]
    return results


def connect_adb_device(address: str) -> tuple[bool, str]:
    addr = (address or "").strip()
    if not addr:
        return False, "Địa chỉ IP:Port không được để trống."
    try:
        res = _run_adb(None, ["connect", addr], timeout=15)
        out = (res.stdout + " " + res.stderr).strip()
        ok = res.returncode == 0 and any(
            kw in out.lower() for kw in ("connected to", "already connected")
        )
        return ok, out or ("Đã kết nối" if ok else "Kết nối thất bại")
    except subprocess.TimeoutExpired:
        return False, f"Quá thời gian kết nối tới {addr}"
    except Exception as exc:
        return False, str(exc)


def _build_start_vpn_cmd(config: ProxyConfig, foreground: bool = True) -> str:
    """Build `am start-foreground-service` / `startservice` command matching Utility.startVpn()."""
    subcmd = "start-foreground-service" if foreground else "startservice"
    parts = [
        "am",
        subcmd,
        "-n",
        VPN_SERVICE_COMPONENT,
        "--es",
        "SOCKSNAME",
        shlex.quote(config.profile_name),
        "--es",
        "SOCKSSERV",
        shlex.quote(config.server_ip),
        "--ei",
        "SOCKSPORT",
        str(config.server_port),
        "--es",
        "SOCKSROUTE",
        shlex.quote(config.route),
        "--es",
        "SOCKSDNS",
        shlex.quote(config.dns_server),
        "--ei",
        "SOCKSDNSPORT",
        str(config.dns_port),
        "--ez",
        "SOCKSPERAPP",
        _bool_str(config.per_app),
        "--ez",
        "SOCKSIPV6",
        _bool_str(config.ipv6),
    ]
    if config.is_auth:
        parts.extend(
            [
                "--es",
                "SOCKSUNAME",
                shlex.quote(config.username),
                "--es",
                "SOCKSPASSWD",
                shlex.quote(config.password),
            ]
        )
    if config.per_app:
        parts.extend(["--ez", "SOCKSAPPBYPASS", _bool_str(config.app_bypass)])
    if config.udp:
        parts.extend(["--es", "SOCKSUDPGW", shlex.quote(config.udp_gw)])
    return " ".join(parts)


def _is_vpn_tun_up(serial: str) -> bool:
    """Check whether SocksDroid's `tun0` VPN interface has an IPv4 address."""
    res = _run_adb(serial, ["shell", "ip addr show tun0 2>/dev/null"], timeout=8)
    return res.returncode == 0 and "inet " in (res.stdout or "")


def _parse_ui_node_center(
    xml_text: str,
    resource_id: str,
    require_unchecked: bool = False,
) -> tuple[int, int] | None:
    """Parse UIAutomator XML dump and return center (x, y) for a matching resource-id."""
    if not xml_text or "<hierarchy" not in xml_text:
        return None
    start = xml_text.find("<hierarchy")
    try:
        root = ET.fromstring(xml_text[start:])
    except ET.ParseError:
        return None

    for node in root.iter("node"):
        if node.attrib.get("resource-id") != resource_id:
            continue
        if require_unchecked and node.attrib.get("checked", "").lower() != "false":
            continue
        m = _BOUNDS_RE.match(node.attrib.get("bounds", ""))
        if not m:
            continue
        x1, y1, x2, y2 = (int(g) for g in m.groups())
        return (x1 + x2) // 2, (y1 + y2) // 2
    return None


def start_vpn_service(serial: str, config: ProxyConfig) -> tuple[bool, str]:
    """Silently grant ACTIVATE_VPN and start SocksVpnService, with UI switch fallback."""
    config.validate()

    # 1) Primary: grant VPN permission silently via root & start foreground service directly
    _run_su(serial, f"appops set {PACKAGE_NAME} ACTIVATE_VPN allow 2>/dev/null || true", timeout=10)
    start_cmd = f"{_build_start_vpn_cmd(config, True)} || {_build_start_vpn_cmd(config, False)}"
    _run_su(serial, start_cmd, timeout=15)

    tun_up = False
    for _ in range(7):
        time.sleep(0.5)
        if _is_vpn_tun_up(serial):
            tun_up = True
            break

    # Launch MainActivity so the UI toggle switch reflects the active state
    _run_adb(serial, ["shell", "am", "start", "-n", MAIN_ACTIVITY_COMPONENT], timeout=12)

    if tun_up:
        return True, "Đã tự động bật VPN (tun0 hoạt động)"

    # 2) Fallback: tap top-right switch & confirm VPN permission dialog if needed
    time.sleep(1.0)
    try:
        _run_adb(serial, ["shell", "uiautomator", "dump", TMP_UI_DUMP_PATH], timeout=12)
        dump_res = _run_adb(serial, ["shell", "cat", TMP_UI_DUMP_PATH], timeout=10)
        switch_xy = _parse_ui_node_center(
            dump_res.stdout or "",
            f"{PACKAGE_NAME}:id/switch_action_button",
            require_unchecked=True,
        )
        if switch_xy:
            _run_adb(serial, ["shell", "input", "tap", str(switch_xy[0]), str(switch_xy[1])], timeout=10)
            time.sleep(1.0)

            _run_adb(serial, ["shell", "uiautomator", "dump", TMP_UI_DUMP_PATH], timeout=12)
            dlg_res = _run_adb(serial, ["shell", "cat", TMP_UI_DUMP_PATH], timeout=10)
            ok_xy = _parse_ui_node_center(dlg_res.stdout or "", "android:id/button1", require_unchecked=False)
            if ok_xy:
                _run_adb(serial, ["shell", "input", "tap", str(ok_xy[0]), str(ok_xy[1])], timeout=10)
                time.sleep(1.0)
    finally:
        _run_adb(serial, ["shell", "rm", "-f", TMP_UI_DUMP_PATH], timeout=8)

    for _ in range(6):
        time.sleep(0.5)
        if _is_vpn_tun_up(serial):
            return True, "Đã tự động bật VPN qua công tắc UI (tun0 hoạt động)"

    return False, "Đã mở SocksDroid nhưng giao diện tun0 chưa bật — vui lòng kiểm tra quyền VPN trên máy"


def _build_config_from_xmls(prefs_xml: str | None, profile_xml: str | None) -> ProxyConfig:
    """Reconstruct active ProxyConfig from device SharedPreferences XMLs."""
    prof_entries = {name: val for _, name, val in _parse_android_map_xml(profile_xml)}
    pref_entries = {name: val for _, name, val in _parse_android_map_xml(prefs_xml)}

    profile_name = (
        prof_entries.get("last_profile")
        or pref_entries.get("profile")
        or "Default"
    )
    p = pref_prefix(profile_name)

    def _get_str(prof_key: str, pref_key: str, default: str = "") -> str:
        val = prof_entries.get(f"{p}{prof_key}")
        if val is not None:
            return val
        val2 = pref_entries.get(pref_key)
        return val2 if val2 is not None else default

    def _get_bool(prof_key: str, pref_key: str, default: bool) -> bool:
        val = prof_entries.get(f"{p}{prof_key}")
        if val is not None:
            return val.lower() == "true"
        val2 = pref_entries.get(pref_key)
        if val2 is not None:
            return val2.lower() == "true"
        return default

    def _get_int(prof_key: str, pref_key: str, default: int) -> int:
        for candidate in (prof_entries.get(f"{p}{prof_key}", ""), pref_entries.get(pref_key, "")):
            if str(candidate).strip().isdigit():
                return int(str(candidate).strip())
        return default

    is_auth = _get_bool("userpw", "auth_userpw", False)
    username = _get_str("username", "auth_username", "") if is_auth else ""
    password = _get_str("password", "auth_password", "") if is_auth else ""

    cfg = ProxyConfig(
        profile_name=profile_name,
        server_ip=_get_str("server", "server_ip", ""),
        server_port=_get_int("port", "server_port", 1080),
        username=username,
        password=password,
        dns_server=_get_str("dns", "adv_dns", "8.8.8.8") or "8.8.8.8",
        dns_port=_get_int("dns_port", "adv_dns_port", 53),
        ipv6=_get_bool("ipv6", "ipv6_proxy", False),
        udp=_get_bool("udp", "udp_proxy", True),
        udp_gw=_get_str("udpgw", "udp_gw", "127.0.0.1:7300") or "127.0.0.1:7300",
        auto_connect=_get_bool("auto", "adv_auto_connect", True),
        route=_get_str("route", "adv_route", "all") or "all",
        per_app=_get_bool("perapp", "adv_per_app", False),
        app_bypass=_get_bool("appbypass", "adv_app_bypass", False),
        app_list=_get_str("applist", "adv_app_list", ""),
    )
    cfg.validate()
    return cfg


def start_vpn_from_device(serial: str) -> tuple[bool, str]:
    """Read current active SocksDroid profile on the device and start VPN."""
    xml_data = read_device_xmls(serial)
    try:
        cfg = _build_config_from_xmls(xml_data.get("preferences_xml"), xml_data.get("profile_xml"))
    except ValueError as exc:
        return False, f"Chưa có cấu hình hợp lệ trên máy: {exc}"
    return start_vpn_service(serial, cfg)


def device_app_action(serial: str, action: str) -> tuple[bool, str]:
    try:
        if action == "open":
            res = _run_adb(
                serial,
                ["shell", "am", "start", "-n", MAIN_ACTIVITY_COMPONENT],
                timeout=15,
            )
            out = (res.stdout + " " + res.stderr).strip()
            return res.returncode == 0, out or "OK"
        if action == "start_vpn":
            return start_vpn_from_device(serial)
        if action == "stop":
            _run_su(serial, "pkill -f libtun2socks.so 2>/dev/null || true; pkill -f libpdnsd.so 2>/dev/null || true", timeout=10)
            res = _run_adb(serial, ["shell", "am", "force-stop", PACKAGE_NAME], timeout=15)
            out = (res.stdout + " " + res.stderr).strip()
            return res.returncode == 0, out or "OK"
        return False, f"Hành động không hợp lệ: {action}"
    except subprocess.TimeoutExpired:
        return False, "Quá thời gian chờ ADB"
    except Exception as exc:
        return False, str(exc)


def configure_device(
    serial: str,
    config: ProxyConfig,
    progress_cb: Callable[[StepLog], None] | None = None,
    auto_start_vpn: bool = True,
) -> ConfigResult:
    """Execute the streamlined 6-step SocksDroid root configuration sequence (no disk backup)."""
    config.validate()
    result = ConfigResult(serial=serial, success=False)

    def emit(step: int, title: str, status: str, detail: str) -> StepLog:
        entry = StepLog(step=step, title=title, status=status, detail=detail)
        result.steps.append(entry)
        if progress_cb:
            progress_cb(entry)
        return entry

    try:
        # Step 1: Check ADB connection, root access, and package installation
        emit(1, "Kiểm tra ADB & quyền root", "running", f"Đang kiểm tra {serial}...")
        state_res = _run_adb(serial, ["get-state"], timeout=10)
        if state_res.returncode != 0 or state_res.stdout.strip() != "device":
            msg = f"Thiết bị không ở trạng thái device: {(state_res.stdout + state_res.stderr).strip()}"
            emit(1, "Kiểm tra ADB & quyền root", "error", msg)
            result.error = msg
            return result

        su_res = _run_su(serial, "id", timeout=10)
        if su_res.returncode != 0 or "uid=0" not in su_res.stdout:
            msg = (
                f"Không có quyền root (su -c id thất bại): "
                f"{(su_res.stdout + ' ' + su_res.stderr).strip() or 'Permission denied'}. "
                "Vui lòng cấp quyền Superuser cho Shell trong Magisk."
            )
            emit(1, "Kiểm tra ADB & quyền root", "error", msg)
            result.error = msg
            return result

        pkg_res = _run_adb(serial, ["shell", "pm", "path", PACKAGE_NAME], timeout=10)
        if pkg_res.returncode != 0 or "package:" not in pkg_res.stdout:
            msg = f"Chưa cài đặt ứng dụng SocksDroid ({PACKAGE_NAME})."
            emit(1, "Kiểm tra ADB & quyền root", "error", msg)
            result.error = msg
            return result

        emit(1, "Kiểm tra ADB & quyền root", "ok", f"Root OK ({su_res.stdout.strip()}) • SocksDroid đã cài")

        # Step 2: Ensure shared_prefs exists and get app UID:GID
        emit(2, "Kiểm tra shared_prefs & UID/GID", "running", "Đang kiểm tra thư mục dữ liệu app...")
        dir_check = _run_su(serial, f"test -d {SHARED_PREFS_DIR} && echo EXISTS || echo MISSING", timeout=10)
        initialized_msg = "Thư mục đã tồn tại"
        if "EXISTS" not in dir_check.stdout:
            _run_adb(serial, ["shell", "monkey", "-p", PACKAGE_NAME, "1"], timeout=15)
            time.sleep(2.0)
            recheck = _run_su(serial, f"test -d {SHARED_PREFS_DIR} && echo EXISTS || echo MISSING", timeout=10)
            if "EXISTS" not in recheck.stdout:
                _run_su(serial, f"mkdir -p {SHARED_PREFS_DIR}", timeout=10)
                initialized_msg = "Đã mở app chờ 2s & tạo thư mục shared_prefs"
            else:
                initialized_msg = "Đã mở app chờ 2s để khởi tạo shared_prefs"

        uid_gid = _resolve_uid_gid(serial)
        if not uid_gid:
            msg = f"Không lấy được UID/GID của {PACKAGE_NAME}."
            emit(2, "Kiểm tra shared_prefs & UID/GID", "error", msg)
            result.error = msg
            return result
        emit(2, "Kiểm tra shared_prefs & UID/GID", "ok", f"{initialized_msg} • UID:GID = {uid_gid}")

        # Step 3: Read schema in memory (no backup saved) & generate both new XML files
        emit(3, "Tạo file XML cấu hình mới", "running", f"Profile '{config.profile_name}' -> {config.server_ip}:{config.server_port}")
        xml_data = read_device_xmls(serial)
        new_prefs_xml = build_preferences_xml(config, xml_data.get("preferences_xml"))
        new_profile_xml = build_profile_xml(config, xml_data.get("profile_xml"))
        auth_label = "auth_userpw=true" if config.is_auth else "auth_userpw=false"
        emit(
            3,
            "Tạo file XML cấu hình mới",
            "ok",
            f"Đã sinh cả 2 XML ({auth_label}, IPv6={_bool_str(config.ipv6)}, UDP={_bool_str(config.udp)}, Auto={_bool_str(config.auto_connect)})",
        )

        # Step 4: Stop app & lingering native daemons, push temp XMLs to /sdcard, su copy into shared_prefs
        emit(4, "Dừng app & ghi đè XML", "running", "Đang force-stop SocksDroid và đẩy file XML...")
        _run_su(serial, "pkill -f libtun2socks.so 2>/dev/null || true; pkill -f libpdnsd.so 2>/dev/null || true", timeout=10)
        stop_res = _run_adb(serial, ["shell", "am", "force-stop", PACKAGE_NAME], timeout=15)
        if stop_res.returncode != 0:
            emit(4, "Dừng app & ghi đè XML", "warn", f"Cảnh báo force-stop: {stop_res.stderr.strip()}")

        with tempfile.TemporaryDirectory(prefix="socksdroid_") as tmp_dir:
            local_prefs = Path(tmp_dir) / PREFS_XML_NAME
            local_profile = Path(tmp_dir) / PROFILE_XML_NAME
            local_prefs.write_text(new_prefs_xml, encoding="utf-8", newline="\n")
            local_profile.write_text(new_profile_xml, encoding="utf-8", newline="\n")

            push1 = _run_adb(serial, ["push", str(local_prefs), TMP_PREFS_PATH], timeout=20)
            if push1.returncode != 0:
                msg = f"Push {PREFS_XML_NAME} thất bại: {(push1.stdout + push1.stderr).strip()}"
                emit(4, "Dừng app & ghi đè XML", "error", msg)
                result.error = msg
                return result

            push2 = _run_adb(serial, ["push", str(local_profile), TMP_PROFILE_PATH], timeout=20)
            if push2.returncode != 0:
                msg = f"Push {PROFILE_XML_NAME} thất bại: {(push2.stdout + push2.stderr).strip()}"
                emit(4, "Dừng app & ghi đè XML", "error", msg)
                result.error = msg
                return result

        cp_cmd = (
            f"cp {TMP_PREFS_PATH} {PREFS_XML_PATH} && "
            f"cp {TMP_PROFILE_PATH} {PROFILE_XML_PATH}"
        )
        cp_res = _run_su(serial, cp_cmd, timeout=15)
        if cp_res.returncode != 0:
            msg = f"Copy XML vào shared_prefs thất bại: {(cp_res.stdout + cp_res.stderr).strip()}"
            emit(4, "Dừng app & ghi đè XML", "error", msg)
            result.error = msg
            return result
        emit(4, "Dừng app & ghi đè XML", "ok", f"Đã ghi đè {PREFS_XML_NAME} & {PROFILE_XML_NAME}")

        # Step 5: Restore UID:GID ownership, chmod 660, restorecon
        emit(5, "Cấp quyền chown & chmod 660", "running", f"Áp dụng {uid_gid} và chmod 660...")
        perm_cmd = (
            f"chown {uid_gid} {SHARED_PREFS_DIR} {PREFS_XML_PATH} {PROFILE_XML_PATH} && "
            f"chmod 771 {SHARED_PREFS_DIR} && "
            f"chmod 660 {PREFS_XML_PATH} {PROFILE_XML_PATH} && "
            f"(restorecon -R {SHARED_PREFS_DIR} 2>/dev/null || true)"
        )
        perm_res = _run_su(serial, perm_cmd, timeout=15)
        if perm_res.returncode != 0:
            msg = f"Cấp quyền thất bại: {(perm_res.stdout + perm_res.stderr).strip()}"
            emit(5, "Cấp quyền chown & chmod 660", "error", msg)
            result.error = msg
            return result
        emit(5, "Cấp quyền chown & chmod 660", "ok", f"chown {uid_gid} • chmod 660 (files) / 771 (dir)")

        # Step 6: Cleanup temp files, auto-start VPN service, verify persistence & check crash logs
        step6_title = "Dọn tạm, tự động bật VPN & xác minh" if auto_start_vpn else "Dọn tạm, mở lại app & xác minh"
        emit(6, step6_title, "running", "Đang xóa file tạm và khởi động SocksDroid VPN...")
        _run_adb(serial, ["shell", "rm", "-f", TMP_PREFS_PATH, TMP_PROFILE_PATH], timeout=10)

        vpn_ok = False
        vpn_msg = ""
        if auto_start_vpn:
            vpn_ok, vpn_msg = start_vpn_service(serial, config)
        else:
            _run_adb(serial, ["shell", "am", "start", "-n", MAIN_ACTIVITY_COMPONENT], timeout=15)
            time.sleep(1.5)

        pid_res = _run_adb(serial, ["shell", "pidof", PACKAGE_NAME], timeout=10)
        pid = pid_res.stdout.strip()

        verify_data = read_device_xmls(serial)
        cur = _extract_current_proxy(verify_data.get("preferences_xml"), verify_data.get("profile_xml"))
        result.verified_server = cur.get("current_server") or None
        result.verified_port = cur.get("current_port")

        log_res = _run_adb(serial, ["shell", "logcat", "-d", "-t", "25"], timeout=10)
        has_crash = any(_FATAL_RE.search(line) for line in log_res.stdout.splitlines())

        verified_ok = (
            cur.get("current_server") == config.server_ip
            and cur.get("current_port") == config.server_port
            and cur.get("active_profile") == config.profile_name
        )

        if has_crash:
            msg = f"Phát hiện lỗi crash trong logcat! PID={pid or 'không chạy'}"
            emit(6, step6_title, "warn", msg)
            result.error = msg
        elif verified_ok:
            result.success = True
            if auto_start_vpn:
                status_kind = "ok" if vpn_ok else "warn"
                detail = (
                    f"Đã xác minh {cur['active_profile']} ({cur['current_server']}:{cur['current_port']}) "
                    f"• {vpn_msg} • PID={pid or 'N/A'}"
                )
            else:
                status_kind = "ok"
                detail = (
                    f"Đã xác minh {cur['active_profile']} ({cur['current_server']}:{cur['current_port']}) "
                    f"• PID={pid or 'N/A'}"
                )
            emit(6, step6_title, status_kind, detail)
            return result
        else:
            msg = (
                f"Giá trị đọc lại không khớp: profile={cur.get('active_profile')}, "
                f"server={cur.get('current_server')}:{cur.get('current_port')}"
            )
            emit(6, step6_title, "warn", msg)
            result.error = msg
            return result

        return result

    except subprocess.TimeoutExpired:
        msg = f"Quá thời gian thực thi lệnh ADB trên {serial}."
        emit(len(result.steps) or 1, "Lỗi timeout", "error", msg)
        result.error = msg
        return result
    except Exception as exc:
        msg = f"Lỗi không mong đợi: {exc}"
        emit(len(result.steps) or 1, "Lỗi thực thi", "error", msg)
        result.error = msg
        return result


def _build_cli() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Cấu hình SOCKS5 cho SocksDroid qua ADB (Root).")
    parser.add_argument("--list", action="store_true", help="Liệt kê thiết bị ADB, trạng thái root và proxy hiện tại.")
    parser.add_argument("--serial", nargs="+", help="Danh sách serial thiết bị cần cấu hình.")
    parser.add_argument("--all", action="store_true", help="Áp dụng cho tất cả thiết bị có Root OK & SocksDroid.")
    parser.add_argument("--profile", default="Proxy_PC", help="Tên profile (mặc định: Proxy_PC).")
    parser.add_argument("--ip", help="Server IP proxy.")
    parser.add_argument("--port", type=int, help="Port proxy.")
    parser.add_argument("--user", default="", help="Username (để trống nếu không auth).")
    parser.add_argument("--password", "--pass", dest="password", default="", help="Password (để trống nếu không auth).")
    parser.add_argument("--dns", default="8.8.8.8", help="DNS server (mặc định: 8.8.8.8).")
    parser.add_argument("--dns-port", type=int, default=53, help="DNS port (mặc định: 53).")
    parser.add_argument("--ipv6", action="store_true", help="Bật IPv6 proxy.")
    parser.add_argument("--no-udp", action="store_true", help="Tắt UDP proxy.")
    parser.add_argument("--no-auto-connect", action="store_true", help="Tắt tự động kết nối.")
    return parser


def main() -> int:
    parser = _build_cli()
    args = parser.parse_args()

    if args.list:
        devices = list_adb_devices()
        print(f"Tìm thấy {len(devices)} thiết bị:")
        for d in devices:
            root_txt = "ROOT OK" if d.rooted else f"NO ROOT ({d.root_detail})"
            pkg_txt = "SocksDroid OK" if d.socksdroid_installed else "Thiếu SocksDroid"
            proxy_txt = (
                f"{d.active_profile} -> {d.current_server}:{d.current_port} (auth={d.current_auth})"
                if d.current_server
                else "Chưa đọc được proxy"
            )
            print(f"  - {d.serial} [{d.model or d.device or d.state}] | {root_txt} | {pkg_txt} | {proxy_txt}")
        return 0

    if args.serial or args.all:
        if not args.ip or not args.port:
            parser.error("Cần truyền --ip và --port khi cấu hình thiết bị.")
        cfg = ProxyConfig(
            profile_name=args.profile,
            server_ip=args.ip,
            server_port=args.port,
            username=args.user,
            password=args.password,
            dns_server=args.dns,
            dns_port=args.dns_port,
            ipv6=args.ipv6,
            udp=not args.no_udp,
            auto_connect=not args.no_auto_connect,
        )
        cfg.validate()

        targets: list[str]
        if args.all:
            devs = list_adb_devices()
            targets = [d.serial for d in devs if d.rooted and d.socksdroid_installed]
        else:
            targets = args.serial

        if not targets:
            print("Không có thiết bị hợp lệ để cấu hình.")
            return 1

        def _print_step(serial: str, s: StepLog) -> None:
            print(f"[{serial}] [{s.timestamp}] Bước {s.step} ({s.status}): {s.title} - {s.detail}")

        ok_count = 0
        with ThreadPoolExecutor(max_workers=min(8, len(targets))) as pool:
            futs = [
                pool.submit(
                    configure_device,
                    s,
                    cfg,
                    lambda entry, ser=s: _print_step(ser, entry),
                )
                for s in targets
            ]
            for fut in as_completed(futs):
                res = fut.result()
                if res.success:
                    ok_count += 1
        print(f"Hoàn tất: {ok_count}/{len(targets)} thiết bị thành công.")
        return 0 if ok_count == len(targets) else 1

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
