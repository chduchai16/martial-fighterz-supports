"""
Module ChanLeRunnerMixin: Toàn bộ luồng chơi tự động mini-game Chẵn Lẻ (Odd / Even)
gồm quét VIP7 / VIP9, cuộn khay, đánh theo nhịp video và làm mới vòng (Reset).
"""
import logging
import random
import time
from typing import List, Optional, Tuple

import numpy as np

try:
    from src.core.config import Rect
    from src.core.vision import MatchResult
except ImportError:
    from .config import Rect
    from .vision import MatchResult

logger = logging.getLogger("GameBot.Core")


class ChanLeRunnerMixin:
    """Mixin điều khiển toàn bộ chu trình chơi Chẵn Lẻ (VIP7 <-> VIP9 -> Reset)."""

    def _swipe_tray_up(self, label: str = "VIP"):
        """Vuốt cuộn khay item lên nhanh và hơi chéo tự nhiên như thao tác tay thật."""
        self._check_stop()
        w, h = self.cfg.target_width, self.cfg.target_height
        scale = w / 1080.0
        x1 = int(self.cfg.swipe_vip9_start_ratio[0] * w) + random.randint(int(-25 * scale), int(25 * scale))
        y1 = int(self.cfg.swipe_vip9_start_ratio[1] * h) + random.randint(int(-15 * scale), int(15 * scale))
        skew_x = random.choice([-1, 1]) * random.randint(int(25 * scale), int(55 * scale))
        x2 = max(int(0.35 * w), min(int(0.65 * w), x1 + skew_x))
        y2 = int(self.cfg.swipe_vip9_end_ratio[1] * h) + random.randint(int(-15 * scale), int(15 * scale))
        dur = random.uniform(0.15, 0.19)
        self.capture.swipe(x1, y1, x2, y2, duration=dur)
        time.sleep(dur + 0.15)  # Chờ hết quán tính trượt của khay để toạ độ dòng đứng yên hoàn toàn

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
            dur = random.uniform(0.14, 0.18)
            self.capture.swipe(x1, y1, x2, y2, duration=dur)
            time.sleep(dur + 0.05)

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
        min_cy: Optional[int] = None,
    ) -> Tuple[MatchResult, str, Optional[Rect]]:
        """Kiểm tra các ROI ứng viên của dòng sau khi cuộn và căn chuẩn lại tâm dòng."""
        best_match = MatchResult(found=False, confidence=0.0)
        best_type = "NONE"
        best_roi: Optional[Rect] = None

        for roi in candidate_rois:
            match, target_type = self.vision.check_row_for_targets(
                frame=frame,
                row_roi=roi,
                min_threshold=min_threshold,
                enable_coin_300k=enable_coin_300k,
                coin_threshold=coin_threshold,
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
                accurate_roi = Rect(x=best_roi.x, y=max(0, actual_cy - 125), w=best_roi.w, h=250)
                return best_match, best_type, accurate_roi

        if fallback_tray_roi is not None:
            match_fb, target_type_fb = self.vision.check_row_for_targets(
                frame=frame,
                row_roi=fallback_tray_roi,
                min_threshold=min_threshold,
                enable_coin_300k=enable_coin_300k,
                coin_threshold=coin_threshold,
            )
            if match_fb.found:
                cy = match_fb.y + match_fb.h // 2
                if min_cy is None or cy >= min_cy:
                    dyn_roi = Rect(x=fallback_tray_roi.x, y=max(0, cy - 125), w=fallback_tray_roi.w, h=250)
                    return match_fb, target_type_fb, dyn_roi

        return best_match, "NONE", best_roi

    def enter_vip_section(self, vip_type: str = "vip7") -> bool:
        """Chuyển vào Tab VIP7 hoặc Tab VIP9. Dọn sạch popup trước khi bấm tab để không bị Withdraw chặn mất lệnh chuyển tab."""
        self._check_stop()
        if self.active_tab == vip_type:
            return False

        # Dọn sạch Withdraw/OK trước khi bấm chuyển tab (tránh Withdraw từ dòng cuối tab cũ chặn cú bấm tab mới)
        self._ensure_screen_clean(self._wait_for_frame(fresh=True), vip_type.upper())

        pos = self.cfg.vip7_tab_pos if vip_type == "vip7" else self.cfg.vip9_tab_pos
        logger.info(f"Vào {vip_type.upper()}")
        self._tap(pos[0], pos[1], label=f"Click Tab {vip_type.upper()}", quiet=True)
        time.sleep(self.cfg.wait_after_vip_open)

        # Nếu trong lúc bấm chuyển tab lại có Withdraw/OK nảy ra đè lên -> dọn sạch rồi bấm lại tab lần nữa
        f_chk = self._wait_for_frame(fresh=True)
        if self._check_withdraw_present(f_chk)[0] or self._find_ok_button(f_chk, fast=True)[0] is not None:
            logger.info(f"[{vip_type.upper()}] Popup nảy ra đúng lúc chuyển tab -> Dọn sạch và bấm lại tab!")
            self.clean_all_popups(max_wait_sec=1.5)
            self._tap(pos[0], pos[1], label=f"Retry Click Tab {vip_type.upper()}", quiet=True)
            time.sleep(self.cfg.wait_after_vip_open)

        self.active_tab = vip_type
        return True

    def choose_even_odd(self, timeout: float = 0.0) -> bool:
        """Bấm nút CHẴN (EVEN) hoặc LẺ (ODD) theo cấu hình."""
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
            logger.info(f"[Cược ODD] Bấm nút LẺ (ODD) tại ({cx}, {cy})")
            self._tap(cx, cy, label="Select ODD")
        else:
            cx, cy = self.cfg.even_btn_pos
            cx += random.randint(-20, 20)
            cy += random.randint(-12, 12)
            logger.info(f"[Cược EVEN] Bấm nút CHẴN (EVEN) tại ({cx}, {cy})")
            self._tap(cx, cy, label="Select EVEN")
        return True

    def _handle_withdraw_in_row(self, frame: np.ndarray, vip_name: str) -> int:
        """Thu hoạch nút Withdraw / Rút lui đang hiện (bấm 1 lần, kiểm tra lại nếu còn)."""
        has_wd, wd_center, wd_key = self._check_withdraw_present(frame)
        if not has_wd:
            return 0

        cx_wd, cy_wd = wd_center if wd_center != (0, 0) else self.cfg.rut_lui_btn_pos
        btn_name = "Rút lui" if "rut_lui" in wd_key else "Withdraw"
        logger.info(f"[{vip_name}] Phát hiện quà '{btn_name}' tại ({cx_wd}, {cy_wd}) -> Bấm thu hoạch!")

        self._tap(cx_wd, cy_wd, label=f"Claim {btn_name}", duration_ms=25, quiet=True)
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

    def _wait_single_bet_result(self, vip_name: str, row_roi: Optional[Rect] = None, max_wait: float = 0.25) -> str:
        """Theo dõi nhanh popup trong max_wait sau khi bấm EVEN."""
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

            if self._handle_withdraw_in_row(frame, vip_name) > 0:
                return "WON"

            match_ok, ok_key = self._find_ok_button(frame, check_wd=False, fast=True)
            if match_ok and match_ok.found:
                cx_ok, cy_ok = match_ok.center
                logger.info(f"[{vip_name}] Xuất hiện Modal OK ({ok_key}) tại ({cx_ok}, {cy_ok}) -> Hết lượt đổi!")
                self._tap(cx_ok, cy_ok, label="Dismiss Modal OK (Hết lượt)", quiet=True)
                time.sleep(0.12)
                return "EXHAUSTED"

            time.sleep(0.03)

        return "CONTINUE"

    def play_diamond_row(
        self,
        max_rounds: int,
        vip_name: str = "VIP",
        row_roi: Optional[Rect] = None,
        row_center: Optional[Tuple[int, int]] = None,
        initial_freq: int = -1,
    ) -> bool:
        """
        Đánh chuẩn theo Frequency thực tế của dòng:
        - Chọn dòng 1 lần duy nhất ở lượt đầu (`bet_count == 1`).
        - Đọc Frequency (1, 2, 3) để bấm EVEN đúng số lượt đó (không spam mù vượt số lượng!).
        - Sau khi bấm đủ lượt dự kiến, chờ dọn sạch Withdraw / Modal OK và kiểm tra lại Frequency:
          + Nếu Frequency == 0 hoặc gặp Modal OK -> thoát dòng ngay.
          + Nếu vẫn còn Frequency > 0 (do lệnh trước bị Loading nuốt) -> bấm nốt số lượt còn lại.
        """
        self._check_stop()

        if row_center:
            row_cx, row_cy = row_center
        elif row_roi:
            row_cx, row_cy = self.cfg.target_width // 2, row_roi.center[1]
        else:
            row_cx, row_cy = self.cfg.target_width // 2, int(0.65 * self.cfg.target_height)

        even_x, even_y = self.cfg.even_btn_pos
        t_start = time.perf_counter()
        max_time_per_row = 25.0
        rounds_won = 0
        wait_r2b = getattr(self.cfg, "wait_row_to_bet", 0.06)

        target_bets = initial_freq if initial_freq in (1, 2, 3) else max_rounds

        selected = False
        already_cleaned = False
        retry_round = 0
        while time.perf_counter() - t_start < max_time_per_row and target_bets > 0:
            self._check_stop()
            exhausted = False
            already_cleaned = False

            for step in range(target_bets):
                self._check_stop()
                if (time.perf_counter() - t_start) >= max_time_per_row:
                    break

                # Kiểm tra nhanh popup trên frame tươi trước khi bấm phát kế tiếp (hoặc khi đánh bù lượt sót)
                try:
                    pre_frame = self._wait_for_frame(timeout=0.6, fresh=(step > 0 or retry_round > 0))
                    if pre_frame is not None:
                        if self._handle_withdraw_in_row(pre_frame, vip_name) > 0:
                            rounds_won += 1
                            if rounds_won >= max_rounds:
                                exhausted = True
                                break
                        match_ok, ok_key = self._find_ok_button(pre_frame, check_wd=False, fast=True)
                        if match_ok and match_ok.found:
                            cx_ok, cy_ok = match_ok.center
                            logger.info(f"[{vip_name}] Xuất hiện Modal OK ({ok_key}) tại ({cx_ok}, {cy_ok}) -> Hết lượt!")
                            self._tap(cx_ok, cy_ok, label="Dismiss Modal OK (Hết lượt)", quiet=True)
                            time.sleep(0.12)
                            exhausted = True
                            break
                except Exception:
                    pass

                if not selected:
                    self._tap(row_cx, row_cy, label=f"Select Row ({vip_name})", duration_ms=45, quiet=True)
                    time.sleep(0.12 if retry_round > 0 else wait_r2b)
                    selected = True

                even_tap_x = even_x + random.randint(-4, 4)
                even_tap_y = even_y + random.randint(-4, 4)
                self._tap(even_tap_x, even_tap_y, label=f"Bet EVEN #{step + 1}/{target_bets} ({vip_name})", duration_ms=45, quiet=True)

                status = self._wait_single_bet_result(vip_name=vip_name, row_roi=row_roi, max_wait=0.55)
                if status == "WON":
                    rounds_won += 1
                    if rounds_won >= max_rounds:
                        logger.info(f"[{vip_name}] Đã thu hoạch đủ số lượt ({rounds_won}/{max_rounds} lần)!")
                        exhausted = True
                        break
                    time.sleep(0.06)
                elif status == "EXHAUSTED":
                    exhausted = True
                    break

            if exhausted:
                break

            # Đã bấm đủ `target_bets` lượt -> chờ Loading (nếu có) tắt rồi dọn sạch Withdraw/OK
            self._wait_loading_gone(appear_wait=0.25, max_wait=1.4)
            time.sleep(0.15)
            dismissed_popup = self.clean_all_popups(max_wait_sec=1.5, min_wait_sec=0.35)
            already_cleaned = True

            if row_roi is None:
                break

            # Kiểm tra lại nguyên liệu & Frequency trên frame sạch xem còn đánh được nữa không
            try:
                f_after = self._ensure_screen_clean(self._wait_for_frame(timeout=0.5, fresh=True), vip_name)
                if self.vision.is_input_zero(f_after, row_roi):
                    logger.info(f"[{vip_name}] Nguyên liệu đã hết (= 0) -> Chuyển dòng ngay!")
                    break
                rem_freq = self.vision.get_row_frequency(f_after, row_roi)
                if rem_freq == -1:
                    # Nếu chưa đọc được Frequency (có thể Withdraw/hiệu ứng vừa che chữ) -> chờ 0.30s dọn sạch rồi đọc lại 1 lần nữa
                    time.sleep(0.30)
                    f_after = self._ensure_screen_clean(self._wait_for_frame(timeout=0.5, fresh=True), vip_name)
                    if self.vision.is_input_zero(f_after, row_roi):
                        logger.info(f"[{vip_name}] Nguyên liệu đã hết (= 0) -> Chuyển dòng ngay!")
                        break
                    rem_freq = self.vision.get_row_frequency(f_after, row_roi)

                if rem_freq == 0 or (rem_freq == -1 and dismissed_popup):
                    logger.info(f"[{vip_name}] Đã hết lượt (Frequency={rem_freq}) -> Chuyển dòng!")
                    break
                elif rem_freq in (1, 2, 3) and retry_round < 2:
                    retry_round += 1
                    logger.info(f"[{vip_name}] Vẫn còn nguyên liệu & Frequency={rem_freq} -> Đánh tiếp {rem_freq} lượt...")
                    target_bets = rem_freq
                    selected = False
                    already_cleaned = False
                else:
                    break
            except Exception:
                break

        if not already_cleaned:
            logger.info(f"[{vip_name}] Dọn sạch dứt điểm mọi popup (OK / Withdraw) trước khi sang dòng tiếp theo...")
            self.clean_all_popups(max_wait_sec=1.0)
        return True

    def _evaluate_and_play_row(
        self, frame: np.ndarray, vip_label: str, row_label: str, row_roi: Rect, match: MatchResult, target_type: str, max_rounds: int
    ) -> Tuple[np.ndarray, bool]:
        """Kiểm tra điều kiện nguyên liệu/Frequency của 1 dòng và đánh nếu đạt."""
        if not match.found:
            logger.info(f"[{vip_label}] {row_label} - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match.confidence:.2f})")
            return frame, False

        should_play = False
        if self.vision.is_input_zero(frame, row_roi):
            logger.info(f"[{vip_label}] {row_label} - Không đủ điều kiện (Phát hiện {target_type} nhưng nguyên liệu = 0)")
        elif target_type == "COIN_300K":
            if self.vision.is_input_greater_than_30(frame, row_roi):
                logger.info(f"[{vip_label}] {row_label} - PHÁT HIỆN COIN 300K (Nguyên liệu > 30 -> Xả kho)")
                should_play = True
            else:
                logger.info(f"[{vip_label}] {row_label} - Không đủ điều kiện (Phát hiện Coin 300K nhưng nguyên liệu <= 30)")
        else:
            should_play = True

        freq = self.vision.get_row_frequency(frame, row_roi) if should_play else -1
        if should_play and freq == 0:
            logger.info(f"[{vip_label}] {row_label} - Không đủ điều kiện (Đã hết lượt: Frequency = 0)")
            should_play = False

        if not should_play:
            return frame, False

        cx = self.cfg.target_width // 2 + random.randint(-15, 15)
        cy = row_roi.center[1] + random.randint(-8, 8)
        if target_type != "COIN_300K":
            logger.info(f"[{vip_label}] {row_label} - PHÁT HIỆN KIM CƯƠNG (Khớp: {match.confidence:.2f}, Frequency: {freq})")
        self.play_diamond_row(max_rounds, vip_name=vip_label, row_roi=row_roi, row_center=(cx, cy), initial_freq=freq)
        return frame, True

    def _ensure_screen_clean(self, frame: Optional[np.ndarray], label: str = "VIP") -> np.ndarray:
        """Kiểm tra nhanh trước mỗi thao tác: nếu có Loading, Withdraw hoặc Modal OK đè lên thì chờ/dọn sạch rồi lấy frame mới."""
        self._check_stop()
        if frame is None:
            frame = self._wait_for_frame(fresh=True)
        if "loading_text" in self.cfg.templates:
            w, h = self.cfg.target_width, self.cfg.target_height
            l_roi = Rect(int(0.25 * w), int(0.35 * h), int(0.50 * w), int(0.25 * h))
            if self.vision.find_template(frame, "loading_text", threshold=0.68, roi=l_roi).found:
                self._wait_loading_gone(appear_wait=0.0, max_wait=2.5)
                frame = self._wait_for_frame(fresh=True)
        if self._check_withdraw_present(frame)[0] or self._find_ok_button(frame, fast=True)[0] is not None:
            logger.info(f"[{label}] Phát hiện Withdraw/Popup che màn hình -> Dọn sạch trước khi tiếp tục!")
            self.clean_all_popups(max_wait_sec=2.0)
            frame = self._wait_for_frame(fresh=True)
        return frame

    def _ensure_clean_and_scrolled(self, vip_label: str) -> np.ndarray:
        """
        Dọn sạch popup, vuốt cuộn khay lên, và xác minh chắc chắn khay đã cuộn thật
        (không bị Withdraw/OK nổi lên đúng lúc vuốt làm kẹt khay). Thử lại tối đa 3 lần.
        """
        w, h = self.cfg.target_width, self.cfg.target_height
        y1, y2 = int(0.60 * h), int(0.86 * h)
        x1, x2 = int(0.15 * w), int(0.85 * w)

        frame = self._ensure_screen_clean(self._wait_for_frame(fresh=True), vip_label)
        for attempt in range(3):
            self._check_stop()
            before_crop = frame[y1:y2, x1:x2]
            self._swipe_tray_up(label=vip_label)
            self._check_stop()
            frame = self._wait_for_frame(fresh=True)

            has_popup = self._find_ok_button(frame, fast=True)[0] is not None or self._check_withdraw_present(frame)[0]
            after_crop = frame[y1:y2, x1:x2]
            tray_diff = float(np.mean(np.abs(after_crop.astype(np.int16) - before_crop.astype(np.int16)))) if before_crop.size > 0 else 99.0

            if has_popup or tray_diff < 5.0:
                if attempt < 2:
                    logger.info(
                        f"[{vip_label}] Khay chưa cuộn được (popup={has_popup}, diff={tray_diff:.1f}) -> Dọn sạch rồi cuộn lại!"
                    )
                    self.clean_all_popups(max_wait_sec=1.5, min_wait_sec=0.35)
                    frame = self._wait_for_frame(fresh=True)
                    continue
            break

        return self._ensure_screen_clean(frame, vip_label)

    def _ensure_clean_and_scrolled_down(self, vip_label: str):
        """Dọn sạch popup, vuốt trả khay về đầu trang và xác minh khay thực sự đã cuộn xuống."""
        w, h = self.cfg.target_width, self.cfg.target_height
        y1, y2 = int(0.60 * h), int(0.86 * h)
        x1, x2 = int(0.15 * w), int(0.85 * w)

        frame = self._ensure_screen_clean(self._wait_for_frame(fresh=True), vip_label)
        for attempt in range(3):
            self._check_stop()
            before_crop = frame[y1:y2, x1:x2]
            self._swipe_tray_down(label=vip_label, times=1)
            self._check_stop()
            frame = self._wait_for_frame(fresh=True)

            has_popup = self._find_ok_button(frame, fast=True)[0] is not None or self._check_withdraw_present(frame)[0]
            after_crop = frame[y1:y2, x1:x2]
            tray_diff = float(np.mean(np.abs(after_crop.astype(np.int16) - before_crop.astype(np.int16)))) if before_crop.size > 0 else 99.0

            if has_popup or tray_diff < 5.0:
                if attempt < 2:
                    logger.info(
                        f"[{vip_label}] Khay chưa trả về đầu trang (popup={has_popup}, diff={tray_diff:.1f}) -> Dọn sạch rồi vuốt trả lại!"
                    )
                    self.clean_all_popups(max_wait_sec=1.5, min_wait_sec=0.35)
                    frame = self._wait_for_frame(fresh=True)
                    continue
            break

    def process_vip_section(self, vip_type: str = "vip7"):
        """Quản lý toàn bộ quy trình quét và cược cho 1 tab VIP (VIP7 hoặc VIP9)."""
        self._check_stop()
        vip_label = vip_type.upper()
        max_rounds = self.cfg.vip7_rounds_per_row if vip_type == "vip7" else self.cfg.vip9_rounds_per_row

        self.enter_vip_section(vip_type)
        frame = self._ensure_screen_clean(self._wait_for_frame(fresh=True), vip_label)

        initial_rows = self.cfg.vip7_initial_rows if vip_type == "vip7" else self.cfg.vip9_initial_rows
        for idx, target_row in enumerate(initial_rows):
            self._check_stop()
            # Luôn kiểm tra popup/Withdraw trên frame mới nhất trước khi soi từng dòng
            if idx > 0:
                frame = self._ensure_screen_clean(self._wait_for_frame(fresh=False), vip_label)
            match, target_type = self.vision.check_row_for_targets(
                frame=frame,
                row_roi=target_row,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
            )
            frame, played = self._evaluate_and_play_row(frame, vip_label, f"Dòng #{idx + 1}", target_row, match, target_type, max_rounds)
            if played:
                frame = self._ensure_screen_clean(self._wait_for_frame(fresh=True), vip_label)

        # Cuộn khay lên soi các dòng phía dưới
        frame = self._ensure_clean_and_scrolled(vip_label)
        w, h = self.cfg.target_width, self.cfg.target_height

        if vip_type == "vip7":
            tray_roi = Rect(x=int(0.5694 * w), y=int(0.72 * h), w=int(0.22 * w), h=int(0.22 * h))
            match_r3, target_type_r3, roi_r3 = self._check_candidate_rois(
                frame=frame,
                candidate_rois=self.cfg.vip7_scrolled_row3_candidates,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
                fallback_tray_roi=tray_roi,
                min_cy=int(0.74 * h),
            )
            if roi_r3:
                _, played_last = self._evaluate_and_play_row(frame, "VIP7", "Dòng 3", roi_r3, match_r3, target_type_r3, max_rounds)
                if played_last:
                    self.clean_all_popups(max_wait_sec=1.5)
            else:
                logger.info(f"[VIP7] Dòng 3 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r3.confidence:.2f})")
        else:
            tray_roi_r3 = Rect(x=int(0.5694 * w), y=int(0.595 * h), w=int(0.2130 * w), h=int(0.185 * h))
            tray_roi_r4 = Rect(x=int(0.5694 * w), y=int(0.765 * h), w=int(0.2130 * w), h=int(0.165 * h))

            match_r3, target_type_r3, roi_r3 = self._check_candidate_rois(
                frame=frame,
                candidate_rois=self.cfg.vip9_scrolled_row3_candidates,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
                fallback_tray_roi=tray_roi_r3,
                min_cy=int(0.67 * h),
            )
            if roi_r3:
                frame, played_r3 = self._evaluate_and_play_row(frame, "VIP9", "Dòng 3", roi_r3, match_r3, target_type_r3, max_rounds)
                if played_r3:
                    self.clean_all_popups(max_wait_sec=1.5)
                    frame = self._wait_for_frame(fresh=True)
            else:
                logger.info(f"[VIP9] Dòng 3 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r3.confidence:.2f})")

            match_r4, target_type_r4, roi_r4 = self._check_candidate_rois(
                frame=frame,
                candidate_rois=self.cfg.vip9_scrolled_row4_candidates,
                min_threshold=self.cfg.diamond_threshold,
                enable_coin_300k=self.cfg.dump_coin_300k,
                coin_threshold=self.cfg.coin_threshold,
                fallback_tray_roi=tray_roi_r4,
                min_cy=int(0.76 * h),
            )
            if roi_r4:
                _, played_last = self._evaluate_and_play_row(frame, "VIP9", "Dòng 4", roi_r4, match_r4, target_type_r4, max_rounds)
                if played_last:
                    self.clean_all_popups(max_wait_sec=1.5)
            else:
                logger.info(f"[VIP9] Dòng 4 - Không đủ điều kiện (Không có Kim Cương hay Coin 300K, điểm KC: {match_r4.confidence:.2f})")

        # Dọn sạch mọi popup/Withdraw nảy ra trễ và xác minh khay thực sự đã cuộn trả về đầu trang
        self._ensure_clean_and_scrolled_down(vip_label)

    def reset_cycle(self) -> bool:
        """Bấm Refresh/Reset nhanh để làm mới vòng lặp; nếu bị Withdraw/OK chặn lúc bấm sẽ dọn sạch rồi bấm lại Reset."""
        self._check_stop()

        self._ensure_screen_clean(self._wait_for_frame(fresh=True), "Reset")

        cx, cy = self.cfg.reset_btn_pos
        self._tap(cx, cy, label="Reset Cycle", duration_ms=65, quiet=True)

        # Đợi Loading... tắt + 0.18s cho bảng mới render xong
        self._wait_loading_gone(appear_wait=0.25, max_wait=3.0)
        time.sleep(0.18)

        # Nếu Withdraw/OK nảy ra đúng lúc bấm Reset (chặn mất lệnh Reset) -> dọn sạch rồi bấm lại Reset!
        f_post = self._wait_for_frame(fresh=True)
        if self._check_withdraw_present(f_post)[0] or self._find_ok_button(f_post, fast=True)[0] is not None:
            logger.info("[Reset] Phát hiện Withdraw/Popup chặn lúc bấm Reset -> Dọn sạch và bấm lại Reset!")
            self.clean_all_popups(max_wait_sec=1.5)
            self._tap(cx, cy, label="Retry Reset Cycle", duration_ms=65, quiet=True)
            self._wait_loading_gone(appear_wait=0.25, max_wait=3.0)
            time.sleep(0.18)
            self._ensure_screen_clean(self._wait_for_frame(fresh=True), "Reset")

        return True

    def run_one_cycle(self) -> bool:
        """Chạy 1 chu kỳ hoàn chỉnh: luôn bắt đầu từ VIP7 -> VIP9 -> Reset (vòng sau quay lại VIP7)."""
        self._check_stop()
        self.cycle_count += 1
        cycle_start = time.perf_counter()
        first_vip = "vip7"
        second_vip = "vip9"

        logger.info(f"BẮT ĐẦU VÒNG #{self.cycle_count}")

        try:
            self.process_vip_section(first_vip)
            self._check_stop()

            self.process_vip_section(second_vip)
            self._check_stop()

            self.reset_cycle()
            self.current_vip = "vip7"
            self.active_tab = "vip9"

            total_time_sec = time.perf_counter() - cycle_start
            self.success_count += 1
            logger.info(f"Hoàn thành vòng #{self.cycle_count} trong {total_time_sec:.2f}s! (Vòng sau quay lại: VIP7)")
            return True
        except Exception as e:
            if type(e).__name__ == "BotStoppedException":
                return False
            raise
