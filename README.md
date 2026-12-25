# ADB Proxy Manager — SocksDroid (Root)

Công cụ desktop Windows (kèm CLI) giúp **tự động cấu hình và bật SOCKS5 proxy hàng loạt** cho ứng dụng **SocksDroid** (`net.typeblog.socks`) trên nhiều thiết bị Android đã root thông qua ADB (USB hoặc Wi-Fi).

Ứng dụng được viết hoàn toàn bằng **Python Standard Library** (`tkinter` / `ttk`, `socket`, `subprocess`, `xml.etree.ElementTree`) — không cần cài thêm thư viện bên thứ ba để chạy từ mã nguồn.

---

## Giao diện phần mềm

### Cửa sổ chính (Quản lý & điều khiển hàng loạt 22 thiết bị)

![Giao diện chính ADB Proxy Manager](docs/images/main-window.jpg)

### Hộp thoại Gán hàng loạt Proxy (TXT/CSV)

![Hộp thoại Gán hàng loạt Proxy TXT/CSV](docs/images/bulk-assign.jpg)

---

## Tính năng chính

- **Cấu hình hàng loạt đa luồng qua ADB**: chọn nhiều thiết bị cùng lúc và tùy chỉnh số luồng chạy song song (`Luồng`).
- **Đồng bộ đầy đủ 2 file XML của SocksDroid v1.0.3**:
  - `net.typeblog.socks_preferences.xml` (giao diện cấu hình, tự động bật/tắt `auth_userpw` khi có Username/Password).
  - `profile.xml` (nguồn dữ liệu gốc được `ProfileManager` tải khi khởi động, giữ nguyên các profile khác trên máy).
  - Không ghi file backup cấu hình cũ ra ổ đĩa.
- **Tự động bật dịch vụ VPN sau khi cấu hình** (không cần chạm tay vào công tắc trên điện thoại):
  - Ưu tiên cấp quyền `ACTIVATE_VPN` bằng `appops` qua root và khởi động trực tiếp `net.typeblog.socks/.SocksVpnService` (hoạt động cả khi tắt/khóa màn hình).
  - Tự động dự phòng thao tác UI (`uiautomator dump` + `input tap` công tắc `switch_action_button` và popup xác nhận VPN nếu `tun0` chưa lên).
- **Điều khiển trực tiếp trên thanh công cụ**: `Config Proxy`, `Bật Proxy`, `Tắt Proxy` (dọn cả `libtun2socks.so` / `libpdnsd.so` và `force-stop`).
- **Công cụ kiểm tra tích hợp**:
  - `Kiểm tra IP`: lấy IP đầu ra thực tế trực tiếp từ điện thoại (`curl` / `wget`).
  - `Kiểm tra Proxy (PC)`: kiểm tra trạng thái LIVE/DIE, IP đầu ra và ping (ms) của danh sách SOCKS5 ngay trên PC bằng socket thuần (hỗ trợ cả có và không auth).
  - `Gán hàng loạt (TXT/CSV)`: gán 1-1 mỗi thiết bị một proxy riêng từ file `.txt`/`.csv` hoặc clipboard, có xem trước ánh xạ và tùy chọn lặp danh sách.
  - `Xem XML`: đọc trực tiếp `net.typeblog.socks_preferences.xml` và `profile.xml` trên thiết bị.
- **Giao diện Dark Theme đồng bộ thanh tiêu đề Windows**: hỗ trợ Win32 DWM dark title bar, tự động cân chỉnh kích thước theo DPI cao và hỗ trợ cuộn chuột.

---

## Yêu cầu hệ thống

- **PC**: Windows 10 / 11
- **ADB (`platform-tools`)**: đã cài đặt và thêm vào biến môi trường `PATH`
- **Thiết bị Android**:
  - Đã bật USB Debugging hoặc ADB over Wi-Fi (`adb connect <ip>:5555`)
  - Đã **root** (Magisk / `su`) và cấp quyền Superuser cho Shell
  - Đã cài ứng dụng **SocksDroid** (`net.typeblog.socks`)
- **Python 3.10+** (nếu chạy từ mã nguồn hoặc tự build `.exe`)

---

## Hướng dẫn sử dụng

### 1. Chạy từ mã nguồn

```powershell
python desktop_app.py
```

### 2. Tự đóng gói file `.exe` độc lập

```powershell
python -m pip install pyinstaller
.\build_exe.bat
```

Sau khi build xong, file thực thi `SocksDroidProxyManager.exe` sẽ nằm tại thư mục gốc dự án.

> **Lưu ý khi phát hành trên GitHub:** file `.exe`, `build/`, `dist/`, `*.spec` đã được ẩn trong `.gitignore`. Nên đính kèm `SocksDroidProxyManager.exe` trong mục **GitHub Releases** thay vì commit trực tiếp vào repository.

### 3. Sử dụng qua dòng lệnh (CLI)

```powershell
# Liệt kê thiết bị ADB, trạng thái Root và proxy hiện tại
python socksdroid_core.py --list

# Áp dụng cho một hoặc nhiều thiết bị cụ thể
python socksdroid_core.py --serial 192.0.2.10:5555 192.0.2.11:5555 --ip 203.0.113.10 --port 1080 --user myuser --pass mypass

# Áp dụng cho tất cả thiết bị đã sẵn sàng (Root OK + đã cài SocksDroid)
python socksdroid_core.py --all --profile Proxy_PC --ip 203.0.113.10 --port 1080 --dns 8.8.8.8 --dns-port 53
```

---

## Định dạng Proxy được hỗ trợ

- `ip:port`
- `ip:port:username:password` (hỗ trợ dấu `:` trong mật khẩu)
- `username:password@ip:port`
- `socks5://username:password@ip:port` (và `socks5://ip:port`)
- File **CSV**: `ip,port` hoặc `ip,port,username,password` (tự động bỏ qua dòng tiêu đề và dòng `#` comment)

---

## Quy trình 6 bước khi áp dụng Proxy

1. Kiểm tra trạng thái ADB (`device`), quyền root (`su -c id`) và gói `net.typeblog.socks`.
2. Kiểm tra thư mục `/data/data/net.typeblog.socks/shared_prefs/` (khởi tạo nếu thiếu) và lấy `UID:GID`.
3. Đọc schema XML hiện tại trong bộ nhớ và sinh cả 2 file XML mới (`net.typeblog.socks_preferences.xml` & `profile.xml`).
4. Dừng SocksDroid và tiến trình cũ (`libtun2socks.so`, `libpdnsd.so`), đẩy file tạm qua `/sdcard` và copy đè bằng `su`.
5. Khôi phục quyền `chown <uid>:<gid>`, `chmod 771` (thư mục) / `chmod 660` (file XML) và `restorecon`.
6. Xóa file tạm, tự động bật VPN (`SocksVpnService` / fallback công tắc UI), xác minh lại cấu hình và kiểm tra log crash.

---

## Cấu trúc dự án

```text
.
├── desktop_app.py              # Giao diện Windows Desktop (tkinter + DWM dark title bar)
├── socksdroid_core.py          # Lõi ADB, XML SocksDroid, auto-start VPN, SOCKS5 checker & CLI
├── build_exe.bat               # Script đóng gói EXE bằng PyInstaller
├── docs/
│   └── images/
│       ├── main-window.jpg     # Ảnh chụp giao diện chính
│       └── bulk-assign.jpg     # Ảnh chụp hộp thoại gán hàng loạt (TXT/CSV)
├── tests/
│   └── test_socksdroid_core.py # Bộ unit tests (không tác động thiết bị thật)
├── .gitignore
└── README.md
```

---

## Chạy kiểm thử (Unit Tests)

```powershell
python -m unittest discover -s tests -v
```

---

## Bảo mật & Quyền riêng tư

File `.gitignore` đã được cấu hình để loại trừ các thông tin nhạy cảm và file tạm cục bộ khỏi Git:
- Preset và danh sách proxy cá nhân: `presets.json`, `*.txt` (trừ `requirements.txt`), `*.csv`, `*.xml`, `.env`, `.env.*`, `backups/`
- File build và thực thi: `build/`, `dist/`, `*.exe`, `*.spec`, `*.log`
- Cache Python & cấu hình IDE/OS: `__pycache__/`, `*.pyc`, `.venv/`, `.vscode/`, `.idea/`, `Thumbs.db`, `.DS_Store`

Toàn bộ dữ liệu test trong `tests/test_socksdroid_core.py` chỉ sử dụng địa chỉ/tài khoản giả lập (chuẩn RFC 5737 / `example.com`).
