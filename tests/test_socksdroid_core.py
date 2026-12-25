"""Unit tests for socksdroid_core (no live device mutations, no backup writes)."""

from __future__ import annotations

from pathlib import Path
import socket
import struct
import subprocess
import threading
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import socksdroid_core as sc


class TestSocksDroidCore(unittest.TestCase):
    def test_parse_adb_devices_custom_header(self) -> None:
        raw = (
            "List of devices attached // CustomADB [ total: 2 | usb: 0 | lan: 2 | onl: 2 | off: 0 | rec: 0 | other: 0 ] //\n"
            "192.0.2.10:5555        device product:felix model:Pixel_Fold device:felix transport_id:13\n"
            "192.0.2.11:5555        device product:dm1qxxx model:SM_S911B device:dm1q transport_id:14\n"
            "192.0.2.99:5555        offline transport_id:15\n"
            "emulator-5554          unauthorized transport_id:16\n"
        )
        devices = sc.parse_adb_devices_output(raw)
        self.assertEqual(len(devices), 4)
        self.assertEqual(devices[0]["serial"], "192.0.2.10:5555")
        self.assertEqual(devices[0]["model"], "Pixel_Fold")
        self.assertEqual(devices[0]["state"], "device")
        self.assertEqual(devices[1]["model"], "SM_S911B")
        self.assertEqual(devices[2]["state"], "offline")
        self.assertEqual(devices[3]["state"], "unauthorized")

    def test_pref_prefix(self) -> None:
        self.assertEqual(sc.pref_prefix("Proxy_PC"), "Proxy__PC")
        self.assertEqual(sc.pref_prefix("My Proxy"), "My_Proxy")
        self.assertEqual(sc.pref_prefix("Default"), "Default")
        self.assertEqual(sc.pref_prefix("A_B C"), "A__B_C")

    def test_parse_proxy_string(self) -> None:
        self.assertEqual(
            sc.parse_proxy_string("1.2.3.4:1080"),
            {"server_ip": "1.2.3.4", "server_port": 1080, "username": "", "password": ""},
        )
        self.assertEqual(
            sc.parse_proxy_string("1.2.3.4:35041:user1:pass1"),
            {"server_ip": "1.2.3.4", "server_port": 35041, "username": "user1", "password": "pass1"},
        )
        self.assertEqual(
            sc.parse_proxy_string("1.2.3.4:35041:user1:pa:ss:word"),
            {"server_ip": "1.2.3.4", "server_port": 35041, "username": "user1", "password": "pa:ss:word"},
        )
        self.assertEqual(
            sc.parse_proxy_string("socks5://u%401:p%3A2@10.0.0.1:9050"),
            {"server_ip": "10.0.0.1", "server_port": 9050, "username": "u@1", "password": "p:2"},
        )
        self.assertEqual(
            sc.parse_proxy_string("alice:secret@192.168.1.5:1088"),
            {"server_ip": "192.168.1.5", "server_port": 1088, "username": "alice", "password": "secret"},
        )
        for bad in ["", "1.2.3.4", "1.2.3.4:abc", "1.2.3.4:99999", "onlytext"]:
            with self.assertRaises(ValueError):
                sc.parse_proxy_string(bad)

    def test_build_preferences_xml_auth_and_escape(self) -> None:
        existing = """<?xml version='1.0' encoding='utf-8' standalone='yes' ?>
<map>
    <boolean name="custom_extra" value="true" />
    <string name="server_ip">old.ip</string>
</map>
"""
        cfg_auth = sc.ProxyConfig(
            profile_name="Proxy_PC",
            server_ip="10.20.30.40",
            server_port=1080,
            username="u&<1>",
            password='p"2\'',
            dns_server="8.8.8.8",
            dns_port=53,
            ipv6=False,
            udp=True,
            auto_connect=True,
        )
        xml_out = sc.build_preferences_xml(cfg_auth, existing)
        root = ET.fromstring(xml_out)
        by_name = {c.attrib["name"]: c for c in root}

        self.assertEqual(len(by_name), 17)
        self.assertEqual(by_name["custom_extra"].attrib["value"], "true")
        self.assertEqual(by_name["profile"].text, "Proxy_PC")
        self.assertEqual(by_name["server_ip"].text, "10.20.30.40")
        self.assertEqual(by_name["server_port"].text, "1080")
        self.assertEqual(by_name["auth_userpw"].attrib["value"], "true")
        self.assertEqual(by_name["auth_username"].text, "u&<1>")
        self.assertEqual(by_name["auth_password"].text, 'p"2\'')
        self.assertEqual(by_name["adv_dns"].text, "8.8.8.8")
        self.assertEqual(by_name["adv_dns_port"].text, "53")
        self.assertEqual(by_name["ipv6_proxy"].attrib["value"], "false")
        self.assertEqual(by_name["udp_proxy"].attrib["value"], "true")
        self.assertEqual(by_name["adv_auto_connect"].attrib["value"], "true")

        cfg_noauth = sc.ProxyConfig(profile_name="Proxy_PC", server_ip="10.0.0.2", server_port=8080)
        root2 = ET.fromstring(sc.build_preferences_xml(cfg_noauth))
        by_name2 = {c.attrib["name"]: c for c in root2}
        self.assertEqual(by_name2["auth_userpw"].attrib["value"], "false")
        self.assertEqual(by_name2["auth_username"].text, None)

    def test_build_profile_xml_preserves_and_deduplicates(self) -> None:
        existing = """<?xml version='1.0' encoding='utf-8' standalone='yes' ?>
<map>
    <string name="Defaultserver">203.0.113.10</string>
    <string name="Defaultpassword">demo_pass_123</string>
    <int name="Defaultport" value="35041" />
    <boolean name="Defaultuserpw" value="true" />
    <string name="Defaultusername">demo_user</string>
</map>
"""
        cfg = sc.ProxyConfig(
            profile_name="Proxy_PC",
            server_ip="1.2.3.4",
            server_port=1080,
            username="alice",
            password="bob",
            dns_server="8.8.8.8",
            dns_port=53,
            ipv6=False,
            udp=True,
            auto_connect=True,
        )
        first_xml = sc.build_profile_xml(cfg, existing)
        root = ET.fromstring(first_xml)
        by_name = {c.attrib["name"]: c for c in root}

        self.assertEqual(by_name["Defaultserver"].text, "203.0.113.10")
        self.assertEqual(by_name["Defaultport"].tag, "int")
        self.assertEqual(by_name["last_profile"].text, "Proxy_PC")
        self.assertEqual(by_name["profile"].text, "Proxy_PC")
        self.assertEqual(by_name["Proxy__PCserver"].text, "1.2.3.4")
        self.assertEqual(by_name["Proxy__PCport"].tag, "int")
        self.assertEqual(by_name["Proxy__PCport"].attrib["value"], "1080")
        self.assertEqual(by_name["Proxy__PCdns_port"].tag, "int")
        self.assertEqual(by_name["Proxy__PCdns_port"].attrib["value"], "53")
        self.assertEqual(by_name["Proxy__PCuserpw"].attrib["value"], "true")
        self.assertEqual(by_name["Proxy__PCipv6"].attrib["value"], "false")
        self.assertEqual(by_name["Proxy__PCudp"].attrib["value"], "true")
        self.assertEqual(by_name["Proxy__PCauto"].attrib["value"], "true")

        cfg2 = sc.ProxyConfig(profile_name="Proxy_PC", server_ip="5.6.7.8", server_port=2080)
        second_xml = sc.build_profile_xml(cfg2, first_xml)
        root2 = ET.fromstring(second_xml)
        by_name2 = {c.attrib["name"]: c for c in root2}
        self.assertEqual(by_name2["profile"].text, "Proxy_PC")
        self.assertEqual(by_name2["Proxy__PCserver"].text, "5.6.7.8")
        self.assertEqual(by_name2["Proxy__PCport"].attrib["value"], "2080")
        self.assertEqual(by_name2["Proxy__PCuserpw"].attrib["value"], "false")

    def test_extract_current_proxy_port_fallback(self) -> None:
        prof = """<map><string name="Defaultserver">proxy.example.com</string><boolean name="Defaultuserpw" value="true" /></map>"""
        prefs = """<map><string name="server_ip">proxy.example.com</string><string name="server_port">1080</string></map>"""
        cur = sc._extract_current_proxy(prefs, prof)
        self.assertEqual(cur["current_server"], "proxy.example.com")
        self.assertEqual(cur["current_port"], 1080)
        self.assertTrue(cur["current_auth"])

    def _run_configure_mocked(self, dir_exists: bool) -> tuple[sc.ConfigResult, list[list[str]], list[str]]:
        cfg = sc.ProxyConfig(
            profile_name="Proxy_PC",
            server_ip="12.34.56.78",
            server_port=1080,
            username="u",
            password="p",
        )
        adb_calls: list[list[str]] = []
        su_calls: list[str] = []
        dir_state = {"exists": dir_exists}

        verified_profile = sc.build_profile_xml(cfg)
        verified_prefs = sc.build_preferences_xml(cfg)
        read_count = {"cat_prefs": 0, "cat_prof": 0}

        def fake_adb(serial, args, timeout=20):
            adb_calls.append(args)
            if args == ["get-state"]:
                return subprocess.CompletedProcess(args, 0, "device\n", "")
            if args == ["shell", "pm", "path", sc.PACKAGE_NAME]:
                return subprocess.CompletedProcess(args, 0, "package:/data/app/x/base.apk\n", "")
            if args[:3] == ["shell", "monkey", "-p"] or args[:4] == ["shell", "am", "start", "-n"]:
                dir_state["exists"] = True
                return subprocess.CompletedProcess(args, 0, "Starting: Intent\n", "")
            if args == ["shell", "ip addr show tun0 2>/dev/null"]:
                return subprocess.CompletedProcess(args, 0, "10: tun0: <POINTOPOINT,UP>\n    inet 26.26.26.1/24\n", "")
            if args == ["shell", "pidof", sc.PACKAGE_NAME]:
                return subprocess.CompletedProcess(args, 0, "12345\n", "")
            if args[:3] == ["shell", "logcat", "-d"]:
                return subprocess.CompletedProcess(args, 0, "I/ActivityManager: Displayed net.typeblog.socks\n", "")
            return subprocess.CompletedProcess(args, 0, "", "")

        def fake_su(serial, cmd, timeout=20):
            su_calls.append(cmd)
            if cmd == "id":
                return subprocess.CompletedProcess(cmd, 0, "uid=0(root) gid=0(root)\n", "")
            if "test -d" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "EXISTS\n" if dir_state["exists"] else "MISSING\n", "")
            if cmd.startswith("stat -c"):
                return subprocess.CompletedProcess(cmd, 0, "10135:10135\n", "")
            if cmd == f"cat {sc.PREFS_XML_PATH}":
                read_count["cat_prefs"] += 1
                if read_count["cat_prefs"] == 1:
                    return subprocess.CompletedProcess(cmd, 0, '<map><string name="server_ip">1.1.1.1</string></map>', "")
                return subprocess.CompletedProcess(cmd, 0, verified_prefs, "")
            if cmd == f"cat {sc.PROFILE_XML_PATH}":
                read_count["cat_prof"] += 1
                if read_count["cat_prof"] == 1:
                    return subprocess.CompletedProcess(cmd, 0, "<map></map>", "")
                return subprocess.CompletedProcess(cmd, 0, verified_profile, "")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with (
            patch.object(sc, "_run_adb", side_effect=fake_adb),
            patch.object(sc, "_run_su", side_effect=fake_su),
            patch.object(sc.time, "sleep") as mock_sleep,
        ):
            res = sc.configure_device("192.0.2.10:5555", cfg)
            if not dir_exists:
                mock_sleep.assert_any_call(2.0)
        return res, adb_calls, su_calls

    def test_configure_device_6_steps_no_backup_existing_dir(self) -> None:
        backups_dir = Path(__file__).resolve().parent.parent / "backups"
        res, adb_calls, su_calls = self._run_configure_mocked(dir_exists=True)
        self.assertTrue(res.success, msg=str(res.error))
        self.assertEqual(res.verified_server, "12.34.56.78")
        self.assertEqual(res.verified_port, 1080)
        self.assertEqual(max(s.step for s in res.steps), 6)
        self.assertFalse(hasattr(res, "backup_dir"))
        self.assertFalse(backups_dir.exists())
        self.assertTrue(any(a == ["shell", "am", "force-stop", sc.PACKAGE_NAME] for a in adb_calls))
        self.assertTrue(any("chown 10135:10135" in c and "chmod 660" in c for c in su_calls))
        self.assertTrue(any("appops set net.typeblog.socks ACTIVATE_VPN allow" in c for c in su_calls))
        self.assertTrue(any("am start-foreground-service -n net.typeblog.socks/.SocksVpnService" in c for c in su_calls))
        self.assertTrue(any(a == ["shell", "ip addr show tun0 2>/dev/null"] for a in adb_calls))
        self.assertTrue(any(a[:3] == ["shell", "rm", "-f"] for a in adb_calls))
        monkey_calls = [a for a in adb_calls if a[:3] == ["shell", "monkey", "-p"]]
        self.assertEqual(len(monkey_calls), 0)

    def test_configure_device_missing_dir_triggers_monkey(self) -> None:
        res, adb_calls, _ = self._run_configure_mocked(dir_exists=False)
        self.assertTrue(res.success, msg=str(res.error))
        self.assertEqual(max(s.step for s in res.steps), 6)
        monkey_calls = [a for a in adb_calls if a[:3] == ["shell", "monkey", "-p"]]
        self.assertEqual(len(monkey_calls), 1)

    def test_build_start_vpn_cmd(self) -> None:
        cfg_auth = sc.ProxyConfig(
            profile_name="Proxy_PC",
            server_ip="1.2.3.4",
            server_port=1080,
            username="user name",
            password="p'a$s w",
            udp=True,
            udp_gw="127.0.0.1:7300",
        )
        cmd = sc._build_start_vpn_cmd(cfg_auth, foreground=True)
        self.assertIn("am start-foreground-service -n net.typeblog.socks/.SocksVpnService", cmd)
        self.assertIn("--es SOCKSSERV 1.2.3.4", cmd)
        self.assertIn("--ei SOCKSPORT 1080", cmd)
        self.assertIn("--es SOCKSUNAME 'user name'", cmd)
        self.assertIn("--es SOCKSPASSWD", cmd)
        self.assertIn("--es SOCKSUDPGW 127.0.0.1:7300", cmd)

        cfg_no_auth_no_udp = sc.ProxyConfig(
            profile_name="Proxy_PC",
            server_ip="5.6.7.8",
            server_port=8080,
            udp=False,
        )
        cmd2 = sc._build_start_vpn_cmd(cfg_no_auth_no_udp, foreground=False)
        self.assertIn("am startservice -n net.typeblog.socks/.SocksVpnService", cmd2)
        self.assertNotIn("SOCKSUNAME", cmd2)
        self.assertNotIn("SOCKSPASSWD", cmd2)
        self.assertNotIn("SOCKSUDPGW", cmd2)

    def test_parse_ui_node_center(self) -> None:
        ui_xml = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node resource-id="net.typeblog.socks:id/switch_action_button" checked="false" bounds="[800,100][920,160]" />
  <node resource-id="android:id/button1" checked="false" bounds="[600,900][760,980]" />
</hierarchy>"""
        self.assertEqual(
            sc._parse_ui_node_center(ui_xml, "net.typeblog.socks:id/switch_action_button", require_unchecked=True),
            (860, 130),
        )
        self.assertEqual(
            sc._parse_ui_node_center(ui_xml, "android:id/button1"),
            (680, 940),
        )
        ui_checked = ui_xml.replace('checked="false"', 'checked="true"', 1)
        self.assertIsNone(
            sc._parse_ui_node_center(ui_checked, "net.typeblog.socks:id/switch_action_button", require_unchecked=True)
        )

    def test_start_vpn_ui_fallback(self) -> None:
        cfg = sc.ProxyConfig(profile_name="Proxy_PC", server_ip="1.2.3.4", server_port=1080)
        ui_switch = '<hierarchy><node resource-id="net.typeblog.socks:id/switch_action_button" checked="false" bounds="[800,100][900,150]" /></hierarchy>'
        ui_dialog = '<hierarchy><node resource-id="android:id/button1" checked="false" bounds="[500,800][600,860]" /></hierarchy>'
        state = {"tapped_ok": False, "dump_n": 0}
        adb_calls: list[list[str]] = []

        def fake_adb(serial, args, timeout=20):
            adb_calls.append(args)
            if args == ["shell", "ip addr show tun0 2>/dev/null"]:
                if state["tapped_ok"]:
                    return subprocess.CompletedProcess(args, 0, "inet 26.26.26.1/24\n", "")
                return subprocess.CompletedProcess(args, 1, "", "")
            if args == ["shell", "cat", sc.TMP_UI_DUMP_PATH]:
                state["dump_n"] += 1
                return subprocess.CompletedProcess(args, 0, ui_switch if state["dump_n"] == 1 else ui_dialog, "")
            if args[:4] == ["shell", "input", "tap", "550"]:
                state["tapped_ok"] = True
            return subprocess.CompletedProcess(args, 0, "", "")

        with (
            patch.object(sc, "_run_adb", side_effect=fake_adb),
            patch.object(sc, "_run_su", return_value=subprocess.CompletedProcess([], 0, "", "")),
            patch.object(sc.time, "sleep"),
        ):
            ok, msg = sc.start_vpn_service("192.0.2.11:5555", cfg)

        self.assertTrue(ok, msg=msg)
        self.assertIn("UI", msg)
        self.assertIn(["shell", "input", "tap", "850", "125"], adb_calls)
        self.assertIn(["shell", "input", "tap", "550", "830"], adb_calls)

    def test_parse_proxy_lines_txt_and_csv(self) -> None:
        text = """
        # comment line
        host,port,username,password
        1.2.3.4:1080
        5.6.7.8:35041:u1:p1
        9.10.11.12,8080,u2,p2
        13.14.15.16,9090
        socks5://u3:p3@17.18.19.20:1080
        bad_line_here
        """
        parsed, errors = sc.parse_proxy_lines(text)
        self.assertEqual(len(parsed), 5)
        self.assertEqual(len(errors), 1)
        self.assertEqual(parsed[2], {"server_ip": "9.10.11.12", "server_port": 8080, "username": "u2", "password": "p2", "line": 6, "raw": "9.10.11.12,8080,u2,p2"})
        self.assertEqual(parsed[3]["server_ip"], "13.14.15.16")
        self.assertEqual(parsed[3]["username"], "")

    def test_check_device_ip_mocked(self) -> None:
        with patch.object(sc, "_run_adb", return_value=subprocess.CompletedProcess([], 0, "198.51.100.42\n", "")):
            ok, val = sc.check_device_ip("192.0.2.10:5555")
            self.assertTrue(ok)
            self.assertEqual(val, "198.51.100.42")

        with patch.object(sc, "_run_adb", return_value=subprocess.CompletedProcess([], 1, "not an ip", "timeout")):
            ok, val = sc.check_device_ip("192.0.2.10:5555")
            self.assertFalse(ok)
            self.assertIn("timeout", val)

    def test_check_proxy_from_pc_mocked(self) -> None:
        # Spin up a tiny local fake SOCKS5 server (supports no-auth & user/pass)
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        srv.bind(("127.0.0.1", 0))
        srv.listen(2)
        port = srv.getsockname()[1]

        def handle(require_auth: bool) -> None:
            conn, _ = srv.accept()
            with conn:
                hdr = conn.recv(2)
                conn.recv(hdr[1])  # methods
                if require_auth:
                    conn.sendall(b"\x05\x02")
                    ver = conn.recv(1)
                    ulen = conn.recv(1)[0]
                    user = conn.recv(ulen).decode()
                    plen = conn.recv(1)[0]
                    pw = conn.recv(plen).decode()
                    assert ver == b"\x01" and user == "alice" and pw == "secret"
                    conn.sendall(b"\x01\x00")
                else:
                    conn.sendall(b"\x05\x00")
                req = conn.recv(4)
                assert req[:3] == b"\x05\x01\x00"
                dlen = conn.recv(1)[0]
                conn.recv(dlen + 2)
                conn.sendall(b"\x05\x00\x00\x01\x00\x00\x00\x00" + struct.pack("!H", 80))
                conn.recv(1024)
                conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 7\r\n\r\n1.2.3.4")

        try:
            t1 = threading.Thread(target=handle, args=(True,), daemon=True)
            t1.start()
            r1 = sc.check_proxy_from_pc({"server_ip": "127.0.0.1", "server_port": port, "username": "alice", "password": "secret"}, timeout=3.0)
            t1.join(timeout=3.0)
            self.assertTrue(r1["ok"], msg=str(r1))
            self.assertEqual(r1["ip"], "1.2.3.4")

            t2 = threading.Thread(target=handle, args=(False,), daemon=True)
            t2.start()
            r2 = sc.check_proxy_from_pc({"server_ip": "127.0.0.1", "server_port": port}, timeout=3.0)
            t2.join(timeout=3.0)
            self.assertTrue(r2["ok"], msg=str(r2))
            self.assertEqual(r2["ip"], "1.2.3.4")
        finally:
            srv.close()


if __name__ == "__main__":
    unittest.main()
