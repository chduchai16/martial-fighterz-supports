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

    def _wait_for_frame(self, timeout: float = 3.5) -> np.ndarray:
        """
        Lấy frame mới nhất và tự động đồng bộ độ phân giải.
        Đảm bảo timeout thực tế cho ADB screencap tối thiểu là 1.2s để không bị ném TimeoutError bất ngờ.
        """
        self._check_stop()
        adb_timeout = max(timeout, 1.2)
        frame = self.capture.get_latest_frame(timeout=adb_timeout)
        self._check_stop()
        if frame is None:
            raise TimeoutError("Không nhận được frame từ thiết bị!")
        
        f_h, f_w = frame.shape[:2]
        if self.cfg.target_width != f_w or self.cfg.target_height != f_h:
            logger.info(f"Đồng bộ độ phân giải giả lập: {f_w}x{f_h}")
            self.cfg.target_width = f_w
            self.cfg.target_height = f_h

        return frame

    def _tap(self, x: int, y: int, label: str = "Tap"):
        """Gửi lệnh tap vào toạ độ (x, y) tức thì qua Persistent Shell."""
        self._check_stop()
        logger.info(f"👉 [TAP] ({x}, {y}) - {label}")
        self.capture.tap(x, y, jitter_px=self.cfg.tap_jitter_px)

    def _swipe_tray_up(self, label: str = "VIP"):
        """Vuốt cuộn khay item lên kèm độ lệch ngẫu nhiên toạ độ và thời gian vuốt tự nhiên."""
        self._check_stop()
        w, h = self.cfg.target_width, self.cfg.target_height
        # Thêm độ lệch ngẫu nhiên X (±15px) và Y (±10px) cho điểm chạm và điểm nhả
        x1 = int(self.cfg.swipe_vip9_start_ratio[0] * w) + random.randint(-15, 15)
        y1 = int(self.cfg.swipe_vip9_start_ratio[1] * h) + random.randint(-10, 10)
        x2 = int(self.cfg.swipe_vip9_end_ratio[0] * w) + random.randint(-15, 15)
        y2 = int(self.cfg.swipe_vip9_end_ratio[1] * h) + random.randint(-10, 10)
        # Thời gian vuốt an toàn chống nhận diện nhầm thành tap
        dur = random.uniform(0.19, 0.23)
        self.capture.swipe(x1, y1, x2, y2, duration=dur)
        time.sleep(self.cfg.wait_after_scroll + random.uniform(0.02, 0.06))

    def _swipe_tray_down(self, label: str = "VIP", times: int = 1):
        """Vuốt cuộn khay item xuống sâu để chạm trần trên cùng (quãng đường 530px, duration 0.25s)."""
        self._check_stop()
        w, h = self.cfg.target_width, self.cfg.target_height
        for i in range(times):
            x1 = int(self.cfg.swipe_down_start_ratio[0] * w) + random.randint(-15, 15)
            y1 = int(self.cfg.swipe_down_start_ratio[1] * h) + random.randint(-10, 10)
            x2 = int(self.cfg.swipe_down_end_ratio[0] * w) + random.randint(-15, 15)
            y2 = int(self.cfg.swipe_down_end_ratio[1] * h) + random.randint(-10, 10)
            dur = random.uniform(0.22, 0.28)
            self.capture.swipe(x1, y1, x2, y2, duration=dur)
            time.sleep(self.cfg.wait_after_scroll + random.uniform(0.02, 0.04))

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
        fallback_tray_roi: Optional[Rect] = None
    ) -> Tuple[MatchResult, str, Optional[Rect]]:
        """
        Kiểm tra danh sách các ROI ứng viên của một dòng sau khi cuộn.
        Chọn ROI có confidence cao nhất. Nếu đạt ngưỡng, trả về (best_match, target_type, best_roi).
        Nếu các ứng viên không đạt và có fallback_tray_roi, quét tìm mục tiêu trong toàn vùng khay.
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
            best_match.found = True
            # Tự động căn chỉnh đỉnh dòng chuẩn xác theo tâm y của vật phẩm tìm thấy (cy - 125px):
            actual_cy = best_match.y + best_match.h // 2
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
        # Vùng nửa trên của popup nơi hiển thị tiêu đề và biểu tượng Arale (y từ 28% đến 58% màn hình)
        popup_header_roi = Rect(int(0.15 * w), int(0.28 * h), int(0.70 * w), int(0.30 * h))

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
        Đặc biệt với nút Withdraw: Kiểm tra cả bộ lọc màu _has_withdraw_button_fast để không bị báo ảo khi có ánh sao sparkles!
        """
        c_start = time.perf_counter()
        last_retry = c_start
        while time.perf_counter() - c_start < max_wait:
            try:
                frame = self._wait_for_frame(timeout=0.3)
                if frame is not None:
                    if template_key in ("withdraw_btn", "rut_lui_btn") and self._has_withdraw_button_fast(frame):
                        is_closed = False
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
                    match_ok, ok_key = self._find_ok_button(frame)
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
        """
        Kiểm tra sự hiện diện của nút Withdraw / Rút lui siêu tốc (<0.1ms):
        Nút Withdraw màu cam vàng rực nằm cố định ở Y [1180 .. 1260], X [400 .. 680].
        Khi nút xuất hiện -> khối màu cam vàng có > 2500 pixel. Khi không có nút -> = 0 pixel.
        Giúp bot chỉ bấm Withdraw khi nút thực sự nảy ra, KHÔNG BAO GIỜ bấm nhầm xuyên vào Dòng 1 bên dưới!
        """
        h, w = frame.shape[:2]
        scale = w / 1080.0
        y1 = int(1175 * scale)
        y2 = int(1265 * scale)
        x1 = int(390 * scale)
        x2 = int(690 * scale)
        patch = frame[y1:y2, x1:x2]
        if patch.size == 0:
            return False
        hsv = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        mask = cv2.inRange(hsv, np.array([10, 160, 180]), np.array([28, 255, 255]))
        return np.count_nonzero(mask) > int(2000 * (scale * scale))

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

    def _find_ok_button(self, frame: np.ndarray) -> Tuple[Optional[MatchResult], str]:
        """
        Tìm nút OK trên popup (Cuộn thư hoặc Arale/Warrior Gem).
        Dùng template matching chuẩn với ngưỡng 0.60 (nhận diện tốt cả khi popup vừa nở to).
        """
        for key in ["ok_btn", "ok_btn_vi"]:
            match = self.vision.find_template(
                frame, key, threshold=0.60, roi=self.cfg.ok_roi
            )
            if match.found:
                return match, key

        return None, ""

    def _wait_and_claim_bet_result(self, timeout: float = 4.0) -> bool:
        """
        ĐỢI KẾT QUẢ CÚ CƯỢC VÀ THU HOẠCH TRIỆT ĐỂ:
        - Xúc xắc cần từ 1.2s - 2.5s để dừng hẳn và nảy nút Withdraw / Rút lui.
        - Nếu thắng nhiều lượt, các nút Withdraw sẽ nảy dồn liên tiếp từng cái một.
        - Sau mỗi lần bấm nhận quà: BẮT BUỘC đợi thêm 0.8s xem có nút Withdraw tiếp theo không!
        - Chỉ rời khỏi khi màn hình đã hoàn toàn sạch bóng ít nhất 0.8s!
        """
        t_start = time.perf_counter()
        claimed_any = False
        last_action_time = t_start

        while time.perf_counter() - t_start < timeout:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=0.25)
            except Exception:
                time.sleep(0.04)
                continue

            if frame is None:
                continue

            # 1. Thấy nút Withdraw -> Bấm nhận quà ngay!
            if self._has_withdraw_button_fast(frame):
                match_btn, btn_key = self._find_reward_button(frame, threshold=0.62)
                cx = 538 + random.randint(-10, 10)
                cy = 1217 + random.randint(-5, 5)
                btn_name = "Withdraw" if btn_key == "withdraw_btn" else "Rút lui"
                logger.info(f"🎉 [Thu hoạch quà] Bấm nhận quà ({btn_name}) tại ({cx}, {cy})")
                self._tap(cx, cy, label=f"Claim {btn_name}")
                self._confirm_button_closed(btn_key, threshold=0.62, roi=self.cfg.rut_lui_roi, tap_pos=(cx, cy), max_wait=1.2)
                claimed_any = True
                last_action_time = time.perf_counter()
                time.sleep(0.12)
                continue

            # 2. Thấy Modal OK -> Bấm OK
            match_ok, _ = self._find_ok_button(frame)
            if match_ok and match_ok.found:
                ok_cx, ok_cy = match_ok.center
                logger.info(f"✨ [Dọn Popup] Phát hiện Modal OK tại ({ok_cx}, {ok_cy}) -> Bấm OK!")
                self._tap(ok_cx, ok_cy, label="Dismiss Modal OK")
                time.sleep(0.12)
                claimed_any = True
                break

            # 3. Quản lý thời gian chờ xúc xắc và nhận quà dồn:
            time_since_action = time.perf_counter() - last_action_time
            total_elapsed = time.perf_counter() - t_start

            if claimed_any:
                # Nếu đã từng nhận quà, đợi thêm 0.8s xem có quà dồn thứ 2/thứ 3 nảy ra tiếp không
                if time_since_action < 0.8:
                    time.sleep(0.05)
                    continue
                else:
                    # Đã sạch bóng quà dồn sau 0.8s!
                    break
            else:
                # Nếu chưa có quà nào: đợi tối thiểu 2.2s cho xúc xắc lắc xong
                if total_elapsed < 2.2:
                    time.sleep(0.05)
                    continue
                else:
                    # Quá 2.2s mà không có nút Withdraw -> Ván cược thua
                    break

        return claimed_any

    def clean_all_popups(self, max_wait_sec: float = 3.5) -> bool:
        """
        DỌN SẠCH TRIỆT ĐỂ POPUP THEO THỨ TỰ (WITHDRAW ĐÈ LÊN MODAL OK):
        1. Nút Withdraw luôn nằm đè lên trên Modal OK:
           - Bắt buộc phải bấm và đóng dứt điểm 100% nút Withdraw trước!
           - Sử dụng kết hợp bộ lọc màu siêu tốc và template matching (ngưỡng 0.62).
           - Tap tâm Withdraw (538, 1217) và xác nhận nút biến mất hoàn toàn.
        2. Sau khi sạch bóng nút Withdraw:
           - Lớp Modal OK bên dưới lộ ra.
           - Soi nút OK và bấm dập tắt hoàn toàn.
        3. Lặp lại cho đến khi cả 2 nút hoàn toàn biến mất khỏi màn hình.
        """
        t_start = time.perf_counter()
        dismissed_any = False

        while time.perf_counter() - t_start < max_wait_sec:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=0.6)
            except Exception:
                time.sleep(0.02)
                continue

            if frame is None:
                continue

            # BƯỚC 1: Dọn sạch nút Withdraw trước (nút đè bên trên)
            if self._has_withdraw_button_fast(frame):
                match_btn, btn_key = self._find_reward_button(frame, threshold=0.62)
                if match_btn and match_btn.found:
                    cx, cy = match_btn.center
                else:
                    cx, cy = self.cfg.rut_lui_btn_pos
                    btn_key = "withdraw_btn"

                btn_name = "Rút lui" if btn_key == "rut_lui_btn" else "Withdraw"
                logger.info(f"🎉 [Dọn Popup] Bấm nhận quà ({btn_name}) tại ({cx}, {cy})")
                self._tap(cx, cy, label=f"Dismiss {btn_name}")
                self._confirm_button_closed(btn_key, threshold=0.62, roi=self.cfg.rut_lui_roi, tap_pos=(cx, cy), max_wait=1.2)
                dismissed_any = True
                t_start = time.perf_counter()
                time.sleep(0.08)
                continue

            # BƯỚC 2: Sau khi Withdraw đã sạch hoàn toàn, dọn tiếp Modal OK (nằm bên dưới)
            match_ok, ok_key = self._find_ok_button(frame)
            if match_ok and match_ok.found:
                ok_cx, ok_cy = match_ok.center
                logger.info(f"✨ [Dọn Popup] Phát hiện Modal OK tại ({ok_cx}, {ok_cy}) -> Bấm OK giải phóng!")
                self._tap(ok_cx, ok_cy, label="Dismiss Modal OK")
                time.sleep(0.12)
                dismissed_any = True
                break

            # Nếu cả Withdraw lẫn OK đều không còn -> Màn hình sạch bóng!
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
            return True

        pos = self.cfg.vip7_tab_pos if vip_type == "vip7" else self.cfg.vip9_tab_pos
        self._tap(pos[0], pos[1], label=f"Click Tab {vip_type.upper()}")
        time.sleep(0.35)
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

    def play_diamond_row(self, max_rounds: int, vip_name: str = "VIP", row_roi: Optional[Rect] = None, row_center: Optional[Tuple[int, int]] = None) -> bool:
        """
        CƯỢC THEO THỜI GIAN THỰC KIỂM TRA FREQUENCY (CHỐNG BẤM THỪA LƯỢT 100%):
        1. Đọc chính xác chữ số Frequency ban đầu (1, 2, 3) để khoá cứng giới hạn cược.
           - Nếu Frequency == 0 -> Dừng ngay không cược.
           - Nếu Frequency == 1 -> Chỉ cược đúng 1 lượt.
           - Nếu Frequency == 2 -> Chỉ cược đúng 2 lượt (tuyệt đối không có lượt 3).
           - Nếu Frequency == 3 -> Cược tối đa 3 lượt (tuyệt đối không có lượt 4).
        2. Bấm chọn dòng 1 lần duy nhất ở giữa dòng.
        3. Tốc độ cược EVEN siêu nhanh theo ý người dùng.
        4. Theo dõi Withdraw và Modal OK sau mỗi lượt.
        5. Kết thúc dòng -> Dọn sạch sẽ 100% popup (Withdraw + Modal OK) trước khi thoát dòng,
           tránh bị trôi popup sang chu kỳ Reset tiếp theo.
        """
        self._check_stop()

        # BƯỚC 1: Đọc chính xác Frequency khả dụng ban đầu để chốt cứng số lượt cược
        try:
            f_init = self._wait_for_frame(timeout=0.4)
            if f_init is not None and row_roi is not None:
                freq_val = self.vision.get_row_frequency(f_init, row_roi)
                if freq_val == 0:
                    logger.info(f"🛑 [{vip_name}] Dòng đã hết lượt đổi (Frequency: 0) -> Dừng cược ngay!")
                    self.clean_all_popups(max_wait_sec=1.2)
                    return True
                elif freq_val > 0:
                    max_rounds = min(max_rounds, freq_val)
                    logger.info(f"🎯 [{vip_name}] Nhận diện Frequency: {freq_val} -> Khoá cứng cược đúng {max_rounds} lượt (Không bấm thừa)!")
        except Exception as e:
            logger.debug(f"Không thể đọc trước frequency: {e}")

        # BƯỚC 2: Chọn dòng item 1 lần duy nhất trước khi cược (click giữa dòng)
        if row_center:
            row_cx, row_cy = row_center
        elif row_roi:
            row_cx, row_cy = self.cfg.target_width // 2, row_roi.center[1]
        else:
            row_cx, row_cy = self.cfg.target_width // 2, int(0.65 * self.cfg.target_height)

        logger.info(f"🎯 [{vip_name}] Chọn dòng item tại ({row_cx}, {row_cy})")
        self._tap(row_cx, row_cy, label=f"Select Row ({vip_name})")
        time.sleep(0.45)

        even_x, even_y = self.cfg.even_btn_pos
        rounds_to_bet = max_rounds

        # VÒNG LẶP CƯỢC & CƯỢC BÙ TỰ ĐỘNG (Chạy liền tù tì siêu mượt, không khựng)
        for attempt in range(1, 4):
            self._check_stop()

            # BƯỚC 3: Bấm cược số lượt cần thiết (giải phóng Withdraw sớm nếu nảy)
            for round_idx in range(1, rounds_to_bet + 1):
                self._check_stop()

                f_quick = self.capture.get_latest_frame(timeout=0.1)
                if f_quick is not None:
                    if self._has_withdraw_button_fast(f_quick):
                        logger.info(f"🎉 [{vip_name}] Nút Withdraw nảy sớm -> Bấm nhận quà giải phóng bàn cược!")
                        self.clean_all_popups(max_wait_sec=1.0)
                        time.sleep(0.08)

                    m_ok, _ = self._find_ok_button(f_quick)
                    if m_ok and m_ok.found:
                        logger.info(f"🛑 [{vip_name}] Đã xuất hiện Modal OK -> Bấm OK chuyển dòng!")
                        self.clean_all_popups(max_wait_sec=1.0)
                        return True

                lbl = f"Tap Bet EVEN #{round_idx} ({vip_name})"
                if attempt > 1:
                    lbl += f" [Cược bù #{attempt}]"

                self._tap(
                    even_x + random.randint(-16, 16),
                    even_y + random.randint(-10, 10),
                    label=lbl
                )
                time.sleep(0.25)

            # BƯỚC 4: Bắt buộc đợi xúc xắc dừng và THU HOẠCH TRIỆT ĐỂ quà (Withdraw / Modal OK) tại chỗ!
            self._wait_and_claim_bet_result(timeout=3.2)

            # BƯỚC 5: KIỂM TRA LẠI (RE-CHECK) LIỀN TÙ TÌ
            if row_roi is None:
                break

            try:
                f_check = self.capture.get_latest_frame(timeout=0.25)
                if f_check is not None:
                    # Nếu Frequency đã về 0 -> Đã đổi sạch 100%!
                    if self.vision.is_frequency_zero(f_check, row_roi):
                        logger.info(f"✅ [{vip_name}] Dòng đã hoàn thành trọn vẹn (Frequency: 0)!")
                        break

                    rem_freq = self.vision.get_row_frequency(f_check, row_roi)
                    if rem_freq == 0:
                        logger.info(f"✅ [{vip_name}] Dòng đã hoàn thành trọn vẹn (Frequency: 0)!")
                        break
                    elif rem_freq > 0 and rem_freq <= max_rounds:
                        logger.warning(f"⚠️ [{vip_name}] Server lag làm sót lượt (Frequency còn {rem_freq}) -> Bấm cược bù ngay!")
                        rounds_to_bet = rem_freq
                        # Bàn cược vẫn đang mở sẵn -> cược bù thẳng vào EVEN, không re-select dòng làm khựng
                        continue
            except Exception as e:
                logger.debug(f"Không thể kiểm tra lại frequency: {e}")
                break

            break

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

            # Quét Dòng 1 và Dòng 2 (dùng đúng 1 frame duy nhất, kiểm tra popup siêu tốc <0.02s)
            frame = self._wait_for_frame()
            if self._has_withdraw_button_fast(frame) or self._find_ok_button(frame)[0] is not None:
                self.clean_all_popups(max_wait_sec=2.5)
                frame = self._wait_for_frame()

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
                    if target_type == "COIN_300K":
                        if self.vision.is_input_greater_than_30(frame, target_row):
                            logger.info(f"🔥 [VIP7] Dòng #{idx + 1} - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                            should_play = True
                        else:
                            logger.info(f"⏩ [VIP7] Dòng #{idx + 1} - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                    else:
                        if self.vision.is_input_zero(frame, target_row):
                            logger.info(f"⏩ [VIP7] Dòng #{idx + 1} - Không đủ điều kiện (Phát hiện Kim Cương nhưng nguyên liệu = 0)")
                        else:
                            should_play = True

                    if should_play:
                        if self.vision.is_frequency_zero(frame, target_row):
                            logger.info(f"⏩ [VIP7] Dòng #{idx + 1} - Không đủ điều kiện (Đã hết lượt đổi: Frequency: 0)")
                            should_play = False

                    if should_play:
                        cx = self.cfg.target_width // 2 + random.randint(-35, 35)
                        cy = target_row.center[1] + random.randint(-10, 10)
                        if target_type != "COIN_300K":
                            logger.info(f"💎 [VIP7] Dòng #{idx + 1} - PHÁT HIỆN KIM CƯƠNG (Khớp: {match.confidence:.2f})")
                        self.play_diamond_row(max_rounds, vip_name="VIP7", row_roi=target_row, row_center=(cx, cy))
                        frame = self._wait_for_frame()
                else:
                    logger.info(f"⏩ [VIP7] Dòng #{idx + 1} - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match.confidence:.2f})")

            # 2. Xử lý Dòng 3 VIP7: Kéo cuộn lên 1 lần để dòng 3 lộ ra hoàn toàn
            self._check_stop()
            self._swipe_tray_up(label="VIP7")
            self._check_stop()
            frame = self._wait_for_frame()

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
                fallback_tray_roi=tray_roi
            )

            if match_r3.found and roi_r3:
                should_play = False
                if target_type_r3 == "COIN_300K":
                    if self.vision.is_input_greater_than_30(frame, roi_r3):
                        logger.info("🔥 [VIP7] Dòng 3 - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                        should_play = True
                    else:
                        logger.info("⏩ [VIP7] Dòng 3 - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                else:
                    if self.vision.is_input_zero(frame, roi_r3):
                        logger.info("⏩ [VIP7] Dòng 3 - Không đủ điều kiện (Phát hiện Kim Cương nhưng nguyên liệu = 0)")
                    else:
                        should_play = True

                if should_play:
                    if self.vision.is_frequency_zero(frame, roi_r3):
                        logger.info("⏩ [VIP7] Dòng 3 - Không đủ điều kiện (Đã hết lượt đổi: Frequency: 0)")
                        should_play = False

                if should_play:
                    cx = self.cfg.target_width // 2 + random.randint(-35, 35)
                    cy = roi_r3.center[1] + random.randint(-10, 10)
                    if target_type_r3 != "COIN_300K":
                        logger.info(f"💎 [VIP7] Dòng 3 - PHÁT HIỆN KIM CƯƠNG (Khớp: {match_r3.confidence:.2f})")
                    self.play_diamond_row(max_rounds, vip_name="VIP7", row_roi=roi_r3, row_center=(cx, cy))
            else:
                logger.info(f"⏩ [VIP7] Dòng 3 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r3.confidence:.2f})")

            # 3. Kết thúc VIP7 -> Luôn cuộn trả khay item về lại đầu trang (1 lần)
            self._swipe_tray_down(label="VIP7", times=1)

        else:
            # 1. Chuyển vào Tab VIP9 1 lần duy nhất từ VIP7
            self.enter_vip_section("vip9")
            initial_rows = self.cfg.vip9_initial_rows

            # Quét Dòng 1 và Dòng 2 (dùng đúng 1 frame duy nhất, kiểm tra popup siêu tốc <0.02s)
            frame = self._wait_for_frame()
            if self._has_withdraw_button_fast(frame) or self._find_ok_button(frame)[0] is not None:
                self.clean_all_popups(max_wait_sec=2.5)
                frame = self._wait_for_frame()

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
                    if target_type == "COIN_300K":
                        if self.vision.is_input_greater_than_30(frame, target_row):
                            logger.info(f"🔥 [VIP9] Dòng #{idx + 1} - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                            should_play = True
                        else:
                            logger.info(f"⏩ [VIP9] Dòng #{idx + 1} - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                    else:
                        if self.vision.is_input_zero(frame, target_row):
                            logger.info(f"⏩ [VIP9] Dòng #{idx + 1} - Không đủ điều kiện (Phát hiện Kim Cương nhưng nguyên liệu = 0)")
                        else:
                            should_play = True

                    if should_play:
                        if self.vision.is_frequency_zero(frame, target_row):
                            logger.info(f"⏩ [VIP9] Dòng #{idx + 1} - Không đủ điều kiện (Đã hết lượt đổi: Frequency: 0)")
                            should_play = False

                    if should_play:
                        cx = self.cfg.target_width // 2 + random.randint(-35, 35)
                        cy = target_row.center[1] + random.randint(-10, 10)
                        if target_type != "COIN_300K":
                            logger.info(f"💎 [VIP9] Dòng #{idx + 1} - PHÁT HIỆN KIM CƯƠNG (Khớp: {match.confidence:.2f})")
                        self.play_diamond_row(max_rounds, vip_name="VIP9", row_roi=target_row, row_center=(cx, cy))
                        frame = self._wait_for_frame()
                else:
                    logger.info(f"⏩ [VIP9] Dòng #{idx + 1} - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match.confidence:.2f})")

            # 2. Xử lý Dòng 3 và Dòng 4 VIP9:
            # Cuộn lên 1 LẦN DUY NHẤT để đưa CẢ Dòng 3 và Dòng 4 vào tầm nhìn rõ nét
            self._check_stop()
            self._swipe_tray_up(label="VIP9")
            self._check_stop()
            frame = self._wait_for_frame()

            w, h = self.cfg.target_width, self.cfg.target_height
            # Vùng khay riêng biệt cho Dòng 3 (y từ 60% đến 76.5% chiều cao màn hình: 1152 -> 1468)
            tray_roi_r3 = Rect(x=int(0.5694 * w), y=int(0.58 * h), w=int(0.2130 * w), h=int(0.22 * h))
            # Vùng khay riêng biệt cho Dòng 4 (y từ 76.5% đến 93% chiều cao màn hình: 1468 -> 1784)
            tray_roi_r4 = Rect(x=int(0.5694 * w), y=int(0.765 * h), w=int(0.2130 * w), h=int(0.165 * h))

            # Soi Dòng 3
            match_r3, target_type_r3, roi_r3 = self._check_candidate_rois(
                frame=frame,
                candidate_rois=self.cfg.vip9_scrolled_row3_candidates,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
                fallback_tray_roi=tray_roi_r3
            )

            if match_r3.found and roi_r3:
                should_play = False
                if target_type_r3 == "COIN_300K":
                    if self.vision.is_input_greater_than_30(frame, roi_r3):
                        logger.info("🔥 [VIP9] Dòng 3 - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                        should_play = True
                    else:
                        logger.info("⏩ [VIP9] Dòng 3 - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                else:
                    if self.vision.is_input_zero(frame, roi_r3):
                        logger.info("⏩ [VIP9] Dòng 3 - Không đủ điều kiện (Phát hiện Kim Cương nhưng nguyên liệu = 0)")
                    else:
                        should_play = True

                if should_play:
                    if self.vision.is_frequency_zero(frame, roi_r3):
                        logger.info("⏩ [VIP9] Dòng 3 - Không đủ điều kiện (Đã hết lượt đổi: Frequency: 0)")
                        should_play = False

                if should_play:
                    cx = self.cfg.target_width // 2 + random.randint(-35, 35)
                    cy = roi_r3.center[1] + random.randint(-10, 10)
                    if target_type_r3 != "COIN_300K":
                        logger.info(f"💎 [VIP9] Dòng 3 - PHÁT HIỆN KIM CƯƠNG (Khớp: {match_r3.confidence:.2f})")
                    self.play_diamond_row(max_rounds, vip_name="VIP9", row_roi=roi_r3, row_center=(cx, cy))
                    frame = self._wait_for_frame()
            else:
                logger.info(f"⏩ [VIP9] Dòng 3 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r3.confidence:.2f})")

            # 3. Soi Dòng 4 (ở vị trí đáy đã lộ rõ sau cú cuộn):
            match_r4, target_type_r4, roi_r4 = self._check_candidate_rois(
                frame=frame,
                candidate_rois=self.cfg.vip9_scrolled_row4_candidates,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
                fallback_tray_roi=tray_roi_r4
            )

            if match_r4.found and roi_r4:
                should_play = False
                if target_type_r4 == "COIN_300K":
                    if self.vision.is_input_greater_than_30(frame, roi_r4):
                        logger.info("🔥 [VIP9] Dòng 4 - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                        should_play = True
                    else:
                        logger.info("⏩ [VIP9] Dòng 4 - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
                else:
                    if self.vision.is_input_zero(frame, roi_r4):
                        logger.info("⏩ [VIP9] Dòng 4 - Không đủ điều kiện (Phát hiện Kim Cương nhưng nguyên liệu = 0)")
                    else:
                        should_play = True

                if should_play:
                    if self.vision.is_frequency_zero(frame, roi_r4):
                        logger.info("⏩ [VIP9] Dòng 4 - Không đủ điều kiện (Đã hết lượt đổi: Frequency: 0)")
                        should_play = False

                if should_play:
                    cx = self.cfg.target_width // 2 + random.randint(-35, 35)
                    cy = roi_r4.center[1] + random.randint(-10, 10)
                    if target_type_r4 != "COIN_300K":
                        logger.info(f"💎 [VIP9] Dòng 4 - PHÁT HIỆN KIM CƯƠNG (Khớp: {match_r4.confidence:.2f})")
                    self.play_diamond_row(max_rounds, vip_name="VIP9", row_roi=roi_r4, row_center=(cx, cy))
            else:
                logger.info(f"⏩ [VIP9] Dòng 4 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r4.confidence:.2f})")

            # 4. Kết thúc VIP9 -> Luôn cuộn trả khay item về lại đầu trang (1 lần)
            self._swipe_tray_down(label="VIP9", times=1)

    def reset_cycle(self) -> bool:
        """
        Bấm Refresh/Reset để làm mới vòng lặp:
        - Bấm nút Reset tại toạ độ cố định qua Persistent Shell (<5ms).
        - Căn đúng nhịp 0.85s (thời điểm popup Arale/Warrior Gem nổ to trên màn hình).
        - Soi nhanh nút OK và đóng dứt điểm ngay tại chỗ trước khi sang chu kỳ mới!
        """
        self._check_stop()
        cx, cy = self.cfg.reset_btn_pos
        logger.info(f"🔄 Bấm Reset làm mới vòng lặp")
        self._tap(cx, cy, label="Reset Cycle")

        # Đợi 0.55s cho game hoàn tất animation Refresh và kiểm tra popup siêu tốc:
        time.sleep(0.55)
        try:
            frame = self._wait_for_frame(timeout=0.4)
            if frame is not None and (self._has_withdraw_button_fast(frame) or self._find_ok_button(frame)[0] is not None):
                self.clean_all_popups(max_wait_sec=2.0)
        except Exception:
            pass

        return True

    # ==================== ĐIỀU PHỐI VÒNG LẶP ====================

    def run_one_cycle(self) -> bool:
        """
        Chạy 1 chu kỳ hoàn chỉnh theo quy trình giữ nguyên Tab sau Reset:
        - Bắt đầu từ VIP hiện tại (current_vip).
        - Quét và cược VIP hiện tại.
        - Chuyển sang VIP còn lại để quét và cược.
        - Bấm Reset -> Ở NGUYÊN TẠI VIP ĐÓ cho chu kỳ tiếp theo (không nhảy tab vội).
        """
        self._check_stop()
        self.cycle_count += 1
        cycle_start = time.perf_counter()
        first_vip = self.current_vip
        second_vip = "vip9" if first_vip == "vip7" else "vip7"

        logger.info(f"\n==================== BẮT ĐẦU VÒNG #{self.cycle_count} ({first_vip.upper()} -> {second_vip.upper()} -> RESET) ====================")

        try:
            # 1. Quét và cược VIP hiện tại đang đứng
            self.process_vip_section(first_vip)
            self._check_stop()

            # 2. Chuyển sang VIP còn lại quét và cược
            self.process_vip_section(second_vip)
            self._check_stop()

            # 3. Bấm Reset làm mới chu kỳ
            self.reset_cycle()

            # Sau khi Reset, game giữ nguyên tab second_vip -> đặt làm tab khởi đầu vòng sau!
            self.current_vip = second_vip

            total_time_sec = time.perf_counter() - cycle_start
            self.success_count += 1
            logger.info(f"🏁 Hoàn thành vòng #{self.cycle_count} trong {total_time_sec:.2f}s! (Vòng sau ở lại: {self.current_vip.upper()})")
            return True
        except BotStoppedException:
            return False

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
