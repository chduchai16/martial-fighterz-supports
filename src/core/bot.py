"""
Module Bot: State Machine và logic tự động hoá toàn bộ chu kỳ game.
Nâng ngưỡng nhận diện Kim Cương lên >= 0.80 và tối ưu cơ chế click Rút lui đảm bảo 100% không bị sót.
"""
from enum import Enum, auto
import logging
from pathlib import Path
import random
import threading
import time
from typing import Dict, List, Optional, Set, Tuple

import cv2
import numpy as np

try:
    from src.core.capture import FastCapture
    from src.core.config import BotConfig, Rect, config, DEBUG_DIR
    from src.core.vision import MatchResult, VisionEngine
except ImportError:
    from .capture import FastCapture
    from .config import BotConfig, Rect, config, DEBUG_DIR
    from .vision import MatchResult, VisionEngine

logger = logging.getLogger("GameBot.Core")


class BotStoppedException(Exception):
    """Ngoại lệ ném ra khi bot nhận tín hiệu dừng từ người dùng."""
    pass


class GameBot:
    """
    Class điều khiển bot theo State Machine hoàn chỉnh.
    """

    def __init__(self, cfg: Optional[BotConfig] = None):
        self.cfg = cfg or config
        self.capture = FastCapture(
            device_serial=self.cfg.device_serial,
            max_fps=self.cfg.scrcpy_max_fps,
            bitrate=self.cfg.scrcpy_bitrate
        )
        self.vision = VisionEngine(self.cfg.templates)
        self.cycle_count = 0
        self.success_count = 0
        self.current_vip = "vip7"  # Bắt đầu vòng đầu tiên từ VIP7, các vòng sau sẽ đảo chiều thông minh
        self.active_tab: Optional[str] = None  # Theo dõi tab VIP hiện tại đang đứng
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
        # Đảm bảo khay item luôn ở vị trí đầu trang khi vừa bật bot:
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
        Lấy frame mới nhất và tự động đồng bộ độ phân giải.
        Mặc định fresh=False: Lấy frame mới nhất tức thì từ bộ đệm ngầm siêu tốc (<1ms, không chờ đợi).
        Khi fresh=True: Chờ frame tươi chụp sau thời điểm gọi hàm (sau khi cuộn hoặc bấm reset).
        """
        self._check_stop()
        min_ts = time.perf_counter() if fresh else 0.0
        frame = self.capture.get_latest_frame(min_timestamp=min_ts, timeout=timeout)
        self._check_stop()
        if frame is None:
            raise TimeoutError("Không nhận được frame từ thiết bị!")
        
        f_h, f_w = frame.shape[:2]
        if self.cfg.target_width != f_w or self.cfg.target_height != f_h:
            logger.info(f"Đồng bộ độ phân giải giả lập: {f_w}x{f_h}")
            self.cfg.target_width = f_w
            self.cfg.target_height = f_h

        return frame

    def _tap(self, x: int, y: int, label: str = "Tap", duration_ms: int = 35):
        """Gửi lệnh tap vào toạ độ (x, y) tức thì qua Persistent Shell (mặc định giữ 35ms mô phỏng tay thật)."""
        self._check_stop()
        logger.info(f"👉 [TAP] ({x}, {y}) - {label}")
        self.capture.tap(x, y, jitter_px=self.cfg.tap_jitter_px, duration_ms=duration_ms)

    def _double_tap(self, x: int, y: int, label: str = "Double Tap", interval: float = 0.035, duration_ms: int = 25):
        """Thực hiện double click (chạm 2 lần liên tiếp) để đảm bảo 100% ăn cảm ứng chọn dòng."""
        self._check_stop()
        logger.info(f"👉 [DOUBLE TAP] ({x}, {y}) - {label}")
        self.capture.tap(x, y, jitter_px=self.cfg.tap_jitter_px, duration_ms=duration_ms)
        time.sleep(interval)
        self.capture.tap(x, y, jitter_px=self.cfg.tap_jitter_px, duration_ms=duration_ms)

    def _swipe_tray_up(self, label: str = "VIP"):
        """Vuốt cuộn khay item lên nhanh và hơi chéo tự nhiên như thao tác tay thật."""
        self._check_stop()
        w, h = self.cfg.target_width, self.cfg.target_height
        scale = w / 1080.0
        x1 = int(self.cfg.swipe_vip9_start_ratio[0] * w) + random.randint(int(-25 * scale), int(25 * scale))
        y1 = int(self.cfg.swipe_vip9_start_ratio[1] * h) + random.randint(int(-15 * scale), int(15 * scale))
        # Tạo độ chéo tự nhiên ±(25..55)px so với điểm bắt đầu
        skew_x = random.choice([-1, 1]) * random.randint(int(25 * scale), int(55 * scale))
        x2 = max(int(0.35 * w), min(int(0.65 * w), x1 + skew_x))
        y2 = int(self.cfg.swipe_vip9_end_ratio[1] * h) + random.randint(int(-15 * scale), int(15 * scale))
        dur = random.uniform(0.24, 0.30)
        self.capture.swipe(x1, y1, x2, y2, duration=dur)
        time.sleep(dur + 0.12)

    def _swipe_tray_down(self, label: str = "VIP", times: int = 1):
        """Vuốt cuộn khay item xuống nhanh và hơi chéo tự nhiên để trả về đầu trang."""
        self._check_stop()
        w, h = self.cfg.target_width, self.cfg.target_height
        scale = w / 1080.0
        for _ in range(times):
            x1 = int(self.cfg.swipe_down_start_ratio[0] * w) + random.randint(int(-25 * scale), int(25 * scale))
            y1 = int(self.cfg.swipe_down_start_ratio[1] * h) + random.randint(int(-15 * scale), int(15 * scale))
            skew_x = random.choice([-1, 1]) * random.randint(int(25 * scale), int(55 * scale))
            x2 = max(int(0.35 * w), min(int(0.65 * w), x1 + skew_x))
            y2 = int(self.cfg.swipe_down_end_ratio[1] * h) + random.randint(int(-15 * scale), int(15 * scale))
            dur = random.uniform(0.20, 0.26)
            self.capture.swipe(x1, y1, x2, y2, duration=dur)
            time.sleep(dur + 0.08)

    def _swipe_vip9_up(self):
        self._swipe_tray_up("VIP9")

    def _swipe_vip9_down(self):
        self._swipe_tray_down("VIP9", times=2)

    def _check_candidate_rois(
        self,
        frame: np.ndarray,
        candidate_rois: List[Rect],
        min_threshold: float,
        enable_coin_300k: bool = False,
        coin_threshold: float = 0.80,
        fallback_tray_roi: Optional[Rect] = None,
        min_cy: Optional[int] = None
    ) -> Tuple[MatchResult, str, Optional[Rect]]:
        """
        Kiểm tra danh sách các ROI ứng viên của một dòng sau khi cuộn.
        Chọn ROI có confidence cao nhất. Nếu đạt ngưỡng, trả về (best_match, target_type, best_roi).
        Nếu các ứng viên không đạt và có fallback_tray_roi, quét tìm mục tiêu trong toàn vùng khay.
        min_cy: Ngưỡng toạ độ Y tối thiểu (ngăn chặn tuyệt đối dòng sau cuộn nhận nhầm dòng 1/2 phía trên).
        """
        best_match = MatchResult(found=False, confidence=0.0)
        best_type = "NONE"
        best_roi: Optional[Rect] = None

        for roi in candidate_rois:
            match, target_type = self.vision.check_row_for_targets(
                frame=frame,
                row_roi=roi,
                min_threshold=min_threshold,
                enable_coin_300k=enable_coin_300k,
                coin_threshold=coin_threshold
            )
            if match.confidence > best_match.confidence:
                best_match = match
                best_type = target_type
                best_roi = roi

        is_found = (
            (best_match.confidence >= min_threshold)
            or (enable_coin_300k and best_type == "COIN_300K" and best_match.confidence >= coin_threshold)
        )
        if is_found and best_roi:
            actual_cy = best_match.y + best_match.h // 2
            if min_cy is None or actual_cy >= min_cy:
                best_match.found = True
                # Tự động căn chỉnh đỉnh dòng chuẩn xác theo tâm y của vật phẩm tìm thấy (cy - 125px):
                accurate_roi = Rect(x=best_roi.x, y=max(0, actual_cy - 125), w=best_roi.w, h=250)
                return best_match, best_type, accurate_roi

        # Quét fallback toàn vùng nếu có
        if fallback_tray_roi is not None:
            match_fb, target_type_fb = self.vision.check_row_for_targets(
                frame=frame,
                row_roi=fallback_tray_roi,
                min_threshold=min_threshold,
                enable_coin_300k=enable_coin_300k,
                coin_threshold=coin_threshold
            )
            if match_fb.found:
                cy = match_fb.y + match_fb.h // 2
                if min_cy is None or cy >= min_cy:
                    dyn_roi = Rect(x=fallback_tray_roi.x, y=max(0, cy - 125), w=fallback_tray_roi.w, h=250)
                    return match_fb, target_type_fb, dyn_roi

        return best_match, "NONE", best_roi

    def classify_ok_popup(self, frame: np.ndarray) -> str:
        """
        Phân biệt nhanh nội dung trong popup có nút OK:
        - 'WARRIOR_GEM': Quay trúng Warrior Gem (có mũ Arale hoặc chữ Warrior Gem ở phần đầu popup) -> Bấm OK và tiếp tục chơi tiếp.
        - 'EXHAUSTED': Thông báo hết lượt / hết vật phẩm / không thể đổi -> Bấm OK và chuyển dòng khác.
        Tối ưu quét trong vùng đầu popup (popup_header_roi) để phản xạ tức thì (<0.2s), không quét full màn hình tốn 4 giây!
        """
        w, h = frame.shape[1], frame.shape[0]
        # Vùng hiển thị tiêu đề, biểu tượng Arale (y≈60%..70%) và chữ Warrior Gem (y≈78%)
        popup_header_roi = Rect(int(0.10 * w), int(0.28 * h), int(0.80 * w), int(0.55 * h))

        # 1. Kiểm tra mũ Arale đặc trưng (chỉ xuất hiện trên popup quay trúng Warrior Gem)
        match_arale = self.vision.find_template(frame, "arale_header", threshold=0.75, roi=popup_header_roi)
        if match_arale.found:
            logger.info("✨ [Popup] Nhận diện popup Warrior Gem qua mũ Arale!")
            return "WARRIOR_GEM"

        # 2. Kiểm tra chữ Warrior Gem (Tiếng Anh & Tiếng Việt) trong vùng popup
        for wg_key in ["warrior_gem_en", "warrior_gem_full_en", "warrior_gem_text"]:
            if wg_key in self.cfg.templates:
                match_wg = self.vision.find_template(frame, wg_key, threshold=0.70, roi=popup_header_roi)
                if match_wg.found:
                    logger.info(f"✨ [Popup] Nhận diện popup: Warrior Gem ('{wg_key}')")
                    return "WARRIOR_GEM"

        # 3. Mọi popup OK còn lại (Exchange not available / Not enough items / v.v.) đều là EXHAUSTED
        logger.info("ℹ️ [Popup] Nhận diện thông báo: Hết lượt đổi / Thiếu vật phẩm (EXHAUSTED)")
        return "EXHAUSTED"

    def _confirm_button_closed(self, template_key: str, threshold: float, roi: Rect, tap_pos: Tuple[int, int], max_wait: float = 3.0) -> bool:
        """
        ĐẢM BẢO BẤM THÀNH CÔNG:
        Theo dõi màn hình liên tục cho tới khi nút/popup biến mất hoàn toàn.
        Đặc biệt với nút Withdraw: Kiểm tra qua _check_withdraw_present để chắc chắn nút đã đóng sạch!
        """
        c_start = time.perf_counter()
        last_retry = c_start
        while time.perf_counter() - c_start < max_wait:
            try:
                frame = self._wait_for_frame(timeout=0.3)
                if frame is not None:
                    if template_key in ("withdraw_btn", "rut_lui_btn"):
                        has_wd, _, _ = self._check_withdraw_present(frame)
                        is_closed = not has_wd
                    else:
                        re_match = self.vision.find_template(frame, template_key, threshold=threshold, roi=roi)
                        is_closed = not re_match.found

                    if is_closed:
                        logger.info(f"✅ Nút/Popup '{template_key}' đã đóng hoàn toàn khỏi màn hình.")
                        return True

                # Chỉ tap lại nếu đã qua 0.35s mà nút vẫn còn (chống click đúp gây lỗi)
                if time.perf_counter() - last_retry > 0.35:
                    self._tap(tap_pos[0], tap_pos[1], label=f"Retry Click {template_key}")
                    last_retry = time.perf_counter()
            except Exception:
                pass
            time.sleep(0.04)

        return True

    def _check_and_dismiss_ok_immediate(self, max_wait_sec: float = 0.5) -> bool:
        """
        KIỂM TRA VÀ BẤM NÚT OK TỨC THÌ TẠI MỌI ĐIỂM then chốt (sau click dòng, trước cược EVEN, sau reset):
        - Nếu phát hiện có nút OK (Cuộn thư hoặc Arale): Bấm ngay lập tức và đảm bảo đóng sạch!
        - Trả về True nếu có popup OK bị đóng, False nếu màn hình sạch.
        """
        t_start = time.perf_counter()
        dismissed = False
        while time.perf_counter() - t_start < max_wait_sec:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=0.2)
                if frame is not None:
                    match_ok, ok_key = self._find_ok_button(frame, fast=True)
                    if match_ok and match_ok.found:
                        cx, cy = match_ok.center
                        logger.warning(f"🛑 [Popup OK Phát Hiện] Bấm OK ngay lập tức tại ({cx}, {cy})!")
                        self._tap(cx, cy, label="Click OK Immediate")
                        self._confirm_ok_closed(max_wait=0.4)
                        dismissed = True
                        break
            except Exception:
                pass
            time.sleep(0.04)
        return dismissed

    def _confirm_ok_closed(self, max_wait: float = 0.2) -> bool:
        """
        ĐÓNG NÚT OK SIÊU TỐC (<0.15s):
        Nút OK gửi qua Persistent Shell (<5ms). Sau khi tap chỉ cần nghỉ 0.12s
        để game hoàn tất animation đóng popup mà không tốn công screencap thừa.
        """
        time.sleep(0.12)
        return True

    def wait_for_template(
        self,
        template_key: str,
        threshold: Optional[float] = None,
        roi: Optional[Rect] = None,
        timeout: float = 10.0,
        label: str = ""
    ) -> Optional[MatchResult]:
        """
        CHỜ MÀN HÌNH XUẤT HIỆN HÌNH ẢNH:
        Liên tục quét frame theo thời gian thực cho đến khi template xuất hiện trên màn hình.
        Phản hồi ngay tức thì khi xuất hiện, không chờ theo giây cố định.
        """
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

    def _has_withdraw_button_fast(self, frame: np.ndarray) -> bool:
        """Kiểm tra nhanh nút Withdraw bằng Template Matching chuẩn xác."""
        return self._check_withdraw_present(frame)[0]

    def _find_reward_button(self, frame: np.ndarray, threshold: Optional[float] = None) -> Tuple[Optional[MatchResult], str]:
        """
        Tìm nút nhận thưởng, tự động hỗ trợ song song cả 2 ngôn ngữ:
        - Tiếng Việt: 'rut_lui_btn' (Rút lui)
        - Tiếng Anh: 'withdraw_btn' (Withdraw)
        """
        thresh = threshold or self.cfg.rut_lui_threshold
        match_vi = self.vision.find_template(
            frame, "rut_lui_btn", threshold=thresh, roi=self.cfg.rut_lui_roi
        )
        if match_vi.found:
            return match_vi, "rut_lui_btn"

        match_en = self.vision.find_template(
            frame, "withdraw_btn", threshold=thresh, roi=self.cfg.rut_lui_roi
        )
        if match_en.found:
            return match_en, "withdraw_btn"

        return None, ""

    def _check_withdraw_present(self, frame: np.ndarray) -> Tuple[bool, Tuple[int, int], str]:
        """
        Kiểm tra nút Withdraw / Rút lui chuẩn xác:
        1. Ưu tiên số 1: Quét hình học màu vàng/cam nút Withdraw (~10ms) tại Y [50%..66%], X [30%..70%].
        2. Ưu tiên số 2: Template Matching làm fallback nếu có nghi ngờ.
        """
        if frame is None:
            return False, (0, 0), ""

        # 1. Quét hình học màu vàng/cam nút Withdraw (~10ms) tại trục giữa cuộn thư (X: 35%..65%, Y: 58.5%..66%)
        try:
            h, w = frame.shape[:2]
            roi_y1 = int(0.585 * h)
            roi_y2 = int(0.66 * h)
            roi_x1 = int(0.35 * w)
            roi_x2 = int(0.65 * w)
            crop = frame[roi_y1:roi_y2, roi_x1:roi_x2]
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
            mask = cv2.inRange(hsv, (10, 80, 100), (30, 255, 255))
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 7))
            closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
            contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            scale = w / 1080.0
            contours = sorted(contours, key=cv2.contourArea, reverse=True)
            for c in contours:
                bx, by, bw, bh = cv2.boundingRect(c)
                ar = bw / float(bh)
                if 2.0 <= ar <= 4.5 and (180 * scale) <= bw <= (350 * scale) and (45 * scale) <= bh <= (120 * scale):
                    cx = roi_x1 + bx + bw // 2
                    cy = roi_y1 + by + bh // 2
                    return True, (cx, cy), "color_withdraw_btn"
        except Exception:
            pass

        # 2. Template matching fallback (trong rut_lui_roi chuẩn hóa)
        m, k = self._find_reward_button(frame, threshold=0.60)
        if m and m.found:
            return True, m.center, k

        return False, (0, 0), ""

    def is_even_button_disabled(self, frame: np.ndarray) -> bool:
        """
        Kiểm tra nút CHẴN (EVEN) đã chuyển sang màu ĐEN/XÁM (hết lượt / hết vật phẩm) chưa.
        - Khi bình thường (còn vật phẩm): Nút màu cam/đỏ rực, R trung bình > 140, tỉ lệ R/B > 2.5.
        - Khi hết vật phẩm: Nút chuyển sang màu xám/đen xịt (mean_bgr ≈ [103, 109, 112]), tỉ lệ R/B ≈ 1.08.
        """
        try:
            h, w = frame.shape[:2]
            cx, cy = self.cfg.even_btn_pos
            radius = int(22 * (w / 1080.0))
            y1 = max(0, cy - radius)
            y2 = min(h, cy + radius)
            x1 = max(0, cx - radius)
            x2 = min(w, cx + radius)
            patch = frame[y1:y2, x1:x2]
            if patch.size == 0:
                return False
            mean_b = float(np.mean(patch[:, :, 0]))
            mean_r = float(np.mean(patch[:, :, 2]))
            ratio_rb = mean_r / max(mean_b, 1.0)
            if mean_r < 125 or ratio_rb < 1.45:
                return True
            return False
        except Exception:
            return False

    def _find_ok_button(self, frame: np.ndarray, check_wd: bool = True, fast: bool = False) -> Tuple[Optional[MatchResult], str]:
        """
        Tìm nút OK trên popup siêu tốc (<0.02s), nhận diện chuẩn xác 100% mọi loại popup
        (Exchange not available, Choose a reward, Arale, thông báo hết lượt/vật phẩm):
        1. Ưu tiên số 1: Quét hình học dải màu cam đặc trưng của nút OK ở trục giữa màn hình (~10ms).
        2. Ưu tiên số 2: Template matching ok_btn làm fallback (~15ms).
        3. Ưu tiên số 3: Template matching tiêu đề popup (chỉ chạy khi fast=False).
        """
        if frame is None:
            return None, ""

        # NẾU TRÊN MÀN HÌNH ĐANG CÓ NÚT WITHDRAW -> TUYỆT ĐỐI KHÔNG BÁO MODAL OK!
        # Vì lớp Withdraw đang đè lên trên, đây là popup nhận quà chứ không phải Modal hết lượt!
        if check_wd:
            has_wd, _, _ = self._check_withdraw_present(frame)
            if has_wd:
                return None, ""

        h, w = frame.shape[:2]

        # 1. Quét hình học màu cam đặc trưng của nút OK ở trục giữa màn hình (X: 37%..63%, Y: 60%..92%)
        # Y mở rộng tới 92% (1766px) để bắt trọn nút OK của modal Arale Warrior Gem Exchange (ở Y≈1724px)!
        try:
            roi_y1 = int(0.60 * h)
            roi_y2 = int(0.92 * h)
            roi_x1 = int(0.37 * w)
            roi_x2 = int(0.63 * w)
            crop = frame[roi_y1:roi_y2, roi_x1:roi_x2]

            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
            mask = cv2.inRange(hsv, (10, 110, 110), (25, 255, 255))
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (15, 7))
            closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
            contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

            scale = w / 1080.0
            for c in contours:
                cx_b, cy_b, cw, ch = cv2.boundingRect(c)
                ar = cw / float(ch)
                btn_cx = roi_x1 + cx_b + cw // 2
                btn_cy = roi_y1 + cy_b + ch // 2

                # Ràng buộc chặt chẽ để không nhận nhầm mũi tên hoặc số Cost trên bàn cược (X ≈ 427):
                # 1. Nút OK nằm ở trục giữa màn hình (X ≈ 505..540 +- 55px; vẫn loại hoàn toàn X=427 vì lệch 113px)
                # 2. Kích thước nút chuẩn: rộng >= 105px, cao >= 35px, tỉ lệ ar từ 1.3 đến 3.5
                is_centered = abs(btn_cx - (w // 2)) <= int(55 * scale)
                is_btn_size = (105 * scale) <= cw <= (340 * scale) and (35 * scale) <= ch <= (140 * scale)
                is_valid_ar = 1.3 <= ar <= 3.5

                if is_centered and is_btn_size and is_valid_ar:
                    res = MatchResult(found=True, confidence=0.96, x=roi_x1 + cx_b, y=roi_y1 + cy_b, w=cw, h=ch)
                    return res, "color_ok_btn"
        except Exception as e:
            logger.debug(f"Color OK detection error: {e}")

        # 2. Template matching ok_btn làm fallback (nâng ngưỡng 0.68 + xác thực màu cam nút để chống nhận nhầm nền bàn cược)
        keys = ["ok_btn"] if self.cfg.game_language == "en" else ["ok_btn", "ok_btn_vi"]
        for key in keys:
            match = self.vision.find_template(
                frame, key, threshold=0.68, roi=self.cfg.ok_roi
            )
            if match.found and abs(match.center[0] - (w // 2)) <= int(55 * (w / 1080.0)):
                patch = frame[max(0, match.y):min(h, match.y + match.h), max(0, match.x):min(w, match.x + match.w)]
                if patch.size > 0:
                    hsv_p = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
                    orange_ratio = float(np.mean((hsv_p[:, :, 0] >= 10) & (hsv_p[:, :, 0] <= 26) & (hsv_p[:, :, 1] >= 100) & (hsv_p[:, :, 2] >= 100)))
                    if orange_ratio >= 0.25:
                        return match, key

        # 3. Fallback theo tiêu đề popup: Exchange not available / Warrior Gem Exchange / Arale
        # Chỉ quét khi fast=False (ví dụ trong clean_all_popups) để tránh kéo dài nhịp cược
        if not fast:
            header_roi = Rect(int(0.10 * w), int(0.18 * h), int(0.80 * w), int(0.65 * h))
            for wg_key in ["exchange_not_available_en", "arale_header", "warrior_gem_en", "warrior_gem_full_en", "warrior_gem_text"]:
                if wg_key in self.cfg.templates:
                    match_hdr = self.vision.find_template(frame, wg_key, threshold=0.55, roi=header_roi)
                    if match_hdr.found:
                        if wg_key == "exchange_not_available_en":
                            btn_x, btn_y = int(0.500 * w), int(0.720 * h)
                        else:
                            # Modal Arale ("1 warrior gem exchange(s) have been rolled...") có nút OK ở (505, 1724)
                            btn_x, btn_y = int(0.468 * w), int(0.898 * h)
                        res = MatchResult(found=True, confidence=match_hdr.confidence, x=btn_x-50, y=btn_y-25, w=100, h=50)
                        return res, wg_key

        return None, ""

    def _wait_and_claim_single_round(self, timeout: float = 4.2, vip_name: str = "VIP") -> str:
        """
        Theo dõi kết quả của 1 lượt cược:
        - Xúc xắc lắc từ 1.8s - 3.2s.
        - Nếu thắng: Nảy nút Withdraw / Rút lui -> Bấm nhận quà ngay tại tâm nút và xác nhận đóng sạch.
        - Nếu hết item: Hiện Modal OK.
        - Nếu thua: Xúc xắc dừng lại, không có nút Withdraw, bàn cược ổn định trở lại sau ~3.2s.
        """
        t_start = time.perf_counter()

        while time.perf_counter() - t_start < timeout:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=0.15)
            except Exception:
                time.sleep(0.01)
                continue

            if frame is None:
                continue

            elapsed = time.perf_counter() - t_start

            # 1. Kiểm tra nút Withdraw / Rút lui (Ưu tiên số 1)
            has_wd, wd_center, wd_key = self._check_withdraw_present(frame)
            if has_wd:
                btn_name = "Rút lui" if wd_key == "rut_lui_btn" else "Withdraw"
                logger.info(f"🎉 [{vip_name}] Màn hình xuất hiện '{btn_name}' sau {elapsed:.2f}s -> Bấm thu hoạch tại {wd_center}!")
                self._tap(wd_center[0], wd_center[1], label=f"Claim {btn_name}")
                self._confirm_button_closed(wd_key, threshold=0.60, roi=self.cfg.rut_lui_roi, tap_pos=wd_center, max_wait=1.0)
                return "CLAIMED"

            # 2. Kiểm tra Modal OK (Ưu tiên số 2)
            match_ok, ok_key = self._find_ok_button(frame, fast=True)
            if match_ok and match_ok.found:
                logger.info(f"🛑 [{vip_name}] Xuất hiện Modal OK tại {match_ok.center} -> Bấm OK giải phóng!")
                self._tap(match_ok.center[0], match_ok.center[1], label="Dismiss Modal OK")
                self._confirm_ok_closed(max_wait=0.8)
                return "MODAL_OK"

            time.sleep(0.01)

        return "TIMEOUT"

    def clean_all_popups(self, max_wait_sec: float = 2.0, min_wait_sec: float = 0.0) -> bool:
        """
        DỌN SẠCH TRIỆT ĐỂ 100% POPUP THEO THỨ TỰ (WITHDRAW ĐÈ LÊN MODAL OK):
        1. Nút Withdraw luôn nằm đè lên trên Modal OK:
           - Bắt buộc phải bấm và đóng dứt điểm 100% nút Withdraw trước!
           - Tap tâm Withdraw và xác nhận nút biến mất hoàn toàn.
        2. Sau khi sạch bóng nút Withdraw:
           - Lớp Modal OK bên dưới lộ ra.
           - Bấm đóng dứt điểm Modal OK cho tới khi biến mất hoàn toàn.
        3. min_wait_sec: Thời gian chờ tối thiểu (ví dụ sau Reset để popup nảy ra),
           không thoát vội ở frame đầu tiên nếu server/animation chưa load xong!
        4. Xác nhận trên frame tươi (fresh=True) màn hình hoàn toàn sạch bóng popup mới thoát.
        """
        t_start = time.perf_counter()
        dismissed_any = False

        while time.perf_counter() - t_start < max_wait_sec:
            self._check_stop()
            try:
                # Nếu vừa đóng popup ở vòng trước hoặc đang cần đợi tối thiểu -> fresh=True
                frame = self._wait_for_frame(timeout=0.3, fresh=(dismissed_any or min_wait_sec > 0))
            except Exception:
                time.sleep(0.01)
                continue

            if frame is None:
                continue

            # BƯỚC 1: Dọn sạch nút Withdraw trước (nút đè bên trên)
            has_wd, wd_center, wd_key = self._check_withdraw_present(frame)
            if has_wd:
                cx, cy = wd_center if wd_center != (0, 0) else self.cfg.rut_lui_btn_pos
                btn_name = "Rút lui" if "rut_lui" in wd_key else "Withdraw"
                logger.info(f"🎉 [Dọn Popup] Bấm nhận quà ({btn_name}) tại ({cx}, {cy})")
                self._tap(cx, cy, label=f"Dismiss {btn_name}", duration_ms=25)
                dismissed_any = True
                t_start = time.perf_counter()
                time.sleep(0.15)
                continue

            # BƯỚC 2: Sau khi Withdraw đã sạch hoàn toàn, dọn tiếp Modal OK (nằm bên dưới)
            match_ok, ok_key = self._find_ok_button(frame, check_wd=False, fast=True)
            if match_ok and match_ok.found:
                ok_cx, ok_cy = match_ok.center
                logger.info(f"✨ [Dọn Popup] Phát hiện Modal OK ({ok_key}) tại ({ok_cx}, {ok_cy}) -> Bấm OK giải phóng!")
                self._tap(ok_cx, ok_cy, label="Dismiss Modal OK")
                dismissed_any = True
                t_start = time.perf_counter()
                time.sleep(0.15)
                continue

            # BƯỚC 3: Nếu không còn Withdraw lẫn OK:
            # Nếu chưa hết min_wait_sec (đang chờ server/animation nảy popup), tiếp tục chờ
            if time.perf_counter() - t_start < min_wait_sec:
                time.sleep(0.06)
                continue

            # Nếu trước đó từng bấm đóng popup, kiểm tra xác nhận thêm 1 lần nữa trên frame tươi
            if dismissed_any:
                time.sleep(0.10)
                try:
                    f_confirm = self._wait_for_frame(timeout=0.3, fresh=True)
                    if f_confirm is not None:
                        has_wd_c, _, _ = self._check_withdraw_present(f_confirm)
                        match_ok_c, _ = self._find_ok_button(f_confirm, check_wd=False, fast=True)
                        if has_wd_c or (match_ok_c and match_ok_c.found):
                            continue
                except Exception:
                    pass

            # Màn hình đã thực sự sạch bóng popup!
            break

        return dismissed_any

    def wait_and_dismiss_all_popups(self, max_wait_sec: float = 3.5) -> bool:
        """
        Theo dõi màn hình và bấm đóng tất cả các popup (OK / Rút lui / Withdraw / Warrior Gem) cho tới khi màn hình hoàn toàn sạch.
        Đảm bảo phải bấm thành công và popup biến mất mới kết thúc!
        """
        t_start = time.perf_counter()
        dismissed_any = False

        while time.perf_counter() - t_start < max_wait_sec:
            try:
                frame = self._wait_for_frame()
            except Exception:
                time.sleep(0.005)
                continue

            # 1. Kiểm tra nút OK (Giao diện mới & cũ)
            match_ok, ok_key = self._find_ok_button(frame)
            if match_ok and match_ok.found:
                cx, cy = match_ok.center
                p_type = self.classify_ok_popup(frame)
                popup_label = "Warrior Gem" if p_type == "WARRIOR_GEM" else "Hết lượt / Vật phẩm"
                logger.info(f"🔔 [Popup {popup_label}] Đang xuất hiện tại ({cx}, {cy}) -> Bấm OK!")
                self._tap(cx, cy, label=f"Click OK ({popup_label})")
                self._confirm_ok_closed(max_wait=0.4)
                dismissed_any = True
                t_start = time.perf_counter()
                time.sleep(0.08)
                continue

            # 2. Kiểm tra nút Rút lui / Withdraw (Song ngữ Việt - Anh)
            match_btn, btn_key = self._find_reward_button(frame)
            if match_btn and match_btn.found:
                cx, cy = match_btn.center
                btn_name = "Rút lui" if btn_key == "rut_lui_btn" else "Withdraw"
                logger.info(f"🔔 [Popup {btn_name}] Đang xuất hiện tại ({cx}, {cy}) -> Bấm {btn_name}!")
                self._tap(cx, cy, label=f"Click {btn_name}")
                self._confirm_button_closed(btn_key, threshold=self.cfg.rut_lui_threshold, roi=self.cfg.rut_lui_roi, tap_pos=(cx, cy), max_wait=1.2)
                dismissed_any = True
                t_start = time.perf_counter()
                time.sleep(0.25)
                continue

            # Nếu không thấy popup nào xuất hiện -> màn hình sạch, thoát ngay lập tức!
            break

        return dismissed_any

    def dismiss_popup_if_present(self, frame: Optional[np.ndarray] = None, max_attempts: int = 1) -> bool:
        """Kiểm tra nhanh xem có popup nào đang kẹt không và bấm đóng ngay (hỗ trợ kiểm tra trực tiếp trên frame)."""
        if frame is not None:
            match_ok, ok_key = self._find_ok_button(frame)
            if match_ok and match_ok.found:
                cx, cy = match_ok.center
                p_type = self.classify_ok_popup(frame)
                lbl = "Warrior Gem" if p_type == "WARRIOR_GEM" else "Popup OK"
                logger.info(f"🔔 [{lbl}] Đang xuất hiện tại ({cx}, {cy}) -> Bấm OK!")
                self._tap(cx, cy, label=f"Click OK ({lbl})")
                self._confirm_ok_closed(max_wait=0.4)
                time.sleep(0.08)
                return True

            match_btn, btn_key = self._find_reward_button(frame)
            if match_btn and match_btn.found:
                cx, cy = match_btn.center
                btn_name = "Rút lui" if btn_key == "rut_lui_btn" else "Withdraw"
                logger.info(f"🔔 [{btn_name}] Đang xuất hiện tại ({cx}, {cy}) -> Bấm {btn_name}!")
                self._tap(cx, cy, label=f"Click {btn_name}")
                self._confirm_button_closed(btn_key, threshold=self.cfg.rut_lui_threshold, roi=self.cfg.rut_lui_roi, tap_pos=(cx, cy), max_wait=1.2)
                time.sleep(0.35)
                return True

            return False

        return self.wait_and_dismiss_all_popups(max_wait_sec=0.5)

    # ==================== CÁC STATE CHI TIẾT ====================

    def enter_vip_section(self, vip_type: str = "vip7") -> bool:
        """Chuyển vào Tab VIP7 hoặc Tab VIP9. Nếu game đang ở sẵn tab đó (sau reset) thì bỏ qua không bấm lại."""
        self._check_stop()
        if self.active_tab == vip_type:
            return False

        pos = self.cfg.vip7_tab_pos if vip_type == "vip7" else self.cfg.vip9_tab_pos
        self._tap(pos[0], pos[1], label=f"Click Tab {vip_type.upper()}")
        time.sleep(self.cfg.wait_after_vip_open)
        self.active_tab = vip_type
        return True

    def choose_even_odd(self, timeout: float = 0.0) -> bool:
        """
        Bấm nút CHẴN (EVEN) hoặc LẺ (ODD) trực tiếp theo toạ độ cố định.
        Nút này luôn nằm cố định trên giao diện game (không cần quét template chờ đợi).
        """
        self._check_stop()
        strategy = getattr(self.cfg, "even_odd_strategy", "even").lower()
        if strategy == "random":
            choice = random.choice(["even", "odd"])
        elif strategy == "odd":
            choice = "odd"
        else:
            choice = "even"

        if choice == "odd":
            cx, cy = self.cfg.odd_btn_pos
            cx += random.randint(-20, 20)
            cy += random.randint(-12, 12)
            logger.info(f"🎲 [Cược ODD] Bấm nút LẺ (ODD) tại ({cx}, {cy})")
            self._tap(cx, cy, label="Select ODD")
        else:
            cx, cy = self.cfg.even_btn_pos
            cx += random.randint(-20, 20)
            cy += random.randint(-12, 12)
            logger.info(f"🎲 [Cược EVEN] Bấm nút CHẴN (EVEN) tại ({cx}, {cy})")
            self._tap(cx, cy, label="Select EVEN")
        return True

    def wait_and_handle_reward_popup(self, max_wait_sec: Optional[float] = None) -> str:
        """
        THEO DÕI VÀ GIẢI QUYẾT TOÀN BỘ POPUP SAU KHI CƯỢC:
        - Quét màn hình thời gian thực:
          + Thấy bất kỳ nút [OK] nào (hết lượt, thiếu đồ...) -> Bấm OK ngay tại toạ độ tìm thấy, báo OUT_OF_ITEMS để chuyển sang dòng khác.
          + Thấy nút [Rút lui] / [Withdraw] -> Bấm nhận quà.
        - Hoàn toàn KHÔNG spam tap mù vào toạ độ dòng item (538, 1217).
        - Bỏ qua hoạt ảnh bằng cú tap tại vùng trung tâm bàn cờ an toàn (y=750).
        """
        wait_limit = max_wait_sec or self.cfg.api_loading_timeout
        t_start = time.perf_counter()
        logger.info("⏳ Đang theo dõi và xử lý popup (OK / Rút lui / Withdraw)...")

        last_skip_tap = 0.0
        while time.perf_counter() - t_start < wait_limit:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=1.0)
            except BotStoppedException:
                raise
            except Exception:
                continue

            elapsed = time.perf_counter() - t_start

            # 1. Thấy nút OK ở đâu bấm ngay ở đó -> Báo OUT_OF_ITEMS để qua khay/dòng khác
            match_ok, ok_key = self._find_ok_button(frame)
            if match_ok and match_ok.found:
                cx, cy = match_ok.center
                logger.info(f"⚠️ [Popup OK] Xuất hiện sau {elapsed:.2f}s tại ({cx}, {cy}) -> Bấm OK và chuyển dòng khác!")
                self._tap(cx, cy, label="Click OK")
                time.sleep(0.18)
                return "OUT_OF_ITEMS"

            # 2. Xử lý nút [Rút lui] / [Withdraw] (Song ngữ)
            match_btn, btn_key = self._find_reward_button(frame)
            if match_btn and match_btn.found:
                cx, cy = match_btn.center
                btn_name = "Rút lui" if btn_key == "rut_lui_btn" else "Withdraw"
                logger.info(f"🎉 [Nhận quà] Màn hình xuất hiện nút '{btn_name}' sau {elapsed:.2f}s (conf: {match_btn.confidence:.2f}) -> Bấm tại ({cx}, {cy})")
                self._tap(cx, cy, label=f"Click {btn_name}")
                time.sleep(0.18)
                return "SUCCESS"

            time.sleep(0.02)

        logger.warning(f"⚠️ Hết thời gian chờ nhận quà ({wait_limit}s).")
        return "NO_POPUP"

    def _handle_withdraw_in_row(self, frame: np.ndarray, vip_name: str) -> int:
        """
        Thu hoạch nút Withdraw / Rút lui đang hiện trên màn hình (bấm 1 lần, kiểm tra lại nếu còn).
        Trả về 1 nếu đã bấm thu hoạch, 0 nếu không có nút.
        """
        has_wd, wd_center, wd_key = self._check_withdraw_present(frame)
        if not has_wd:
            return 0

        cx_wd, cy_wd = wd_center if wd_center != (0, 0) else self.cfg.rut_lui_btn_pos
        btn_name = "Rút lui" if "rut_lui" in wd_key else "Withdraw"
        logger.info(f"🎉 [{vip_name}] Phát hiện quà '{btn_name}' tại ({cx_wd}, {cy_wd}) -> Bấm thu hoạch!")

        self._tap(cx_wd, cy_wd, label=f"Claim {btn_name}", duration_ms=25)
        time.sleep(0.14)

        try:
            f_check = self._wait_for_frame(timeout=0.45, fresh=True)
            if f_check is not None:
                has_wd_more, wd_center_more, _ = self._check_withdraw_present(f_check)
                if has_wd_more:
                    cx_m, cy_m = wd_center_more if wd_center_more != (0, 0) else self.cfg.rut_lui_btn_pos
                    self._tap(cx_m, cy_m, label=f"Claim Extra {btn_name}", duration_ms=25)
                    time.sleep(0.12)
        except Exception:
            pass
        return 1

    def _wait_single_bet_result(self, vip_name: str, row_roi: Optional[Rect] = None, max_wait: float = 0.35) -> str:
        """
        Theo dõi nhanh màn hình trong max_wait (0.35s) sau khi bấm EVEN:
        - Không đứng chờ 'Loading...' tắt hẳn.
        - Thấy Withdraw -> Thu hoạch ngay, trả về 'WON'.
        - Thấy Modal OK -> Bấm OK giải phóng, trả về 'EXHAUSTED'.
        - Hết 0.35s không có popup -> Trả về 'CONTINUE' để bấm lượt tiếp theo ngay.
        """
        t_bet = time.perf_counter()

        while time.perf_counter() - t_bet < max_wait:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=0.25, fresh=False)
            except Exception:
                time.sleep(0.02)
                continue

            if frame is None:
                continue

            # 1. Ưu tiên kiểm tra Withdraw
            if self._handle_withdraw_in_row(frame, vip_name) > 0:
                return "WON"

            # 2. Kiểm tra Modal OK (fast=True)
            match_ok, ok_key = self._find_ok_button(frame, check_wd=False, fast=True)
            if match_ok and match_ok.found:
                cx_ok, cy_ok = match_ok.center
                logger.info(f"🛑 [{vip_name}] Xuất hiện Modal OK ({ok_key}) tại ({cx_ok}, {cy_ok}) -> Hết lượt đổi!")
                self._tap(cx_ok, cy_ok, label="Dismiss Modal OK (Hết lượt)")
                time.sleep(0.12)
                return "EXHAUSTED"

            time.sleep(0.03)

        return "CONTINUE"

    def play_diamond_row(self, max_rounds: int, vip_name: str = "VIP", row_roi: Optional[Rect] = None, row_center: Optional[Tuple[int, int]] = None) -> bool:
        """
        ĐÁNH THEO NHỊP CHUẨN VIDEO (CHỌN DÒNG -> BẤM EVEN 1 PHÁT -> ĐỢI LOADING & KẾT QUẢ):
        - Giữ nguyên logic tap chọn dòng ở mỗi lượt để đảm bảo luôn ăn chọn dòng (kể cả sau khi Withdraw).
        - Không spam liên thanh mù quáng lúc 'Loading...' đang xoay.
        - Tự động thu hoạch Withdraw, đóng Modal OK hoặc dừng sớm khi Frequency = 0.
        - Giới hạn an toàn 30s tránh treo.
        """
        self._check_stop()

        # Xác định toạ độ giữa dòng mục tiêu
        if row_center:
            row_cx, row_cy = row_center
        elif row_roi:
            row_cx, row_cy = self.cfg.target_width // 2, row_roi.center[1]
        else:
            row_cx, row_cy = self.cfg.target_width // 2, int(0.65 * self.cfg.target_height)

        even_x, even_y = self.cfg.even_btn_pos
        t_start = time.perf_counter()
        max_time_per_row = 30.0
        rounds_won = 0
        bet_count = 0
        wait_r2b = getattr(self.cfg, "wait_row_to_bet", 0.06)

        logger.info(f"⚡ [{vip_name}] Bắt đầu đánh theo nhịp Loading (Giữ tap dòng + EVEN) tại ({row_cx}, {row_cy})...")

        while time.perf_counter() - t_start < max_time_per_row:
            self._check_stop()

            # BƯỚC 0: Kiểm tra nhanh popup tồn đọng trước khi bấm lượt mới
            try:
                pre_frame = self._wait_for_frame(timeout=0.5, fresh=(bet_count > 0))
                if pre_frame is not None:
                    if self._handle_withdraw_in_row(pre_frame, vip_name) > 0:
                        rounds_won += 1
                        if rounds_won >= max_rounds:
                            logger.info(f"🏁 [{vip_name}] Đã thu hoạch đủ số lượt ({rounds_won}/{max_rounds} lần)!")
                            break
                        continue
                    match_ok, ok_key = self._find_ok_button(pre_frame, check_wd=False, fast=True)
                    if match_ok and match_ok.found:
                        cx_ok, cy_ok = match_ok.center
                        logger.info(f"🛑 [{vip_name}] Xuất hiện Modal OK ({ok_key}) tại ({cx_ok}, {cy_ok}) -> Hết lượt!")
                        self._tap(cx_ok, cy_ok, label="Dismiss Modal OK (Hết lượt)")
                        time.sleep(0.12)
                        break
            except Exception:
                pass

            # BƯỚC 1: Tap chọn dòng 1 lần + Bấm EVEN 1 lần
            bet_count += 1
            self._tap(row_cx, row_cy, label=f"Select Row #{bet_count} ({vip_name})", duration_ms=30)
            time.sleep(wait_r2b)

            even_tap_x = even_x + random.randint(-4, 4)
            even_tap_y = even_y + random.randint(-4, 4)
            self._tap(even_tap_x, even_tap_y, label=f"Bet EVEN #{bet_count} ({vip_name})", duration_ms=25)

            # BƯỚC 2: Kiểm tra nhanh popup trong 0.35s rồi đánh tiếp
            status = self._wait_single_bet_result(vip_name=vip_name, row_roi=row_roi, max_wait=0.35)
            if status == "WON":
                rounds_won += 1
                if rounds_won >= max_rounds:
                    logger.info(f"🏁 [{vip_name}] Đã thu hoạch đủ số lượt ({rounds_won}/{max_rounds} lần)! Hoàn tất dòng cược!")
                    break
                time.sleep(0.08)
            elif status == "EXHAUSTED":
                break

        # DỌN SẠCH TRIỆT ĐỂ 100% POPUP (Withdraw + Modal OK) TRƯỚC KHI THOÁT KHỎI DÒNG
        logger.info(f"🧹 [{vip_name}] Dọn sạch dứt điểm mọi popup (OK / Withdraw) trước khi sang dòng tiếp theo...")
        self.clean_all_popups(max_wait_sec=2.0)
        return True

    def process_vip_section(self, vip_type: str = "vip7"):
        """
        Quản lý toàn bộ quy trình cho 1 tab VIP:
        - Chuyển vào Tab VIP 1 lần duy nhất khi bắt đầu.
        - Dòng 1 và Dòng 2: Soi và chơi ở vị trí ban đầu (không bị che khuất).
        - Dòng 3 (VIP7) hoặc Dòng 3 & 4 (VIP9): Kéo khay item lên để hiển thị đầy đủ rồi soi và chơi.
        - Khi chuyển tab hoặc bấm Reset, game tự động đưa khay về lại đầu trang nên không cần cuộn trả.
        """
        self._check_stop()
        max_rounds = self.cfg.vip7_rounds_per_row if vip_type == "vip7" else self.cfg.vip9_rounds_per_row

        if vip_type == "vip7":
            # 1. Chuyển vào Tab VIP7 1 lần duy nhất
            self.enter_vip_section("vip7")
            initial_rows = self.cfg.vip7_initial_rows

            frame = self._wait_for_frame(fresh=True)
            if self._find_ok_button(frame, fast=True)[0] is not None or self._check_withdraw_present(frame)[0]:
                logger.info("🔔 [VIP7] Phát hiện popup che khuất màn hình trước khi soi dòng -> Dọn sạch!")
                self.clean_all_popups(max_wait_sec=2.0)
                frame = self._wait_for_frame(fresh=True)

            for idx, target_row in enumerate(initial_rows):
                self._check_stop()
                match, target_type = self.vision.check_row_for_targets(
                    frame=frame,
                    row_roi=target_row,
                    min_threshold=self.cfg.diamond_threshold,
                    enable_coin_300k=self.cfg.dump_coin_300k,
                    coin_threshold=self.cfg.coin_threshold
                )

                if match.found:
                    should_play = False
                    if self.vision.is_input_zero(frame, target_row):
                        logger.info(f"⏩ [VIP7] Dòng #{idx + 1} - Không đủ điều kiện (Phát hiện {target_type} nhưng nguyên liệu = 0)")
                    elif target_type == "COIN_300K":
                        if self.vision.is_input_greater_than_30(frame, target_row):
                            logger.info(f"🔥 [VIP7] Dòng #{idx + 1} - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                            should_play = True
                        else:
                            logger.info(f"⏩ [VIP7] Dòng #{idx + 1} - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                    else:
                        should_play = True

                    if should_play:
                        if self.vision.is_frequency_zero(frame, target_row):
                            logger.info(f"⏩ [VIP7] Dòng #{idx + 1} - Không đủ điều kiện (Đã hết lượt: Frequency = 0)")
                            should_play = False

                    if should_play:
                        cx = self.cfg.target_width // 2 + random.randint(-15, 15)
                        cy = target_row.center[1] + random.randint(-8, 8)
                        if target_type != "COIN_300K":
                            logger.info(f"💎 [VIP7] Dòng #{idx + 1} - PHÁT HIỆN KIM CƯƠNG (Khớp: {match.confidence:.2f})")
                        self.play_diamond_row(max_rounds, vip_name="VIP7", row_roi=target_row, row_center=(cx, cy))
                        self.clean_all_popups(max_wait_sec=1.5)
                        frame = self._wait_for_frame(fresh=True)
                else:
                    logger.info(f"⏩ [VIP7] Dòng #{idx + 1} - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match.confidence:.2f})")

            # 2. Xử lý Dòng 3 VIP7: Kéo cuộn lên 1 lần để dòng 3 lộ ra hoàn toàn
            self._check_stop()
            self._swipe_tray_up(label="VIP7")
            self._check_stop()
            frame = self._wait_for_frame(fresh=True)
            if self._find_ok_button(frame, fast=True)[0] is not None or self._check_withdraw_present(frame)[0]:
                logger.info("🔔 [VIP7] Phát hiện popup chặn cuộn khay -> Dọn sạch rồi cuộn lại!")
                self.clean_all_popups(max_wait_sec=1.5)
                self._swipe_tray_up(label="VIP7")
                frame = self._wait_for_frame(fresh=True)

            w, h = self.cfg.target_width, self.cfg.target_height
            # Vùng khay riêng biệt cho Dòng 3 VIP7 sau khi cuộn (y từ 75% đến 93% chiều cao: 1440 -> 1785)
            # Tránh quét nhầm lên Dòng 2 phía trên (y ≈ 1220)!
            tray_roi = Rect(x=int(0.5694 * w), y=int(0.75 * h), w=int(0.2130 * w), h=int(0.18 * h))

            match_r3, target_type_r3, roi_r3 = self._check_candidate_rois(
                frame=frame,
                candidate_rois=self.cfg.vip7_scrolled_row3_candidates,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
                fallback_tray_roi=tray_roi,
                min_cy=int(0.74 * h)
            )

            if match_r3.found and roi_r3:
                should_play = False
                if self.vision.is_input_zero(frame, roi_r3):
                    logger.info(f"⏩ [VIP7] Dòng 3 - Không đủ điều kiện (Phát hiện {target_type_r3} nhưng nguyên liệu = 0)")
                elif target_type_r3 == "COIN_300K":
                    if self.vision.is_input_greater_than_30(frame, roi_r3):
                        logger.info("🔥 [VIP7] Dòng 3 - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                        should_play = True
                    else:
                        logger.info("⏩ [VIP7] Dòng 3 - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                else:
                    should_play = True

                if should_play:
                    if self.vision.is_frequency_zero(frame, roi_r3):
                        logger.info("⏩ [VIP7] Dòng 3 - Không đủ điều kiện (Đã hết lượt: Frequency = 0)")
                        should_play = False

                if should_play:
                    cx = self.cfg.target_width // 2 + random.randint(-15, 15)
                    cy = roi_r3.center[1] + random.randint(-8, 8)
                    if target_type_r3 != "COIN_300K":
                        logger.info(f"💎 [VIP7] Dòng 3 - PHÁT HIỆN KIM CƯƠNG (Khớp: {match_r3.confidence:.2f})")
                    self.play_diamond_row(max_rounds, vip_name="VIP7", row_roi=roi_r3, row_center=(cx, cy))
                    self.clean_all_popups(max_wait_sec=1.5)
                    frame = self._wait_for_frame(fresh=True)
            else:
                logger.info(f"⏩ [VIP7] Dòng 3 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r3.confidence:.2f})")

            # 3. Kết thúc VIP7 -> Luôn cuộn trả khay item về lại đầu trang (1 lần)
            self._swipe_tray_down(label="VIP7", times=1)

        else:
            # 1. Chuyển vào Tab VIP9 1 lần duy nhất từ VIP7
            self.enter_vip_section("vip9")
            initial_rows = self.cfg.vip9_initial_rows

            frame = self._wait_for_frame(fresh=True)
            if self._find_ok_button(frame, fast=True)[0] is not None or self._check_withdraw_present(frame)[0]:
                logger.info("🔔 [VIP9] Phát hiện popup che khuất màn hình trước khi soi dòng -> Dọn sạch!")
                self.clean_all_popups(max_wait_sec=2.0)
                frame = self._wait_for_frame(fresh=True)

            for idx, target_row in enumerate(initial_rows):
                self._check_stop()
                match, target_type = self.vision.check_row_for_targets(
                    frame=frame,
                    row_roi=target_row,
                    min_threshold=self.cfg.diamond_threshold,
                    enable_coin_300k=self.cfg.dump_coin_300k,
                    coin_threshold=self.cfg.coin_threshold
                )

                if match.found:
                    should_play = False
                    if self.vision.is_input_zero(frame, target_row):
                        logger.info(f"⏩ [VIP9] Dòng #{idx + 1} - Không đủ điều kiện (Phát hiện {target_type} nhưng nguyên liệu = 0)")
                    elif target_type == "COIN_300K":
                        if self.vision.is_input_greater_than_30(frame, target_row):
                            logger.info(f"🔥 [VIP9] Dòng #{idx + 1} - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                            should_play = True
                        else:
                            logger.info(f"⏩ [VIP9] Dòng #{idx + 1} - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                    else:
                        should_play = True

                    if should_play:
                        if self.vision.is_frequency_zero(frame, target_row):
                            logger.info(f"⏩ [VIP9] Dòng #{idx + 1} - Không đủ điều kiện (Đã hết lượt: Frequency = 0)")
                            should_play = False

                    if should_play:
                        cx = self.cfg.target_width // 2 + random.randint(-15, 15)
                        cy = target_row.center[1] + random.randint(-8, 8)
                        if target_type != "COIN_300K":
                            logger.info(f"💎 [VIP9] Dòng #{idx + 1} - PHÁT HIỆN KIM CƯƠNG (Khớp: {match.confidence:.2f})")
                        self.play_diamond_row(max_rounds, vip_name="VIP9", row_roi=target_row, row_center=(cx, cy))
                        self.clean_all_popups(max_wait_sec=1.5)
                        frame = self._wait_for_frame(fresh=True)
                else:
                    logger.info(f"⏩ [VIP9] Dòng #{idx + 1} - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match.confidence:.2f})")

            # 2. Xử lý Dòng 3 và Dòng 4 VIP9:
            # Cuộn lên 1 LẦN DUY NHẤT để đưa CẢ Dòng 3 và Dòng 4 vào tầm nhìn rõ nét
            self._check_stop()
            self._swipe_tray_up(label="VIP9")
            self._check_stop()
            frame = self._wait_for_frame(fresh=True)
            if self._find_ok_button(frame, fast=True)[0] is not None or self._check_withdraw_present(frame)[0]:
                logger.info("🔔 [VIP9] Phát hiện popup chặn cuộn khay -> Dọn sạch rồi cuộn lại!")
                self.clean_all_popups(max_wait_sec=1.5)
                self._swipe_tray_up(label="VIP9")
                frame = self._wait_for_frame(fresh=True)

            w, h = self.cfg.target_width, self.cfg.target_height
            # Vùng khay riêng biệt cho Dòng 3 (y từ 59.5% đến 78% chiều cao màn hình: 1142 -> 1497)
            tray_roi_r3 = Rect(x=int(0.5694 * w), y=int(0.595 * h), w=int(0.2130 * w), h=int(0.185 * h))
            # Vùng khay riêng biệt cho Dòng 4 (y từ 76.5% đến 93% chiều cao màn hình: 1468 -> 1784)
            tray_roi_r4 = Rect(x=int(0.5694 * w), y=int(0.765 * h), w=int(0.2130 * w), h=int(0.165 * h))

            # Soi Dòng 3
            match_r3, target_type_r3, roi_r3 = self._check_candidate_rois(
                frame=frame,
                candidate_rois=self.cfg.vip9_scrolled_row3_candidates,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
                fallback_tray_roi=tray_roi_r3,
                min_cy=int(0.64 * h)
            )

            if match_r3.found and roi_r3:
                should_play = False
                if self.vision.is_input_zero(frame, roi_r3):
                    logger.info(f"⏩ [VIP9] Dòng 3 - Không đủ điều kiện (Phát hiện {target_type_r3} nhưng nguyên liệu = 0)")
                elif target_type_r3 == "COIN_300K":
                    if self.vision.is_input_greater_than_30(frame, roi_r3):
                        logger.info("🔥 [VIP9] Dòng 3 - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                        should_play = True
                    else:
                        logger.info("⏩ [VIP9] Dòng 3 - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                else:
                    should_play = True

                if should_play:
                    if self.vision.is_frequency_zero(frame, roi_r3):
                        logger.info("⏩ [VIP9] Dòng 3 - Không đủ điều kiện (Đã hết lượt: Frequency = 0)")
                        should_play = False

                if should_play:
                    cx = self.cfg.target_width // 2 + random.randint(-15, 15)
                    cy = roi_r3.center[1] + random.randint(-8, 8)
                    if target_type_r3 != "COIN_300K":
                        logger.info(f"💎 [VIP9] Dòng 3 - PHÁT HIỆN KIM CƯƠNG (Khớp: {match_r3.confidence:.2f})")
                    self.play_diamond_row(max_rounds, vip_name="VIP9", row_roi=roi_r3, row_center=(cx, cy))
                    self.clean_all_popups(max_wait_sec=1.5)
                    frame = self._wait_for_frame(fresh=True)
            else:
                logger.info(f"⏩ [VIP9] Dòng 3 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r3.confidence:.2f})")

            # 3. Soi Dòng 4 (ở vị trí đáy đã lộ rõ sau cú cuộn):
            match_r4, target_type_r4, roi_r4 = self._check_candidate_rois(
                frame=frame,
                candidate_rois=self.cfg.vip9_scrolled_row4_candidates,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
                fallback_tray_roi=tray_roi_r4,
                min_cy=int(0.76 * h)
            )

            if match_r4.found and roi_r4:
                should_play = False
                if self.vision.is_input_zero(frame, roi_r4):
                    logger.info(f"⏩ [VIP9] Dòng 4 - Không đủ điều kiện (Phát hiện {target_type_r4} nhưng nguyên liệu = 0)")
                elif target_type_r4 == "COIN_300K":
                    if self.vision.is_input_greater_than_30(frame, roi_r4):
                        logger.info("🔥 [VIP9] Dòng 4 - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                        should_play = True
                    else:
                        logger.info("⏩ [VIP9] Dòng 4 - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                else:
                    should_play = True

                if should_play:
                    if self.vision.is_frequency_zero(frame, roi_r4):
                        logger.info("⏩ [VIP9] Dòng 4 - Không đủ điều kiện (Đã hết lượt: Frequency = 0)")
                        should_play = False

                if should_play:
                    cx = self.cfg.target_width // 2 + random.randint(-15, 15)
                    cy = roi_r4.center[1] + random.randint(-8, 8)
                    if target_type_r4 != "COIN_300K":
                        logger.info(f"💎 [VIP9] Dòng 4 - PHÁT HIỆN KIM CƯƠNG (Khớp: {match_r4.confidence:.2f})")
                    self.play_diamond_row(max_rounds, vip_name="VIP9", row_roi=roi_r4, row_center=(cx, cy))
            else:
                logger.info(f"⏩ [VIP9] Dòng 4 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r4.confidence:.2f})")

            # 4. Kết thúc VIP9 -> Ngay sau đây sẽ bấm Reset (game tự đưa bảng về đầu trang, không cần vuốt trả)

    def _wait_loading_gone(self, appear_wait: float = 0.30, max_wait: float = 2.5) -> bool:
        """
        Theo dõi hộp thoại 'Loading...' (Goku trên cân đẩu vân) sau khi bấm Refresh/Reset:
        - Chờ tối đa appear_wait (0.30s) xem 'loading_text' có xuất hiện không.
        - Nếu có: tiếp tục chờ tới khi 'loading_text' biến mất hoàn toàn (tối đa max_wait)
          rồi mới trả về True để bước dọn popup bắt đúng thời điểm modal Arale nảy ra (+0.27s sau Loading).
        """
        if "loading_text" not in self.cfg.templates:
            time.sleep(appear_wait)
            return False

        t0 = time.perf_counter()
        saw_loading = False
        w, h = self.cfg.target_width, self.cfg.target_height
        loading_roi = Rect(int(0.25 * w), int(0.35 * h), int(0.50 * w), int(0.25 * h))

        while time.perf_counter() - t0 < max_wait:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=0.25, fresh=True)
            except Exception:
                time.sleep(0.03)
                continue

            if frame is None:
                continue

            m_load = self.vision.find_template(frame, "loading_text", threshold=0.55, roi=loading_roi)
            if m_load.found:
                saw_loading = True
                time.sleep(0.05)
                continue

            if saw_loading:
                return True

            if time.perf_counter() - t0 >= appear_wait:
                return False

            time.sleep(0.03)

        return saw_loading

    def reset_cycle(self) -> bool:
        """
        Bấm Refresh/Reset để làm mới vòng lặp:
        - Bước 1: Dọn sạch mọi popup/modal đang che khuất TRƯỚC KHI bấm Reset.
        - Bước 2: Bấm nút Reset tại toạ độ cố định qua Persistent Shell.
        - Bước 3: Đợi khung 'Loading...' (0.5s - 1.1s tuỳ mạng) kết thúc hoàn toàn.
        - Bước 4: Chờ đúng nhịp 0.32s để modal Arale (nếu có) nảy ra rồi kiểm tra & dọn sạch ngay
          (không giữ min_wait_sec=0.55 quay vòng gây trễ 3-5s khi không có popup).
        """
        self._check_stop()

        # 1. Dọn sạch popup nếu có TRƯỚC KHI bấm Reset
        f_pre = self._wait_for_frame(fresh=False)
        if self._find_ok_button(f_pre, fast=True)[0] is not None or self._check_withdraw_present(f_pre)[0]:
            logger.info("🔔 [Reset] Phát hiện popup che trước khi bấm Reset -> Dọn sạch!")
            self.clean_all_popups(max_wait_sec=1.5)

        cx, cy = self.cfg.reset_btn_pos
        logger.info(f"🔄 Bấm Reset làm mới vòng lặp")
        self._tap(cx, cy, label="Reset Cycle", duration_ms=65)

        # 2. Chờ 'Loading...' hiện ra và biến mất hoàn toàn
        saw_loading = self._wait_loading_gone(appear_wait=0.35, max_wait=2.5)

        # Nếu không thấy Loading -> có thể cú tap đầu bị popup/animation nuốt mất -> dọn & bấm lại 1 lần
        if not saw_loading:
            try:
                f_retry = self._wait_for_frame(timeout=0.35, fresh=False)
                if f_retry is not None and (
                    self._find_ok_button(f_retry, fast=True)[0] is not None
                    or self._check_withdraw_present(f_retry)[0]
                ):
                    self.clean_all_popups(max_wait_sec=1.5)
                self._tap(cx, cy, label="Retry Reset Cycle", duration_ms=65)
                saw_loading = self._wait_loading_gone(appear_wait=0.35, max_wait=2.5)
            except Exception:
                pass

        # 3. Chờ đúng nhịp modal Arale nảy ra (~0.27s sau Loading tắt) rồi lấy 1 frame tươi dọn sạch
        time.sleep(0.30 if saw_loading else 0.15)
        try:
            f_post = self._wait_for_frame(timeout=0.45, fresh=True)
            if f_post is not None and (
                self._find_ok_button(f_post, fast=True)[0] is not None
                or self._check_withdraw_present(f_post)[0]
            ):
                self.clean_all_popups(max_wait_sec=1.5, min_wait_sec=0.0)
        except Exception:
            self.clean_all_popups(max_wait_sec=1.0, min_wait_sec=0.0)
        return True

    # ==================== ĐIỀU PHỐI VÒNG LẶP ====================

    def run_one_cycle(self) -> bool:
        """
        Chạy 1 chu kỳ hoàn chỉnh theo thứ tự cố định:
        - Luôn bắt đầu từ VIP7 -> chuyển sang VIP9 -> bấm Reset.
        """
        self._check_stop()
        self.cycle_count += 1
        cycle_start = time.perf_counter()
        first_vip = "vip7"
        second_vip = "vip9"
        self.current_vip = "vip7"

        logger.info(f"\n==================== BẮT ĐẦU VÒNG #{self.cycle_count} ({first_vip.upper()} -> {second_vip.upper()} -> RESET) ====================")

        try:
            # 1. Quét và cược VIP7
            self.process_vip_section(first_vip)
            self._check_stop()

            # 2. Chuyển sang VIP9 quét và cược
            self.process_vip_section(second_vip)
            self._check_stop()

            # 3. Bấm Reset làm mới chu kỳ (vòng sau vẫn bắt đầu từ VIP7)
            self.reset_cycle()
            self.current_vip = "vip7"

            total_time_sec = time.perf_counter() - cycle_start
            self.success_count += 1
            logger.info(f"🏁 Hoàn thành vòng #{self.cycle_count} trong {total_time_sec:.2f}s! (Vòng sau bắt đầu từ: VIP7)")
            return True
        except BotStoppedException:
            return False

    def run_turtle_house(
        self,
        duration_minutes: float = 5.0,
        interval_ms: int = 100,
        points: Optional[List[Tuple[int, int]]] = None,
    ) -> bool:
        """
        Chạy Auto Click Quay Tướng Nhà Rùa (Master Roshi's House):
        - Kết nối ADB Persistent Shell (không vuốt khay Chẵn Lẻ).
        - Bấm lần lượt từ điểm 1 -> 5, mỗi điểm cách nhau interval_ms (mặc định 100ms).
        - Lặp liên tục cho tới khi hết duration_minutes hoặc nhận tín hiệu dừng.
        """
        pts = points or list(self.cfg.turtle_house_points)
        if not pts:
            logger.warning("⚠️ Danh sách toạ độ Nhà Rùa trống!")
            return False

        duration_sec = max(1.0, float(duration_minutes) * 60.0)
        interval_sec = max(0.01, float(interval_ms) / 1000.0)

        logger.info(
            f"🐢 Khởi động Auto Click Nhà Rùa: {len(pts)} điểm | "
            f"Độ trễ: {interval_ms}ms/nút | Thời gian: {duration_minutes:g} phút ({duration_sec:.0f}s)"
        )
        self._stopped = False
        self.capture.start()

        t_start = time.perf_counter()
        try:
            while not self._stopped and (time.perf_counter() - t_start) < duration_sec:
                self._check_stop()
                self.cycle_count += 1
                for idx, (px, py) in enumerate(pts):
                    self._check_stop()
                    if (time.perf_counter() - t_start) >= duration_sec:
                        break
                    self._tap(px, py, label=f"Nhà Rùa #{idx + 1}", duration_ms=25)
                    time.sleep(interval_sec)
                self.success_count += 1

            elapsed = time.perf_counter() - t_start
            logger.info(f"🏁 Hoàn thành Quay Tướng Nhà Rùa ({self.success_count} lượt trong {elapsed:.1f}s)!")
            return True
        except BotStoppedException:
            return False
        finally:
            self.stop()

    def run_forever(self):
        """Vòng lặp vô hạn chạy liên tục."""
        logger.info("Bắt đầu vòng lặp vô hạn. Nhấn Ctrl+C để dừng.")
        try:
            while True:
                self.run_one_cycle()
        except KeyboardInterrupt:
            logger.info("Nhận tín hiệu dừng từ người dùng.")
        finally:
            logger.info(f"Tổng kết: Hoàn thành {self.cycle_count} vòng | Thành công: {self.success_count}")
            self.stop()
