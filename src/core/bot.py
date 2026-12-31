"""
Module Bot: Điểm điều phối trung tâm (GameBot) kết hợp các module chuyên biệt:
- PopupHandlerMixin (`src/core/popup_handler.py`): Nhận diện & dọn sạch Withdraw, Modal OK, Arale, Loading.
- ChanLeRunnerMixin (`src/core/chan_le_runner.py`): Luồng chơi Chẵn Lẻ (VIP7 <-> VIP9 -> Reset).
- TurtleHouseRunnerMixin (`src/core/turtle_house_runner.py`): Điều hướng Home/Event, Quay Nhà Rùa & Tuần Hoàn.
"""
import logging
import time
from typing import Optional

import numpy as np

try:
    from src.core.capture import FastCapture
    from src.core.chan_le_runner import ChanLeRunnerMixin
    from src.core.config import BotConfig, Rect, config
    from src.core.popup_handler import PopupHandlerMixin
    from src.core.turtle_house_runner import TurtleHouseRunnerMixin
    from src.core.vision import MatchResult, VisionEngine
except ImportError:
    from .capture import FastCapture
    from .chan_le_runner import ChanLeRunnerMixin
    from .config import BotConfig, Rect, config
    from .popup_handler import PopupHandlerMixin
    from .turtle_house_runner import TurtleHouseRunnerMixin
    from .vision import MatchResult, VisionEngine

logger = logging.getLogger("GameBot.Core")


class BotStoppedException(Exception):
    """Ngoại lệ ném ra khi bot nhận tín hiệu dừng từ người dùng."""
    pass


class GameBot(PopupHandlerMixin, ChanLeRunnerMixin, TurtleHouseRunnerMixin):
    """
    Class điều phối chính của Bot, kế thừa các module xử lý tách biệt theo từng nhiệm vụ.
    """

    def __init__(self, cfg: Optional[BotConfig] = None):
        self.cfg = cfg or config
        self.capture = FastCapture(
            device_serial=self.cfg.device_serial,
            max_fps=self.cfg.scrcpy_max_fps,
            bitrate=self.cfg.scrcpy_bitrate,
        )
        self.vision = VisionEngine(self.cfg.templates)
        self.cycle_count = 0
        self.success_count = 0
        self.current_vip = "vip7"
        self.active_tab: Optional[str] = None
        self._stopped = False

    def _check_stop(self):
        """Kiểm tra và ngắt bot ngay lập tức nếu nhận lệnh dừng."""
        if self._stopped:
            raise BotStoppedException("GameBot đã nhận tín hiệu dừng!")

    def start(self):
        """Khởi động hệ thống capture, nạp template và kéo khay về đỉnh chuẩn bị."""
        logger.info("Đang khởi động GameBot...")
        self._stopped = False
        self.capture.start()
        self._swipe_tray_down(label="Init", times=1)
        logger.info("GameBot đã sẵn sàng hoạt động.")

    def stop(self):
        """Dừng GameBot an toàn (chỉ dừng 1 lần)."""
        if self._stopped:
            return
        self._stopped = True
        self.capture.stop()

    def _wait_for_frame(self, timeout: float = 2.0, fresh: bool = False) -> np.ndarray:
        """
        Lấy frame mới nhất từ bộ đệm và tự động đồng bộ độ phân giải.
        - fresh=False: Lấy tức thì (<1ms).
        - fresh=True: Chờ frame tươi chụp sau thời điểm gọi hàm.
        Nếu chưa nhận được frame từ MuMu, cảnh báo định kỳ và chờ tới khi có frame (hoặc người dùng bấm Dừng).
        """
        self._check_stop()
        min_ts = time.perf_counter() if fresh else 0.0
        frame = self.capture.get_latest_frame(min_timestamp=min_ts, timeout=timeout)
        last_warn = 0.0
        while frame is None:
            self._check_stop()
            now = time.perf_counter()
            if now - last_warn >= 4.0:
                logger.warning("⏳ Chưa nhận được frame từ MuMu Player -> Đang chờ cửa sổ hiển thị lại...")
                last_warn = now
            time.sleep(0.25)
            frame = self.capture.get_latest_frame(min_timestamp=min_ts, timeout=1.0)
        self._check_stop()

        f_h, f_w = frame.shape[:2]
        if self.cfg.target_width != f_w or self.cfg.target_height != f_h:
            logger.info(f"Đồng bộ độ phân giải giả lập: {f_w}x{f_h}")
            self.cfg.target_width = f_w
            self.cfg.target_height = f_h

        return frame

    def _tap(self, x: int, y: int, label: str = "Tap", duration_ms: int = 35, quiet: bool = False):
        """Gửi lệnh tap vào toạ độ (x, y) tức thì qua Persistent Shell."""
        self._check_stop()
        if not quiet:
            logger.info(f"👉 [TAP] ({x}, {y}) - {label}")
        self.capture.tap(x, y, jitter_px=self.cfg.tap_jitter_px, duration_ms=duration_ms)

    def _double_tap(self, x: int, y: int, label: str = "Double Tap", interval: float = 0.035, duration_ms: int = 25):
        """Thực hiện double click để đảm bảo ăn cảm ứng khi cần."""
        self._check_stop()
        logger.info(f"👉 [DOUBLE TAP] ({x}, {y}) - {label}")
        self.capture.tap(x, y, jitter_px=self.cfg.tap_jitter_px, duration_ms=duration_ms)
        time.sleep(interval)
        self.capture.tap(x, y, jitter_px=self.cfg.tap_jitter_px, duration_ms=duration_ms)

    def wait_for_template(
        self,
        template_key: str,
        threshold: Optional[float] = None,
        roi: Optional[Rect] = None,
        timeout: float = 10.0,
        label: str = "",
    ) -> Optional[MatchResult]:
        """Chờ màn hình xuất hiện template theo thời gian thực."""
        thresh = threshold or self.cfg.default_threshold
        lbl = label or template_key
        t_start = time.perf_counter()
        while time.perf_counter() - t_start < timeout:
            self._check_stop()
            try:
                frame = self._wait_for_frame()
                match = self.vision.find_template(frame, template_key, threshold=thresh, roi=roi)
                if match.found:
                    elapsed = time.perf_counter() - t_start
                    logger.info(f"👁️ [{lbl}] Màn hình đã xuất hiện '{template_key}' sau {elapsed:.2f}s (conf: {match.confidence:.2f}) tại {match.center}")
                    return match
            except BotStoppedException:
                raise
            except Exception:
                pass
            time.sleep(0.005)
        return None

    def is_even_button_disabled(self, frame: np.ndarray) -> bool:
        """Kiểm tra nút CHẴN (EVEN) đã chuyển sang màu xám (hết lượt) hay chưa."""
        try:
            h, w = frame.shape[:2]
            cx, cy = self.cfg.even_btn_pos
            radius = int(22 * (w / 1080.0))
            patch = frame[max(0, cy - radius):min(h, cy + radius), max(0, cx - radius):min(w, cx + radius)]
            if patch.size == 0:
                return False
            mean_b = float(np.mean(patch[:, :, 0]))
            mean_r = float(np.mean(patch[:, :, 2]))
            ratio_rb = mean_r / max(mean_b, 1.0)
            return mean_r < 125 or ratio_rb < 1.45
        except Exception:
            return False

    def run_forever(self):
        """Vòng lặp vô hạn chạy Chẵn Lẻ liên tục."""
        logger.info("Bắt đầu vòng lặp vô hạn. Nhấn Ctrl+C để dừng.")
        try:
            while True:
                self.run_one_cycle()
        except KeyboardInterrupt:
            logger.info("Nhận tín hiệu dừng từ người dùng.")
        finally:
            logger.info(f"Tổng kết: Hoàn thành {self.cycle_count} vòng | Thành công: {self.success_count}")
            self.stop()
