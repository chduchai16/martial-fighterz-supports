"""
Module FastCapture: Quản lý chụp màn hình tốc độ cao và gửi input tap.
Tự động tìm kiếm file adb.exe từ adbutils hoặc từ thư mục cài đặt MuMu / LDPlayer nếu chưa có trong PATH.
"""
import ctypes
from ctypes import wintypes
import logging
from pathlib import Path
import random
import shutil
import subprocess
import threading
import time
from typing import List, Optional, Tuple

import cv2
import numpy as np

logger = logging.getLogger("GameBot.Capture")

# Cờ ngăn mở cửa sổ cmd đen khi gọi subprocess trong môi trường GUI
CREATE_NO_WINDOW = 0x08000000

# Win32 GDI / User32 constants cho chụp trực tiếp cửa sổ MuMu Player
_PW_RENDERFULLCONTENT = 2
_DIB_RGB_COLORS = 0
_BI_RGB = 0


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [
        ("bmiHeader", _BITMAPINFOHEADER),
        ("bmiColors", wintypes.DWORD * 3),
    ]


def find_adb_executable() -> str:
    """Tự động tìm đường dẫn tới file adb.exe."""
    # 1. Kiểm tra sys._MEIPASS khi chạy EXE PyInstaller
    import sys
    if getattr(sys, "frozen", False):
        meipass = Path(sys._MEIPASS)
        possible = [
            meipass / "adbutils" / "binaries" / "adb.exe",
            meipass / "adb.exe",
        ]
        for p in possible:
            if p.exists():
                return str(p)

    # 2. Kiểm tra từ thư viện adbutils (khi chạy mã nguồn hoặc nếu adbutils resolve được)
    try:
        import adbutils
        p = adbutils.adb_path()
        if p and Path(p).exists():
            return str(p)
    except Exception:
        pass

    # 3. Kiểm tra PATH hệ thống
    adb_in_path = shutil.which("adb")
    if adb_in_path:
        return adb_in_path

    # 4. Quét các thư mục cài đặt phổ biến của MuMu Player và LDPlayer trên Windows
    candidate_paths = [
        r"C:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe",
        r"C:\Program Files\Netease\MuMuPlayerGlobal-12.0\shell\adb.exe",
        r"C:\Program Files (x86)\Netease\MuMuPlayer-12.0\shell\adb.exe",
        r"D:\Program Files\Netease\MuMuPlayer-12.0\shell\adb.exe",
        r"D:\Program Files\Netease\MuMuPlayerGlobal-12.0\shell\adb.exe",
        r"C:\Program Files\Netease\MuMu\emulator\nemu\vmonitor\bin\adb_server.exe",
        r"C:\LDPlayer\LDPlayer9\adb.exe",
        r"D:\LDPlayer\LDPlayer9\adb.exe",
        r"C:\Program Files\LDPlayer\LDPlayer9\adb.exe",
        r"D:\Program Files\LDPlayer\LDPlayer9\adb.exe",
    ]
    for p in candidate_paths:
        if Path(p).exists():
            return p

    return "adb"  # Mặc định gọi adb


class FastCapture:
    def __init__(self, device_serial: Optional[str] = None, max_fps: int = 60, bitrate: int = 8000000):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass
        self.device_serial = device_serial
        self.max_fps = max_fps
        self.bitrate = bitrate
        self.adb_bin = find_adb_executable()
        self._running = False
        self._explicitly_stopped = False
        self._shell_proc: Optional[subprocess.Popen] = None
        self._latest_frame: Optional[np.ndarray] = None
        self._latest_frame_time: float = 0.0
        self._capture_thread: Optional[threading.Thread] = None
        self._frame_lock = threading.Lock()
        self._gdi_lock = threading.Lock()
        self._gdi_cache: Optional[dict] = None
        self._mumu_hwnd: Optional[int] = None
        self._capture_mode: str = ""
        self._android_size: Optional[Tuple[int, int]] = None

    def _run_adb(self, args: List[str], timeout: float = 3.0) -> subprocess.CompletedProcess:
        """Chạy lệnh adb an toàn với executable đã xác định."""
        cmd = [self.adb_bin]
        if self.device_serial and args and args[0] not in ("devices", "connect", "start-server", "kill-server"):
            cmd.extend(["-s", self.device_serial])
        cmd.extend(args)
        return subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=CREATE_NO_WINDOW)

    def _get_connected_devices(self) -> List[str]:
        """Lấy danh sách thiết bị ADB đang ở trạng thái 'device'."""
        try:
            res = self._run_adb(["devices"], timeout=2.5)
            if res.returncode != 0:
                return []
            lines = [l.strip() for l in res.stdout.decode("utf-8", errors="ignore").split("\n")[1:] if l.strip()]
            devices = [l.split()[0] for l in lines if "\tdevice" in l]
            return devices
        except Exception:
            return []

    def _init_persistent_shell(self):
        """Khởi tạo một tiến trình ADB Shell duy nhất và duy trì xuyên suốt vòng đời bot."""
        if self._shell_proc is not None and self._shell_proc.poll() is None:
            return

        cmd = [self.adb_bin]
        if self.device_serial:
            cmd.extend(["-s", self.device_serial])
        cmd.extend(["shell"])

        try:
            self._shell_proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                bufsize=0,  # Không đệm, gửi dữ liệu đi ngay lập tức
                creationflags=CREATE_NO_WINDOW
            )
            time.sleep(0.15)  # Đợi tiến trình adb shell sẵn sàng nhận lệnh đầu tiên
            logger.info("⚡ Đã kích hoạt kết nối Persistent ADB Shell xuyên suốt (Độ trễ tap < 5ms)!")
        except Exception as e:
            logger.warning(f"Không thể mở Persistent Shell ({e}), sẽ fallback về subprocess thường.")
            self._shell_proc = None

    def _send_shell_cmd(self, command: str):
        """Gửi lệnh trực tiếp vào pipe của Persistent Shell."""
        if self._shell_proc is None or self._shell_proc.poll() is not None:
            self._init_persistent_shell()

        if self._shell_proc and self._shell_proc.stdin:
            try:
                line = (command.strip() + "\n").encode("utf-8")
                self._shell_proc.stdin.write(line)
                self._shell_proc.stdin.flush()
                return
            except Exception as e:
                logger.debug(f"Lỗi gửi qua Persistent Shell: {e}, đang khởi tạo lại...")
                self._init_persistent_shell()

        # Fallback an toàn nếu persistent shell bị lỗi
        args = ["shell"] + command.split()
        self._run_adb(args, timeout=2.0)

    def start(self):
        """Khởi tạo kết nối tới MuMu Player / LDPlayer."""
        logger.info(f"Đang sử dụng ADB tại: '{self.adb_bin}'")
        logger.info(f"Đang tìm kiếm thiết bị Android ({self.device_serial or 'Tự động kết nối'})...")

        devices = self._get_connected_devices()

        if not devices:
            # Tự động kết nối các cổng của MuMu 12 (16384, 16416), MuMu 6 (7555), LDPlayer (5555)
            common_ports = [16384, 7555, 16416, 5555, 5554, 22471]
            for port in common_ports:
                addr = f"127.0.0.1:{port}"
                try:
                    logger.debug(f"Thử kết nối: {self.adb_bin} connect {addr}...")
                    self._run_adb(["connect", addr], timeout=1.5)
                except Exception:
                    pass
            
            devices = self._get_connected_devices()

        if self.device_serial and self.device_serial in devices:
            logger.info(f"✅ Đã kết nối thiết bị: {self.device_serial}")
        elif devices:
            self.device_serial = devices[0]
            logger.info(f"✅ Đã tự động chọn thiết bị: {self.device_serial}")
        else:
            logger.error("❌ Không tìm thấy thiết bị Android nào!")
            logger.error("👉 Hãy đảm bảo MuMu Player đang bật, và kiểm tra tính năng ADB trong Cài đặt MuMu.")

        self._running = True
        self._explicitly_stopped = False
        # Lấy độ phân giải gốc của Android (vd: 1080x1920) để chuẩn hoá ảnh chụp cửa sổ Windows
        self._android_size = self._detect_android_size()
        # Mở sẵn ống kết nối Persistent Shell ngay từ lúc start
        self._init_persistent_shell()
        # Khởi chạy luồng chụp màn hình chạy ngầm cập nhật bộ đệm liên tục
        if self._capture_thread is None or not self._capture_thread.is_alive():
            self._capture_thread = threading.Thread(target=self._capture_loop, daemon=True)
            self._capture_thread.start()

    def _detect_android_size(self) -> Tuple[int, int]:
        """Đọc độ phân giải thật của màn hình Android qua 'wm size' để đồng bộ 1:1 toạ độ tap."""
        try:
            res = self._run_adb(["shell", "wm", "size"], timeout=2.0)
            if res.returncode == 0 and res.stdout:
                txt = res.stdout.decode("utf-8", errors="ignore")
                # Ưu tiên 'Override size' nếu có, không thì 'Physical size'
                import re
                matches = re.findall(r"(\d+)x(\d+)", txt)
                if matches:
                    w_str, h_str = matches[-1]
                    aw, ah = int(w_str), int(h_str)
                    if aw >= 300 and ah >= 500:
                        return aw, ah
        except Exception:
            pass
        return 1080, 1920

    @staticmethod
    def _get_window_proc_name(hwnd: int) -> str:
        """Lấy tên file .exe (chữ thường) của tiến trình sở hữu cửa sổ hwnd."""
        try:
            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return ""
            PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
            h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
            if not h_proc:
                return ""
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(size)):
                    return Path(buf.value).name.lower()
            finally:
                kernel32.CloseHandle(h_proc)
        except Exception:
            pass
        return ""

    def _find_mumu_windows(self, allow_iconic: bool = False) -> Tuple[Optional[int], Optional[int]]:
        """
        Tìm (top_hwnd, render_hwnd) của cửa sổ MuMu Player trên Windows.
        Nhận diện theo tên tiến trình (.exe), tiêu đề cửa sổ, hoặc class name.
        Ưu tiên child window render ('nemuwin' / 'render' / khung dọc 9:16),
        nếu không có thì dùng chính top_hwnd.
        """
        try:
            user32 = ctypes.windll.user32
        except Exception:
            return None, None

        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        top_candidates: List[Tuple[int, int, str]] = []  # (priority, hwnd, title)

        def _enum_top(hwnd, _lp):
            if not user32.IsWindowVisible(hwnd):
                return True
            if not allow_iconic and user32.IsIconic(hwnd):
                return True

            tlen = user32.GetWindowTextLengthW(hwnd)
            tbuf = ctypes.create_unicode_buffer(tlen + 1)
            user32.GetWindowTextW(hwnd, tbuf, tlen + 1)
            cbuf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(hwnd, cbuf, 256)
            title = tbuf.value.lower()
            cls = cbuf.value.lower()

            # Kiểm tra nhanh theo title/class trước, sau đó kiểm tra tên file .exe (bắt được cả khi đổi tên tab MuMu)
            is_title_cls_match = ("mumu" in title or "nemu" in cls or "nemuwin" in cls)
            proc_name = ""
            if not is_title_cls_match:
                # Chỉ gọi OpenProcess cho cửa sổ có kích thước đủ lớn hoặc đang minimize
                if user32.IsIconic(hwnd):
                    proc_name = self._get_window_proc_name(hwnd)
                else:
                    r_tmp = wintypes.RECT()
                    if user32.GetClientRect(hwnd, ctypes.byref(r_tmp)) and r_tmp.right >= 200 and r_tmp.bottom >= 300:
                        proc_name = self._get_window_proc_name(hwnd)
            else:
                proc_name = self._get_window_proc_name(hwnd)

            is_proc_match = ("mumu" in proc_name or "nemu" in proc_name) and "multi" not in proc_name and "manager" not in proc_name

            if (is_title_cls_match or is_proc_match) and "multi" not in title and "manager" not in title:
                if user32.IsIconic(hwnd):
                    top_candidates.append((1 if is_proc_match else 0, hwnd, title or proc_name))
                else:
                    rect = wintypes.RECT()
                    if user32.GetClientRect(hwnd, ctypes.byref(rect)):
                        if rect.right >= 200 and rect.bottom >= 300:
                            # Ưu tiên cửa sổ thực tế của player (MuMuNxDevice / MuMuPlayer)
                            prio = 2 if ("device" in proc_name or "player" in proc_name) else 1
                            top_candidates.append((prio, hwnd, title or proc_name))
            return True

        user32.EnumWindows(EnumWindowsProc(_enum_top), 0)
        if not top_candidates:
            return None, None

        top_candidates.sort(key=lambda x: x[0], reverse=True)
        parent_hwnd = top_candidates[0][1]
        child_candidates: List[Tuple[int, int, int]] = []

        def _enum_child(chwnd, _lp):
            if not user32.IsWindowVisible(chwnd):
                return True
            cbuf = ctypes.create_unicode_buffer(256)
            user32.GetClassNameW(chwnd, cbuf, 256)
            ccls = cbuf.value.lower()
            crect = wintypes.RECT()
            if user32.GetClientRect(chwnd, ctypes.byref(crect)):
                cw, ch = crect.right, crect.bottom
                if cw >= 200 and ch >= 300:
                    prio = 2 if ("nemuwin" in ccls or "render" in ccls or "subwin" in ccls) else 1
                    if ch > cw:
                        prio += 1
                    child_candidates.append((prio, cw * ch, chwnd))
            return True

        user32.EnumChildWindows(parent_hwnd, EnumWindowsProc(_enum_child), 0)
        if child_candidates:
            child_candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
            return parent_hwnd, child_candidates[0][2]

        return parent_hwnd, parent_hwnd

    def _find_mumu_render_hwnd(self) -> Optional[int]:
        """Tìm HWND vùng render Android bên trong cửa sổ MuMu Player trên Windows."""
        _, render_hwnd = self._find_mumu_windows(allow_iconic=False)
        return render_hwnd

    def resize_mumu_window(self, ideal_w: int = 1080, ideal_h: int = 1920) -> Tuple[bool, str]:
        """
        Đưa cửa sổ MuMu Player về đúng tỉ lệ chuẩn (9:16) và kích thước sắc nét nhất
        phù hợp với màn hình Windows hiện tại (1080x1920 nếu màn đủ lớn, hoặc scale vừa khít màn hình).
        """
        try:
            user32 = ctypes.windll.user32
        except Exception as e:
            return False, f"Không gọi được Win32 API: {e}"

        top_hwnd, render_hwnd = self._find_mumu_windows(allow_iconic=True)
        if not top_hwnd:
            return False, "Không tìm thấy cửa sổ MuMu Player đang mở."

        if user32.IsIconic(top_hwnd):
            user32.ShowWindow(top_hwnd, 9)  # SW_RESTORE
            time.sleep(0.15)
            top_hwnd, render_hwnd = self._find_mumu_windows(allow_iconic=False)
            if not top_hwnd or not render_hwnd:
                return False, "Không thể khôi phục cửa sổ MuMu Player."

        top_rect = wintypes.RECT()
        cli_rect = wintypes.RECT()
        if not user32.GetWindowRect(top_hwnd, ctypes.byref(top_rect)):
            return False, "Không đọc được kích thước cửa sổ MuMu."
        if not user32.GetClientRect(render_hwnd, ctypes.byref(cli_rect)):
            return False, "Không đọc được kích thước vùng render MuMu."

        win_w = top_rect.right - top_rect.left
        win_h = top_rect.bottom - top_rect.top
        ren_w = max(1, cli_rect.right)
        ren_h = max(1, cli_rect.bottom)

        # Phần viền + thanh tiêu đề + sidebar của MuMu (tính bằng pixel chênh lệch)
        chrome_w = max(0, win_w - ren_w)
        chrome_h = max(0, win_h - ren_h)

        # Lấy vùng làm việc màn hình Windows (trừ thanh Taskbar)
        work_rect = wintypes.RECT()
        SPI_GETWORKAREA = 48
        if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(work_rect), 0):
            work_w = work_rect.right - work_rect.left
            work_h = work_rect.bottom - work_rect.top
            work_x, work_y = work_rect.left, work_rect.top
        else:
            work_w, work_h = 1920, 1040
            work_x, work_y = 0, 0

        # Chọn kích thước ruột game lớn nhất giữ chuẩn tỉ lệ ideal_w : ideal_h (9:16)
        max_ren_h = max(360, work_h - chrome_h - 12)
        max_ren_w = max(202, work_w - chrome_w - 12)
        scale = min(1.0, max_ren_h / float(ideal_h), max_ren_w / float(ideal_w))
        target_ren_w = max(202, int(round(ideal_w * scale)))
        target_ren_h = max(360, int(round(ideal_h * scale)))

        new_win_w = target_ren_w + chrome_w
        new_win_h = target_ren_h + chrome_h

        # Giữ vị trí hiện tại nếu còn nằm gọn trong màn hình, nếu tràn thì kéo vào trong
        new_x = max(work_x, min(top_rect.left, work_x + work_w - new_win_w))
        new_y = max(work_y, min(top_rect.top, work_y + work_h - new_win_h))

        SWP_NOZORDER = 0x0004
        SWP_SHOWWINDOW = 0x0040
        ok = user32.SetWindowPos(top_hwnd, 0, new_x, new_y, new_win_w, new_win_h, SWP_NOZORDER | SWP_SHOWWINDOW)
        if not ok:
            return False, "SetWindowPos thất bại."

        self._mumu_hwnd = None  # Reset cache để _grab_mumu_window nhận diện lại kích thước mới
        return True, f"Đã đưa MuMu về vùng game {target_ren_w}x{target_ren_h} (cửa sổ {new_win_w}x{new_win_h}, tỉ lệ chuẩn 9:16)."

    def _release_gdi_cache(self):
        """Giải phóng bộ nhớ GDI đã cache (DC, Bitmap) khi dừng hoặc đổi kích thước cửa sổ."""
        cache = self._gdi_cache
        self._gdi_cache = None
        if not cache:
            return
        try:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
            if cache.get("old_bmp") and cache.get("mem_dc"):
                gdi32.SelectObject(ctypes.c_void_p(cache["mem_dc"]), ctypes.c_void_p(cache["old_bmp"]))
            if cache.get("bmp"):
                gdi32.DeleteObject(ctypes.c_void_p(cache["bmp"]))
            if cache.get("mem_dc"):
                gdi32.DeleteDC(ctypes.c_void_p(cache["mem_dc"]))
            if cache.get("hwnd_dc") and cache.get("hwnd"):
                user32.ReleaseDC(ctypes.c_void_p(cache["hwnd"]), ctypes.c_void_p(cache["hwnd_dc"]))
        except Exception:
            pass

    def _grab_mumu_window(self) -> Optional[np.ndarray]:
        """
        Chụp trực tiếp bề mặt cửa sổ MuMu Player qua Win32 PrintWindow (tốc độ ~60 FPS, ~10-15ms).
        Tái sử dụng GDI DC / Bitmap / buffer để giảm cấp phát bộ nhớ; vẫn chụp được khi bị cửa sổ khác che.
        """
        try:
            user32 = ctypes.windll.user32
            gdi32 = ctypes.windll.gdi32
        except Exception:
            return None

        with self._gdi_lock:
            hwnd = self._mumu_hwnd
            if not hwnd or not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd) or user32.IsIconic(hwnd):
                hwnd = self._find_mumu_render_hwnd()
                self._mumu_hwnd = hwnd
                if not hwnd:
                    self._release_gdi_cache()
                    return None

            rect = wintypes.RECT()
            if not user32.GetClientRect(hwnd, ctypes.byref(rect)):
                self._mumu_hwnd = None
                self._release_gdi_cache()
                return None

            w, h = rect.right, rect.bottom
            if w < 200 or h < 300:
                self._mumu_hwnd = None
                self._release_gdi_cache()
                return None

            # Kiểm tra tỉ lệ khung hình trước khi cấp phát/sao chép
            aw, ah = self._android_size or (1080, 1920)
            target_ar = ah / float(aw)
            win_ar = h / float(w)
            if abs(win_ar - target_ar) > 0.035:
                return None

            cache = self._gdi_cache
            if not cache or cache["hwnd"] != hwnd or cache["w"] != w or cache["h"] != h:
                self._release_gdi_cache()
                hwnd_dc = user32.GetDC(hwnd)
                if not hwnd_dc:
                    return None
                mem_dc = gdi32.CreateCompatibleDC(hwnd_dc)
                bmp = gdi32.CreateCompatibleBitmap(hwnd_dc, w, h)
                if not mem_dc or not bmp:
                    if bmp:
                        gdi32.DeleteObject(bmp)
                    if mem_dc:
                        gdi32.DeleteDC(mem_dc)
                    user32.ReleaseDC(hwnd, hwnd_dc)
                    return None
                old_bmp = gdi32.SelectObject(mem_dc, bmp)
                bmi = _BITMAPINFO()
                bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
                bmi.bmiHeader.biWidth = w
                bmi.bmiHeader.biHeight = -h  # Top-down DIB
                bmi.bmiHeader.biPlanes = 1
                bmi.bmiHeader.biBitCount = 32
                bmi.bmiHeader.biCompression = _BI_RGB
                cache = {
                    "hwnd": hwnd,
                    "w": w,
                    "h": h,
                    "hwnd_dc": hwnd_dc,
                    "mem_dc": mem_dc,
                    "bmp": bmp,
                    "old_bmp": old_bmp,
                    "bmi": bmi,
                    "buf": np.empty((h, w, 4), dtype=np.uint8),
                }
                self._gdi_cache = cache

            try:
                ok = user32.PrintWindow(ctypes.c_void_p(hwnd), ctypes.c_void_p(cache["mem_dc"]), _PW_RENDERFULLCONTENT)
                if not ok:
                    self._release_gdi_cache()
                    return None

                buf = cache["buf"]
                lines = gdi32.GetDIBits(
                    ctypes.c_void_p(cache["mem_dc"]),
                    ctypes.c_void_p(cache["bmp"]),
                    0,
                    h,
                    ctypes.c_void_p(buf.ctypes.data),
                    ctypes.byref(cache["bmi"]),
                    _DIB_RGB_COLORS,
                )
                if lines != h:
                    self._release_gdi_cache()
                    return None

                bgr = cv2.cvtColor(buf, cv2.COLOR_BGRA2BGR)
                # Từ chối frame đen hoàn toàn (khi driver GPU chặn PrintWindow hoặc đang chuyển cảnh)
                if float(bgr.mean()) <= 2.0:
                    return None

                # Chuẩn hoá về đúng độ phân giải Android gốc để khớp 1:1 toạ độ tap & template
                if w != aw or h != ah:
                    bgr = cv2.resize(bgr, (aw, ah), interpolation=cv2.INTER_LINEAR)

                return bgr
            except Exception:
                self._release_gdi_cache()
                return None

    def _capture_loop(self):
        """
        Vòng lặp ngầm liên tục cập nhật frame mới nhất:
        - Chụp trực tiếp cửa sổ MuMu Player qua Win32 PrintWindow (~30 FPS).
        """
        frame_interval = 1.0 / max(1, self.max_fps)
        while self._running and not self._explicitly_stopped:
            t_loop = time.perf_counter()
            try:
                frame = self._grab_mumu_window()
                if frame is not None:
                    if self._capture_mode != "WIN32_MUMU":
                        self._capture_mode = "WIN32_MUMU"
                        logger.info(f"⚡ Đã bật chế độ chụp trực tiếp cửa sổ MuMu Player ({frame.shape[1]}x{frame.shape[0]}, tối đa {self.max_fps} FPS)!")
                    with self._frame_lock:
                        self._latest_frame = frame
                        self._latest_frame_time = t_loop

                    elapsed = time.perf_counter() - t_loop
                    if elapsed < frame_interval:
                        time.sleep(frame_interval - elapsed)
                else:
                    if self._capture_mode != "MUMU_UNAVAILABLE":
                        self._capture_mode = "MUMU_UNAVAILABLE"
                        logger.warning("⚠️ Không chụp được cửa sổ MuMu Player (cửa sổ đang thu nhỏ, chưa mở, hoặc sai tỉ lệ — hãy mở MuMu và bấm 'Chuẩn hóa').")
                    time.sleep(0.15)
            except Exception:
                time.sleep(0.05)

    def get_latest_frame(self, min_timestamp: float = 0.0, timeout: float = 3.5) -> Optional[np.ndarray]:
        """
        Lấy frame mới nhất từ bộ đệm ngầm siêu tốc (<1ms).
        - Nếu min_timestamp == 0.0: Trả về frame hiện tại ngay lập tức không chờ đợi.
        - Nếu min_timestamp > 0.0: Chờ cho tới khi có frame được chụp sau mốc min_timestamp (tối đa timeout).
        """
        if self._explicitly_stopped:
            return None
        if not self._running:
            self.start()

        t0 = time.perf_counter()
        while time.perf_counter() - t0 < timeout:
            if self._explicitly_stopped or not self._running:
                return None
            with self._frame_lock:
                if self._latest_frame is not None and self._latest_frame_time >= min_timestamp:
                    return self._latest_frame.copy()
            time.sleep(0.01)

        # Thử chụp trực tiếp MuMu một lần nếu luồng ngầm chưa kịp cập nhật
        return self._grab_mumu_window()

    def tap(self, x: int, y: int, jitter_px: int = 4, duration_ms: int = 35):
        """
        Tap chuẩn xác và tức thì qua Persistent Shell:
        1. Jitter toạ độ ngẫu nhiên nhẹ quanh tâm nút.
        2. Dùng input swipe x y x y {duration_ms} (mặc định 35ms) để giữ cảm ứng như tay thật,
           giúp engine game bắt trọn sự kiện ACTION_DOWN -> ACTION_UP, loại bỏ hoàn toàn lỗi
           click trượt / click chưa ăn cảm ứng khi gửi tap 0ms.
        """
        if self._explicitly_stopped:
            return
        if jitter_px > 0:
            x += random.randint(-jitter_px, jitter_px)
            y += random.randint(-jitter_px, jitter_px)

        x = max(0, x)
        y = max(0, y)

        if duration_ms > 0:
            self._send_shell_cmd(f"input swipe {x} {y} {x} {y} {duration_ms}")
        else:
            self._send_shell_cmd(f"input tap {x} {y}")

    def swipe(self, x1: int, y1: int, x2: int, y2: int, duration: float = 0.3):
        """Vuốt cuộn màn hình qua Persistent Shell."""
        if self._explicitly_stopped:
            return
        duration_ms = int(duration * 1000)
        self._send_shell_cmd(f"input swipe {x1} {y1} {x2} {y2} {duration_ms}")

    def stop(self):
        """Dừng kết nối, giải phóng GDI cache và đóng Persistent Shell."""
        self._running = False
        self._explicitly_stopped = True
        with self._gdi_lock:
            self._release_gdi_cache()
        if self._shell_proc:
            try:
                if self._shell_proc.stdin:
                    self._shell_proc.stdin.write(b"exit\n")
                    self._shell_proc.stdin.flush()
                self._shell_proc.terminate()
                self._shell_proc.wait(timeout=1.0)
            except Exception:
                try:
                    self._shell_proc.kill()
                except Exception:
                    pass
            self._shell_proc = None
