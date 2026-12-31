"""
Module PopupHandlerMixin: Xử lý nhận diện và dọn sạch các loại popup/modal
(Withdraw / Rút lui, Modal OK, Arale Warrior Gem Exchange, Loading...).
"""
import logging
import time
from typing import Optional, Tuple

import cv2
import numpy as np

try:
    from src.core.config import Rect
    from src.core.vision import MatchResult
except ImportError:
    from .config import Rect
    from .vision import MatchResult

logger = logging.getLogger("GameBot.Core")


class PopupHandlerMixin:
    """Mixin cung cấp toàn bộ logic phát hiện và đóng popup/loading trên màn hình."""

    def classify_ok_popup(self, frame: np.ndarray) -> str:
        """
        Phân biệt nhanh nội dung trong popup có nút OK:
        - 'WARRIOR_GEM': Quay trúng Warrior Gem (có mũ Arale hoặc chữ Warrior Gem) -> Bấm OK và tiếp tục chơi.
        - 'EXHAUSTED': Thông báo hết lượt / hết vật phẩm / không thể đổi -> Bấm OK và chuyển dòng khác.
        """
        w, h = frame.shape[1], frame.shape[0]
        popup_header_roi = Rect(int(0.10 * w), int(0.28 * h), int(0.80 * w), int(0.55 * h))

        match_arale = self.vision.find_template(frame, "arale_header", threshold=0.75, roi=popup_header_roi)
        if match_arale.found:
            logger.info("✨ [Popup] Nhận diện popup Warrior Gem qua mũ Arale!")
            return "WARRIOR_GEM"

        for wg_key in ["warrior_gem_en", "warrior_gem_full_en", "warrior_gem_text"]:
            if wg_key in self.cfg.templates:
                match_wg = self.vision.find_template(frame, wg_key, threshold=0.70, roi=popup_header_roi)
                if match_wg.found:
                    logger.info(f"✨ [Popup] Nhận diện popup: Warrior Gem ('{wg_key}')")
                    return "WARRIOR_GEM"

        logger.info("ℹ️ [Popup] Nhận diện thông báo: Hết lượt đổi / Thiếu vật phẩm (EXHAUSTED)")
        return "EXHAUSTED"

    def _confirm_button_closed(
        self, template_key: str, threshold: float, roi: Rect, tap_pos: Tuple[int, int], max_wait: float = 3.0
    ) -> bool:
        """Theo dõi màn hình liên tục cho tới khi nút/popup biến mất hoàn toàn."""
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

                if time.perf_counter() - last_retry > 0.35:
                    self._tap(tap_pos[0], tap_pos[1], label=f"Retry Click {template_key}")
                    last_retry = time.perf_counter()
            except Exception:
                pass
            time.sleep(0.04)

        return True

    def _confirm_ok_closed(self, max_wait: float = 0.2) -> bool:
        """Nghỉ ngắn 0.12s để game hoàn tất animation đóng popup OK."""
        time.sleep(0.12)
        return True

    def _check_and_dismiss_ok_immediate(self, max_wait_sec: float = 0.5) -> bool:
        """Kiểm tra và bấm nút OK tức thì nếu xuất hiện trên màn hình."""
        t_start = time.perf_counter()
        dismissed = False
        while time.perf_counter() - t_start < max_wait_sec:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=0.2)
                if frame is not None:
                    match_ok, _ = self._find_ok_button(frame, fast=True)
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

    def _find_reward_button(self, frame: np.ndarray, threshold: Optional[float] = None) -> Tuple[Optional[MatchResult], str]:
        """Tìm nút nhận thưởng: ưu tiên đúng ngôn ngữ và 1 scale chuẩn để đạt tốc độ cao."""
        thresh = threshold or self.cfg.rut_lui_threshold
        match_en = self.vision.find_template(
            frame, "withdraw_btn", threshold=thresh, roi=self.cfg.rut_lui_roi, multi_scale=False
        )
        if match_en.found:
            return match_en, "withdraw_btn"

        if self.cfg.game_language != "en":
            match_vi = self.vision.find_template(
                frame, "rut_lui_btn", threshold=thresh, roi=self.cfg.rut_lui_roi, multi_scale=False
            )
            if match_vi.found:
                return match_vi, "rut_lui_btn"

        return None, ""

    def _check_withdraw_present(self, frame: np.ndarray) -> Tuple[bool, Tuple[int, int], str]:
        """Kiểm tra nút Withdraw / Rút lui bằng hình học màu cam (~10ms) kèm fallback template."""
        if frame is None:
            return False, (0, 0), ""

        try:
            h, w = frame.shape[:2]
            roi_y1, roi_y2 = int(0.585 * h), int(0.66 * h)
            roi_x1, roi_x2 = int(0.35 * w), int(0.65 * w)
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
                    return True, (roi_x1 + bx + bw // 2, roi_y1 + by + bh // 2), "color_withdraw_btn"
        except Exception:
            pass

        m, k = self._find_reward_button(frame, threshold=0.60)
        if m and m.found:
            return True, m.center, k

        return False, (0, 0), ""

    def _has_withdraw_button_fast(self, frame: np.ndarray) -> bool:
        return self._check_withdraw_present(frame)[0]

    def _find_ok_button(self, frame: np.ndarray, check_wd: bool = True, fast: bool = False) -> Tuple[Optional[MatchResult], str]:
        """
        Tìm nút OK trên mọi popup (Exchange not available, Choose a reward, Arale):
        1. Quét hình học màu cam ở trục giữa (X: 37%..63%, Y: 60%..92%).
        2. Fallback template ok_btn / ok_btn_vi (threshold 0.68 + xác thực màu cam).
        3. Fallback tiêu đề popup (chỉ chạy khi fast=False).
        """
        if frame is None:
            return None, ""

        if check_wd:
            has_wd, _, _ = self._check_withdraw_present(frame)
            if has_wd:
                return None, ""

        h, w = frame.shape[:2]

        try:
            roi_y1, roi_y2 = int(0.60 * h), int(0.92 * h)
            roi_x1, roi_x2 = int(0.37 * w), int(0.63 * w)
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
                is_centered = abs(btn_cx - (w // 2)) <= int(55 * scale)
                is_btn_size = (105 * scale) <= cw <= (340 * scale) and (35 * scale) <= ch <= (140 * scale)
                is_valid_ar = 1.3 <= ar <= 3.5

                if is_centered and is_btn_size and is_valid_ar:
                    bx1, by1 = roi_x1 + cx_b, roi_y1 + cy_b
                    bx2, by2 = min(w, bx1 + cw), min(h, by1 + ch)
                    btn_patch = frame[by1:by2, bx1:bx2]
                    if btn_patch.size == 0:
                        continue
                    hsv_btn = cv2.cvtColor(btn_patch, cv2.COLOR_BGR2HSV)
                    orange_fill = float(
                        np.mean((hsv_btn[:, :, 0] >= 8) & (hsv_btn[:, :, 0] <= 24) & (hsv_btn[:, :, 1] >= 110) & (hsv_btn[:, :, 2] >= 110))
                    )
                    c_hsv = hsv_btn[int(0.2 * ch):int(0.8 * ch), int(0.3 * cw):int(0.7 * cw)]
                    white_ratio = float(np.mean((c_hsv[:, :, 1] <= 65) & (c_hsv[:, :, 2] >= 195))) if c_hsv.size > 0 else 0.0
                    if orange_fill < 0.55 or white_ratio < 0.06:
                        continue

                    # Xác nhận thêm bằng template ok_btn / ok_btn_vi trên vùng nút vừa tìm được để tránh bấm nhầm item/nền vàng cam
                    pad = int(28 * scale)
                    check_roi = Rect(max(0, bx1 - pad), max(0, by1 - pad), min(w, bx2 + pad) - max(0, bx1 - pad), min(h, by2 + pad) - max(0, by1 - pad))
                    ok_tpl_keys = ["ok_btn", "ok_btn_vi"]
                    if any(self.vision.find_template(frame, k, threshold=0.52, roi=check_roi).found for k in ok_tpl_keys):
                        res = MatchResult(found=True, confidence=0.96, x=bx1, y=by1, w=cw, h=ch)
                        return res, "color_ok_btn"
        except Exception as e:
            logger.debug(f"Color OK detection error: {e}")

        if fast:
            return None, ""

        for key in ["ok_btn", "ok_btn_vi"]:
            match = self.vision.find_template(frame, key, threshold=0.68, roi=self.cfg.ok_roi)
            if match.found and abs(match.center[0] - (w // 2)) <= int(55 * (w / 1080.0)):
                patch = frame[max(0, match.y):min(h, match.y + match.h), max(0, match.x):min(w, match.x + match.w)]
                if patch.size > 0:
                    hsv_p = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
                    orange_ratio = float(
                        np.mean((hsv_p[:, :, 0] >= 10) & (hsv_p[:, :, 0] <= 26) & (hsv_p[:, :, 1] >= 100) & (hsv_p[:, :, 2] >= 100))
                    )
                    if orange_ratio >= 0.25:
                        return match, key

        if not fast:
            header_roi = Rect(int(0.10 * w), int(0.18 * h), int(0.80 * w), int(0.65 * h))
            for wg_key in ["exchange_not_available_en", "arale_header", "warrior_gem_en", "warrior_gem_full_en", "warrior_gem_text"]:
                if wg_key in self.cfg.templates:
                    match_hdr = self.vision.find_template(frame, wg_key, threshold=0.55, roi=header_roi)
                    if match_hdr.found:
                        if wg_key == "exchange_not_available_en":
                            btn_x, btn_y = int(0.500 * w), int(0.720 * h)
                        else:
                            btn_x, btn_y = int(0.468 * w), int(0.898 * h)
                        res = MatchResult(found=True, confidence=match_hdr.confidence, x=btn_x - 50, y=btn_y - 25, w=100, h=50)
                        return res, wg_key

        return None, ""

    def clean_all_popups(self, max_wait_sec: float = 2.0, min_wait_sec: float = 0.0) -> bool:
        """
        Dọn sạch triệt để popup theo thứ tự (Withdraw đè trên Modal OK):
        1. Bấm đóng dứt điểm Withdraw trước.
        2. Đóng tiếp Modal OK bên dưới.
        3. Xác nhận trên frame tươi màn hình sạch hoàn toàn mới thoát.
        """
        t_start = time.perf_counter()
        last_dismiss_time = 0.0
        dismissed_any = False
        ok_taps = 0
        max_ok_taps = 3

        while time.perf_counter() - t_start < max_wait_sec:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=1.0, fresh=(dismissed_any or min_wait_sec > 0))
            except Exception:
                time.sleep(0.01)
                continue

            if frame is None:
                continue

            has_wd, wd_center, wd_key = self._check_withdraw_present(frame)
            if has_wd:
                cx, cy = wd_center if wd_center != (0, 0) else self.cfg.rut_lui_btn_pos
                btn_name = "Rút lui" if "rut_lui" in wd_key else "Withdraw"
                logger.info(f"🎉 [Dọn Popup] Bấm nhận quà ({btn_name}) tại ({cx}, {cy})")
                self._tap(cx, cy, label=f"Dismiss {btn_name}", duration_ms=25, quiet=True)
                dismissed_any = True
                last_dismiss_time = time.perf_counter()
                t_start = last_dismiss_time
                time.sleep(0.20)
                continue

            if ok_taps < max_ok_taps:
                match_ok, ok_key = self._find_ok_button(frame, check_wd=False, fast=True)
                if match_ok and match_ok.found:
                    ok_cx, ok_cy = match_ok.center
                    logger.info(f"✨ [Dọn Popup] Phát hiện Modal OK ({ok_key}) tại ({ok_cx}, {ok_cy}) -> Bấm OK giải phóng!")
                    self._tap(ok_cx, ok_cy, label="Dismiss Modal OK", quiet=True)
                    ok_taps += 1
                    dismissed_any = True
                    last_dismiss_time = time.perf_counter()
                    t_start = last_dismiss_time
                    time.sleep(0.22)
                    continue

            if time.perf_counter() - t_start < min_wait_sec:
                time.sleep(0.06)
                continue

            # Sau khi vừa đóng 1 Withdraw/OK, đợi tối đa 0.45s xem có Withdraw kế tiếp bật lên trễ không
            if dismissed_any and (time.perf_counter() - last_dismiss_time) < 0.45:
                time.sleep(0.05)
                continue

            break

        return dismissed_any

    def wait_and_dismiss_all_popups(self, max_wait_sec: float = 3.5) -> bool:
        """Theo dõi màn hình và bấm đóng tất cả popup (OK / Rút lui / Withdraw) tới khi sạch."""
        t_start = time.perf_counter()
        dismissed_any = False

        while time.perf_counter() - t_start < max_wait_sec:
            try:
                frame = self._wait_for_frame()
            except Exception:
                time.sleep(0.005)
                continue

            match_ok, _ = self._find_ok_button(frame, fast=True)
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

            break

        return dismissed_any

    def dismiss_popup_if_present(self, frame: Optional[np.ndarray] = None, max_attempts: int = 1) -> bool:
        """Kiểm tra nhanh xem có popup nào đang kẹt không và bấm đóng ngay."""
        if frame is not None:
            match_ok, _ = self._find_ok_button(frame, fast=True)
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

    def wait_and_handle_reward_popup(self, max_wait_sec: Optional[float] = None) -> str:
        """Theo dõi và giải quyết popup (OK / Rút lui / Withdraw) sau khi cược."""
        wait_limit = max_wait_sec or self.cfg.api_loading_timeout
        t_start = time.perf_counter()
        logger.info("⏳ Đang theo dõi và xử lý popup (OK / Rút lui / Withdraw)...")

        while time.perf_counter() - t_start < wait_limit:
            self._check_stop()
            try:
                frame = self._wait_for_frame(timeout=1.0)
            except Exception:
                continue

            elapsed = time.perf_counter() - t_start

            match_ok, _ = self._find_ok_button(frame, fast=True)
            if match_ok and match_ok.found:
                cx, cy = match_ok.center
                logger.info(f"⚠️ [Popup OK] Xuất hiện sau {elapsed:.2f}s tại ({cx}, {cy}) -> Bấm OK và chuyển dòng khác!")
                self._tap(cx, cy, label="Click OK")
                time.sleep(0.18)
                return "OUT_OF_ITEMS"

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

    def _wait_loading_gone(self, appear_wait: float = 0.30, max_wait: float = 2.5) -> bool:
        """Theo dõi hộp thoại 'Loading...' (Goku trên cân đẩu vân) tới khi tắt hẳn."""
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
