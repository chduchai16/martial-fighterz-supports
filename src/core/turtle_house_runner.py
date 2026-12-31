"""
Module TurtleHouseRunnerMixin: Điều hướng qua lại giữa Chẵn Lẻ <-> Nhà Rùa
và chạy Auto Click Nhà Rùa cũng như vòng lặp Tuần Hoàn.
"""
import logging
import time
from typing import List, Optional, Tuple

logger = logging.getLogger("GameBot.Core")


class TurtleHouseRunnerMixin:
    """Mixin điều khiển chuyển cảnh Home/Event, Quay Nhà Rùa và Tuần Hoàn."""

    def _scale_pos(self, pos: Tuple[int, int]) -> Tuple[int, int]:
        """Scale toạ độ chuẩn 1080x1920 theo kích thước thiết bị hiện tại."""
        sx = self.cfg.target_width / 1080.0
        sy = self.cfg.target_height / 1920.0
        return int(round(pos[0] * sx)), int(round(pos[1] * sy))

    def _reset_bottom_nav_bar(self):
        """Kéo thanh điều hướng dưới cùng về sát bên trái để Home (115, 1835) và Event (695, 1835) luôn nằm đúng vị trí."""
        self._check_stop()
        w, h = self.cfg.target_width, self.cfg.target_height
        bx1, bx2 = int(0.20 * w), int(0.82 * w)
        by = int(0.955 * h)
        self.capture.swipe(bx1, by, bx2, by, duration=0.20)
        time.sleep(0.55)  # Đợi adb swipe kết thúc hoàn toàn + hết quán tính trước khi tap Home/Event

    def navigate_to_turtle_house(self):
        """
        Điều hướng từ màn hình hiện tại (Chẵn Lẻ) vào trong Nhà Rùa (Master Roshi's House):
        1. Kéo thanh điều hướng dưới về sát trái -> Bấm Home -> đợi chuyển cảnh.
        2. Vuốt ngang sang phải vài lần ở giữa màn hình để kéo về sát trái hiện Nhà Rùa.
        3. Bấm vào Nhà Rùa -> chờ hiện chữ Enter phía trên -> bấm Enter vào trong.
        """
        self._check_stop()
        logger.info("🏠 [Điều hướng] Chuyển từ Chẵn Lẻ -> Nhà Rùa...")
        self.clean_all_popups(max_wait_sec=1.0)
        self._reset_bottom_nav_bar()

        hx, hy = self._scale_pos(self.cfg.home_nav_pos)
        self._tap(hx, hy, label="Nav Home", duration_ms=0)
        time.sleep(1.0)
        self._wait_loading_gone(appear_wait=0.5, max_wait=3.0)

        w, h = self.cfg.target_width, self.cfg.target_height
        sx1, sx2 = int(0.18 * w), int(0.82 * w)
        sy = int(0.65 * h)
        for _ in range(3):
            self._check_stop()
            self.capture.swipe(sx1, sy, sx2, sy, duration=0.22)
            time.sleep(0.45)

        kx, ky = self._scale_pos(self.cfg.kame_house_pos)
        self._tap(kx, ky, label="Tap Nhà Rùa (Kame House)", duration_ms=0)
        time.sleep(0.55)

        ex, ey = self._scale_pos(self.cfg.kame_enter_pos)
        self._tap(ex, ey, label="Tap Enter Nhà Rùa", duration_ms=0)
        time.sleep(0.5)
        self._wait_loading_gone(appear_wait=0.6, max_wait=3.5)
        time.sleep(0.4)
        logger.info("🐢 [Điều hướng] Đã vào trong Nhà Rùa!")

    def _find_turtle_modal_close_x(self, frame) -> Optional[Tuple[int, int]]:
        """Tìm nút X (dấu X trắng nằm trong khung đỏ) của các modal Nhà Rùa (Gold Draw, Bulk Bag...) trong vùng y=14%..36%, x=80%..96%."""
        if frame is None:
            return None
        try:
            import cv2
            import numpy as np
            h, w = frame.shape[:2]
            scale = w / 1080.0
            x1, x2 = int(0.80 * w), int(0.96 * w)
            y1, y2 = int(0.14 * h), int(0.36 * h)
            crop = frame[y1:y2, x1:x2]
            if crop.size == 0:
                return None
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
            # Tìm dấu X màu trắng tinh (không bị dính liền với viền đỏ của khung modal bên dưới)
            wmask = cv2.inRange(hsv, (0, 0, 210), (180, 60, 255))
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
            wmask = cv2.morphologyEx(wmask, cv2.MORPH_CLOSE, kernel)
            cnts, _ = cv2.findContours(wmask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            red1 = cv2.inRange(hsv, (0, 130, 130), (12, 255, 255))
            red2 = cv2.inRange(hsv, (168, 130, 130), (180, 255, 255))
            rmask = cv2.bitwise_or(red1, red2)

            for c in sorted(cnts, key=cv2.contourArea, reverse=True):
                bx, by, bw, bh = cv2.boundingRect(c)
                if (28 * scale) <= bw <= (80 * scale) and (28 * scale) <= bh <= (80 * scale):
                    ar = bw / float(bh)
                    if 0.75 <= ar <= 1.35:
                        pad = int(18 * scale)
                        ry1, ry2 = max(0, by - pad), min(crop.shape[0], by + bh + pad)
                        rx1, rx2 = max(0, bx - pad), min(crop.shape[1], bx + bw + pad)
                        ring_red = float(np.mean(rmask[ry1:ry2, rx1:rx2] > 0))
                        if ring_red >= 0.25:
                            return (x1 + bx + bw // 2, y1 + by + bh // 2)
        except Exception:
            pass
        return None

    def _find_turtle_blue_btn(
        self, frame, x_range: Tuple[float, float], y_range: Tuple[float, float]
    ) -> Optional[Tuple[int, int]]:
        """Tìm nút màu xanh dương (NO / Later) trong vùng chỉ định, loại trừ thanh 200K/500K quá rộng."""
        if frame is None:
            return None
        try:
            import cv2
            import numpy as np
            h, w = frame.shape[:2]
            scale = w / 1080.0
            x1, x2 = int(x_range[0] * w), int(x_range[1] * w)
            y1, y2 = int(y_range[0] * h), int(y_range[1] * h)
            crop = frame[y1:y2, x1:x2]
            if crop.size == 0:
                return None
            hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
            bmask = cv2.inRange(hsv, (90, 110, 110), (125, 255, 255))
            kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (9, 5))
            closed = cv2.morphologyEx(bmask, cv2.MORPH_CLOSE, kernel)
            cnts, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
            for c in sorted(cnts, key=cv2.contourArea, reverse=True):
                bx, by, bw, bh = cv2.boundingRect(c)
                if (120 * scale) <= bw <= (260 * scale) and (45 * scale) <= bh <= (105 * scale):
                    patch_hsv = hsv[by + int(0.2 * bh):by + int(0.8 * bh), bx + int(0.2 * bw):bx + int(0.8 * bw)]
                    if patch_hsv.size > 0:
                        white_ratio = float(np.mean((patch_hsv[:, :, 1] <= 65) & (patch_hsv[:, :, 2] >= 195)))
                        if white_ratio >= 0.05:
                            return (x1 + bx + bw // 2, y1 + by + bh // 2)
        except Exception:
            pass
        return None

    def _find_turtle_confirm_no_btn(self, frame) -> Optional[Tuple[int, int]]:
        """Tìm nút NO màu xanh dương trên modal xác nhận tiêu vàng ('Do you really want to spend the gold?')."""
        return self._find_turtle_blue_btn(frame, (0.50, 0.78), (0.83, 0.92))

    def _find_turtle_inventory_later_btn(self, frame) -> Optional[Tuple[int, int]]:
        """Tìm nút Later màu xanh dương trên modal đầy túi ('Your inventory is full.')."""
        return self._find_turtle_blue_btn(frame, (0.14, 0.44), (0.56, 0.66))

    def _close_turtle_house_modals(self, max_rounds: int = 15):
        """Đóng sạch toàn bộ modal đang mở trong Nhà Rùa (Withdraw / Đầy túi Later / Tiêu vàng NO / Gold Draw X / Bulk Bag X / OK) trước khi sang Chẵn Lẻ."""
        time.sleep(0.60)  # Chờ nốt cú tap cuối của vòng quay Nhà Rùa mở hẳn modal/Withdraw (nếu có) trước khi dọn
        for _ in range(max_rounds):
            self._check_stop()
            frame = self._wait_for_frame(fresh=True)

            has_wd, wd_pos, wd_key = self._check_withdraw_present(frame)
            if has_wd:
                cx, cy = wd_pos if wd_pos != (0, 0) else self.cfg.rut_lui_btn_pos
                btn_name = "Rút lui" if "rut_lui" in wd_key else "Withdraw"
                self._tap(cx, cy, label=f"Dismiss {btn_name}", duration_ms=0, quiet=True)
                time.sleep(0.45)
                continue

            later_pos = self._find_turtle_inventory_later_btn(frame)
            if later_pos is not None:
                self._tap(later_pos[0], later_pos[1], label="Đóng Modal Đầy Túi (Later)", duration_ms=0, quiet=True)
                time.sleep(0.45)
                continue

            no_pos = self._find_turtle_confirm_no_btn(frame)
            if no_pos is not None:
                self._tap(no_pos[0], no_pos[1], label="Đóng Modal Tiêu Vàng (NO)", duration_ms=0, quiet=True)
                time.sleep(0.45)
                continue

            # Ưu tiên bấm X của Gold Draw / Bulk Bag TRƯỚC clean_all_popups để không bấm nhầm vào nút OK nằm bên trong Bulk Bag!
            close_pos = self._find_turtle_modal_close_x(frame)
            if close_pos is not None:
                self._tap(close_pos[0], close_pos[1], label="Đóng Modal Nhà Rùa (X)", duration_ms=0, quiet=True)
                time.sleep(0.45)
                continue

            # Chỉ bấm OK ở vùng modal dưới (y >= 78% ~ y=1689 như 'Nothing to sell'), tuyệt đối không bấm OK của Bulk Bag (y=1415)
            h = frame.shape[0]
            match_ok, ok_key = self._find_ok_button(frame, check_wd=False, fast=True)
            if match_ok and match_ok.found and match_ok.center[1] >= int(0.78 * h):
                ok_cx, ok_cy = match_ok.center
                self._tap(ok_cx, ok_cy, label="Dismiss Nhà Rùa OK", duration_ms=0, quiet=True)
                time.sleep(0.45)
                continue
            break

    def _auto_sell_trash_turtle_house(self):
        """
        Bán nhanh tướng rác (Sell mặc định: Level 1, 1-3★) trước khi rời Nhà Rùa sang Chẵn Lẻ:
        1. Bấm thùng rác SellTrash trên cùng -> mở Bulk Bag.
        2. Bấm OK để bán.
        3. Dọn sạch thông báo kết quả (Nothing to sell / OK) hoặc nút X nếu còn mở.
        """
        self._check_stop()
        steps = [
            (self.cfg.turtle_sell_trash_pos, "Mở Bulk Bag (SellTrash)", 0.65),
            (self.cfg.turtle_bulk_ok_pos, "Bấm OK bán tướng rác", 0.75),
        ]
        for pos, label, wait_sec in steps:
            self._check_stop()
            px, py = self._scale_pos(pos)
            self._tap(px, py, label=label, duration_ms=35, quiet=True)
            time.sleep(wait_sec)
        self._close_turtle_house_modals()

    def navigate_to_chan_le(self):
        """
        Điều hướng từ Nhà Rùa quay lại màn hình Chẵn Lẻ (Guess Odd or Even):
        1. Đóng sạch mọi modal đang mở trong Nhà Rùa (Gold Draw / Bulk Bag / OK / Withdraw).
        2. Bấm thùng rác (SellTrash) -> bấm OK rồi đóng sạch thông báo kết quả.
        3. Kéo thanh điều hướng dưới về sát trái -> Bấm Event -> đợi chuyển cảnh.
        4. Vuốt thanh Event trên cùng sang phải (3 lần) để lộ tab Guess Odd or Even.
        5. Bấm Guess Odd or Even -> đợi load xong.
        """
        self._check_stop()
        self._close_turtle_house_modals()
        self._auto_sell_trash_turtle_house()
        self._reset_bottom_nav_bar()

        ex, ey = self._scale_pos(self.cfg.event_nav_pos)
        self._tap(ex, ey, label="Nav Event", duration_ms=0)
        time.sleep(1.0)
        self._wait_loading_gone(appear_wait=0.5, max_wait=3.0)

        # Nếu vẫn còn modal/Withdraw của Nhà Rùa đè chặn mất cú bấm Nav Event -> dọn sạch rồi bấm lại Nav Event
        f_nav = self._wait_for_frame(fresh=True)
        if (
            self._check_withdraw_present(f_nav)[0]
            or self._find_turtle_inventory_later_btn(f_nav) is not None
            or self._find_turtle_confirm_no_btn(f_nav) is not None
            or self._find_turtle_modal_close_x(f_nav) is not None
        ):
            self._close_turtle_house_modals()
            self._reset_bottom_nav_bar()
            self._tap(ex, ey, label="Retry Nav Event", duration_ms=0)
            time.sleep(1.0)
            self._wait_loading_gone(appear_wait=0.5, max_wait=3.0)

        w, h = self.cfg.target_width, self.cfg.target_height
        tx1, tx2 = int(0.85 * w), int(0.14 * w)
        ty = int(0.075 * h)
        for _ in range(3):
            self._check_stop()
            self.capture.swipe(tx1, ty, tx2, ty, duration=0.22)
            time.sleep(0.45)

        ox, oy = self._scale_pos(self.cfg.event_odd_even_pos)
        self._tap(ox, oy, label="Tab Guess Odd or Even", duration_ms=0)
        time.sleep(0.5)
        self._wait_loading_gone(appear_wait=0.6, max_wait=3.5)
        time.sleep(0.4)

        self.active_tab = None
        self.current_vip = "vip7"
        logger.info("🎲 [Điều hướng] Đã vào lại màn hình Chẵn Lẻ!")

    def _auto_decompose_turtle_house(self):
        """
        Thao tác chậm rãi phân giải tướng đầu mỗi phiên Nhà Rùa:
        1. Bấm thùng rác SellTrash trên cùng -> mở Bulk Bag.
        2. Bấm dropdown 'Sell' -> chọn 'Decompose'.
        3. Bỏ tick mục '4-Star' (giữ Level 1 & 5-Star).
        4. Bấm OK -> bấm OK xác nhận Warning (5★) -> bấm OK đóng thông báo kết quả (nếu có).
        """
        self._check_stop()
        steps = [
            (self.cfg.turtle_sell_trash_pos, "Mở Bulk Bag (SellTrash)", 1.0),
            (self.cfg.turtle_action_dropdown_pos, "Mở dropdown Action (Sell)", 1.0),
            (self.cfg.turtle_decompose_option_pos, "Chọn Decompose", 1.0),
            (self.cfg.turtle_filter_4star_pos, "Bỏ tick 4-Star", 1.0),
            (self.cfg.turtle_bulk_ok_pos, "Bấm OK phân giải", 1.0),
            (self.cfg.turtle_warning_ok_pos, "Xác nhận Warning OK", 1.0),
            (self.cfg.turtle_result_ok_pos, "Đóng thông báo kết quả (OK)", 1.0),
        ]
        for pos, label, wait_sec in steps:
            self._check_stop()
            px, py = self._scale_pos(pos)
            self._tap(px, py, label=label, duration_ms=35, quiet=True)
            time.sleep(wait_sec)
        self._close_turtle_house_modals()

    def run_turtle_house(
        self,
        duration_minutes: float = 15.0,
        interval_ms: int = 100,
        points: Optional[List[Tuple[int, int]]] = None,
        keep_alive: bool = False,
    ) -> bool:
        """Chạy Auto Click Quay Tướng Nhà Rùa theo thứ tự 1 -> 6 trong duration_minutes."""
        pts = points or [self._scale_pos(p) for p in self.cfg.turtle_house_points]
        if not pts:
            return False

        duration_sec = max(1.0, float(duration_minutes) * 60.0)
        interval_sec = max(0.01, float(interval_ms) / 1000.0)

        if not keep_alive:
            self._stopped = False
            self.capture.start()

        t_start = time.perf_counter()
        turtle_loops = 0
        try:
            self._auto_decompose_turtle_house()
            t_start = time.perf_counter()
            while not self._stopped and (time.perf_counter() - t_start) < duration_sec:
                self._check_stop()
                if not keep_alive:
                    self.cycle_count += 1
                for idx, (px, py) in enumerate(pts):
                    self._check_stop()
                    if (time.perf_counter() - t_start) >= duration_sec:
                        break
                    self._tap(px, py, label=f"Nhà Rùa #{idx + 1}", duration_ms=25, quiet=True)
                    time.sleep(interval_sec)
                turtle_loops += 1
                if not keep_alive:
                    self.success_count += 1

            elapsed = time.perf_counter() - t_start
            logger.info(f"🏁 Hoàn thành phiên Quay Tướng Nhà Rùa ({turtle_loops} lượt trong {elapsed:.1f}s)!")
            return True
        except Exception as e:
            if type(e).__name__ == "BotStoppedException":
                return False
            raise
        finally:
            if not keep_alive:
                self.stop()

    def run_test_chan_le_to_turtle(self, turtle_minutes: float = 1.0, interval_ms: int = 100) -> bool:
        """Test luồng chuyển cảnh từ Chẵn Lẻ -> Home -> Nhà Rùa (Enter) -> Quay 1 phút -> Dừng lại."""
        logger.info(f"🧪 [TEST] Bắt đầu từ Chẵn Lẻ -> đi vào Nhà Rùa -> quay {turtle_minutes:g} phút rồi dừng...")
        self._stopped = False
        self.capture.start()
        try:
            self.navigate_to_turtle_house()
            if self._stopped:
                return False
            return self.run_turtle_house(
                duration_minutes=turtle_minutes,
                interval_ms=interval_ms,
                keep_alive=True,
            )
        except Exception as e:
            if type(e).__name__ == "BotStoppedException":
                return False
            raise
        finally:
            self.stop()

    def run_combined_cycle(
        self,
        chan_le_minutes: float = 15.0,
        turtle_minutes: float = 15.0,
        turtle_interval_ms: int = 100,
        start_first: str = "chan_le",
    ):
        """Vòng tuần hoàn liên tục giữa Chẵn Lẻ <-> Nhà Rùa."""
        first_label = "Chẵn Lẻ" if start_first == "chan_le" else "Nhà Rùa"
        logger.info(
            f"🔄 Bắt đầu chế độ TUẦN HOÀN ({first_label} trước): "
            f"Chẵn Lẻ ({chan_le_minutes:g} phút) ⇄ Nhà Rùa ({turtle_minutes:g} phút, {turtle_interval_ms}ms/nút)"
        )
        self._stopped = False
        self.capture.start()

        cl_sec = max(10.0, float(chan_le_minutes) * 60.0)
        round_idx = 0

        def _run_chan_le_phase():
            t_cl = time.perf_counter()
            while not self._stopped and (time.perf_counter() - t_cl) < cl_sec:
                ok = self.run_one_cycle()
                if not ok or self._stopped:
                    break

        def _run_turtle_phase():
            self.run_turtle_house(
                duration_minutes=turtle_minutes,
                interval_ms=turtle_interval_ms,
                keep_alive=True,
            )

        try:
            while not self._stopped:
                round_idx += 1
                if start_first == "nha_rua":
                    logger.info(f"\n================ 🔄 TUẦN HOÀN ĐỢT #{round_idx}: PHA NHÀ RÙA ({turtle_minutes:g} phút) ================")
                    _run_turtle_phase()
                    if self._stopped:
                        break
                    self.navigate_to_chan_le()
                    if self._stopped:
                        break
                    logger.info(f"\n================ 🔄 TUẦN HOÀN ĐỢT #{round_idx}: PHA CHẴN LẺ ({chan_le_minutes:g} phút) ================")
                    _run_chan_le_phase()
                    if self._stopped:
                        break
                    self.navigate_to_turtle_house()
                else:
                    logger.info(f"\n================ 🔄 TUẦN HOÀN ĐỢT #{round_idx}: PHA CHẴN LẺ ({chan_le_minutes:g} phút) ================")
                    _run_chan_le_phase()
                    if self._stopped:
                        break
                    self.navigate_to_turtle_house()
                    if self._stopped:
                        break
                    logger.info(f"\n================ 🔄 TUẦN HOÀN ĐỢT #{round_idx}: PHA NHÀ RÙA ({turtle_minutes:g} phút) ================")
                    _run_turtle_phase()
                    if self._stopped:
                        break
                    self.navigate_to_chan_le()
        except Exception as e:
            if type(e).__name__ != "BotStoppedException":
                raise
        finally:
            self.stop()
