"""
Module Vision: Xử lý template matching và so khớp hình ảnh với tính năng Auto-Scale đa độ phân giải.
Tự động scale template theo kích thước màn hình thực tế của giả lập (so với ảnh gốc 567x1006).
"""
from dataclasses import dataclass
from datetime import datetime
import logging
from pathlib import Path
from typing import Dict, List, Optional, Tuple, Union

import cv2
import numpy as np

try:
    from src.core.config import DEBUG_DIR, Rect
except ImportError:
    from .config import DEBUG_DIR, Rect

logger = logging.getLogger("GameBot.Vision")

# Kích thước ảnh chuẩn lúc crop template
REF_WIDTH = 567.0
REF_HEIGHT = 1006.0


@dataclass
class MatchResult:
    """Kết quả so khớp template."""
    found: bool
    confidence: float
    x: int = 0
    y: int = 0
    w: int = 0
    h: int = 0

    @property
    def center(self) -> Tuple[int, int]:
        return self.x + self.w // 2, self.y + self.h // 2


class VisionEngine:
    def __init__(self, templates_dict: Optional[Dict[str, Union[str, Path]]] = None):
        self._raw_templates: Dict[str, np.ndarray] = {}
        self._scaled_cache: Dict[str, Dict[float, np.ndarray]] = {}
        if templates_dict:
            for key, path in templates_dict.items():
                self.load_template(key, path)

    def load_template(self, key: str, path: Union[str, Path]) -> bool:
        """Tải template gốc từ file vào cache."""
        p = Path(path)
        if not p.exists():
            logger.debug(f"File template '{key}' chưa có (sẽ dùng toạ độ fallback): {p}")
            return False

        img = cv2.imread(str(p), cv2.IMREAD_COLOR)
        if img is None:
            return False

        self._raw_templates[key] = img
        self._scaled_cache[key] = {}
        logger.debug(f"Đã nạp template '{key}': kích thước gốc {img.shape[1]}x{img.shape[0]}")
        return True

    def get_scaled_template(self, key: str, scale: float) -> Optional[np.ndarray]:
        """Lấy template đã được scale theo tỷ lệ màn hình thực tế."""
        if key not in self._raw_templates:
            return None

        # Làm tròn scale 2 chữ số thập phân để cache
        scale_key = round(scale, 2)
        if scale_key == 1.0:
            return self._raw_templates[key]

        if scale_key not in self._scaled_cache[key]:
            orig = self._raw_templates[key]
            orig_h, orig_w = orig.shape[:2]
            new_w = max(4, int(orig_w * scale))
            new_h = max(4, int(orig_h * scale))
            resized = cv2.resize(orig, (new_w, new_h), interpolation=cv2.INTER_LINEAR)
            self._scaled_cache[key][scale_key] = resized

        return self._scaled_cache[key][scale_key]

    def find_template(
        self,
        frame: np.ndarray,
        template_key_or_path: Union[str, Path],
        threshold: float = 0.75,
        roi: Optional[Rect] = None,
        method: int = cv2.TM_CCOEFF_NORMED,
        multi_scale: bool = True,
    ) -> MatchResult:
        """
        Tìm kiếm template trong frame hoặc trong vùng ROI.
        Tự động tính scale factor dựa trên độ phân giải thực tế của frame.
        """
        key = str(template_key_or_path)
        if key not in self._raw_templates:
            # Thử nạp nếu là đường dẫn
            if not self.load_template(key, template_key_or_path):
                return MatchResult(found=False, confidence=0.0)

        f_h, f_w = frame.shape[:2]
        scale = f_w / REF_WIDTH

        # Thử nghiệm 1 scale chuẩn (khi multi_scale=False) hoặc 3 mức scale lân cận
        scales_to_try = [scale, scale * 0.95, scale * 1.05] if multi_scale else [scale]
        best_res = MatchResult(found=False, confidence=-1.0)

        offset_x, offset_y = 0, 0
        search_area = frame
        if roi is not None:
            offset_x, offset_y = roi.x, roi.y
            y1 = max(0, min(roi.y, f_h))
            y2 = max(0, min(roi.y + roi.h, f_h))
            x1 = max(0, min(roi.x, f_w))
            x2 = max(0, min(roi.x + roi.w, f_w))
            search_area = frame[y1:y2, x1:x2]

        sa_h, sa_w = search_area.shape[:2]

        for s in scales_to_try:
            tpl = self.get_scaled_template(key, s)
            if tpl is None:
                continue
            t_h, t_w = tpl.shape[:2]
            if sa_h < t_h or sa_w < t_w:
                continue

            res = cv2.matchTemplate(search_area, tpl, method)
            min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(res)

            score = float(max_val) if method in (cv2.TM_CCOEFF_NORMED, cv2.TM_CCORR_NORMED) else float(1.0 - min_val)

            if score > best_res.confidence:
                match_x, match_y = max_loc if method in (cv2.TM_CCOEFF_NORMED, cv2.TM_CCORR_NORMED) else min_loc
                best_res = MatchResult(
                    found=(score >= threshold),
                    confidence=score,
                    x=match_x + offset_x,
                    y=match_y + offset_y,
                    w=t_w,
                    h=t_h
                )

        if best_res.confidence < 0:
            best_res.confidence = 0.0

        return best_res

    def _has_diamond_blue_center(self, frame: np.ndarray, match: MatchResult) -> bool:
        """
        Xác nhận tâm vùng khớp thực sự chứa sắc xanh lam (cyan/blue) của Kim Cương,
        loại trừ triệt để các ô phần thưởng màu vàng/cam (Coin, Ngọc vàng...) có chung khung nền tia nắng.
        """
        if frame is None or match.w <= 0 or match.h <= 0:
            return False

        f_h, f_w = frame.shape[:2]
        y1 = max(0, int(match.y + 0.24 * match.h))
        y2 = min(f_h, int(match.y + 0.72 * match.h))
        x1 = max(0, int(match.x + 0.22 * match.w))
        x2 = min(f_w, int(match.x + 0.74 * match.w))
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return False

        hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
        b = crop[:, :, 0].astype(np.int16)
        r = crop[:, :, 2].astype(np.int16)
        blue_mask = (
            (hsv[:, :, 0] >= 85)
            & (hsv[:, :, 0] <= 130)
            & (hsv[:, :, 1] >= 50)
            & (hsv[:, :, 2] >= 100)
            & ((b - r) > 15)
        )
        blue_ratio = float(np.count_nonzero(blue_mask)) / float(crop.shape[0] * crop.shape[1])
        return blue_ratio >= 0.12

    def check_row_for_diamond(
        self,
        frame: np.ndarray,
        row_roi: Rect,
        min_threshold: float = 0.72
    ) -> MatchResult:
        """
        Kiểm tra một dòng cụ thể xem có chứa Kim Cương hay không:
        1. Lọc màu xanh lam siêu nhanh (<0.5ms): không đủ pixel xanh lam thì loại luôn khỏi chạy matchTemplate.
        2. So khớp 1 scale chuẩn trước; chỉ fallback đa scale nếu điểm ở vùng sát ngưỡng.
        3. Xác thực tâm icon thực sự có sắc xanh lam để không nhận nhầm vật phẩm vàng.
        """
        if frame is None:
            return MatchResult(found=False, confidence=0.0)

        f_h, f_w = frame.shape[:2]
        y1 = max(0, min(row_roi.y, f_h))
        y2 = max(0, min(row_roi.y + row_roi.h, f_h))
        x1 = max(0, min(row_roi.x, f_w))
        x2 = max(0, min(row_roi.x + row_roi.w, f_w))
        roi_crop = frame[y1:y2, x1:x2]
        if roi_crop.size == 0:
            return MatchResult(found=False, confidence=0.0)

        # Pre-filter màu xanh lam (<0.5ms): kim cương thật có hàng trăm pixel B > R + 15 & B > 120
        b = roi_crop[:, :, 0].astype(np.int16)
        r = roi_crop[:, :, 2].astype(np.int16)
        scale_1080 = f_w / 1080.0
        min_blue_px = max(12, int(30 * scale_1080 * scale_1080))
        if int(np.count_nonzero((b > 120) & ((b - r) > 15))) < min_blue_px:
            return MatchResult(found=False, confidence=0.0)

        best_match = self.find_template(
            frame=frame,
            template_key_or_path="kim_cuong",
            threshold=min_threshold,
            roi=row_roi,
            multi_scale=False,
        )
        if best_match.confidence < min_threshold and best_match.confidence >= 0.55:
            best_match = self.find_template(
                frame=frame,
                template_key_or_path="kim_cuong",
                threshold=min_threshold,
                roi=row_roi,
                multi_scale=True,
            )

        if best_match.confidence >= min_threshold and self._has_diamond_blue_center(frame, best_match):
            best_match.found = True
        else:
            best_match.found = False
            if best_match.confidence >= min_threshold:
                best_match.confidence = min(best_match.confidence, 0.35)
        return best_match

    def _extract_digit_boxes(self, frame: np.ndarray, row_roi: Rect) -> Tuple[np.ndarray, List[Tuple[int, int, int, int]]]:
        """
        Trích xuất cụm box chữ số số lượng chân avatar:
        1. Vùng cắt Y [cy - 100 .. cy + 70], X [120 .. 192] bao trọn cả trạng thái ban đầu và cuộn lỡ.
        2. Lọc dải màu vàng cam [12..30, 160..255, 160..255] loại trừ tóc Salza và kính Scouter (H > 35).
        3. Tiêu chuẩn viền đen đậm (black_cnt >= 40) loại bỏ hoàn toàn các mảng sáng nền avatar.
        4. Gom cụm các chữ số liền kề nhau (cùng baseline Y <= 6px VÀ khoảng cách X <= 16px).
        """
        h, w = frame.shape[:2]
        scale = w / 1080.0
        cy_reward = row_roi.y + row_roi.h // 2

        y1 = max(0, int((cy_reward - 100) * scale))
        y2 = min(h, int((cy_reward + 70) * scale))
        x1 = int(100 * scale)
        x2 = int(212 * scale)

        strip = frame[y1:y2, x1:x2]
        if strip.size == 0:
            return strip, []

        hsv = cv2.cvtColor(strip, cv2.COLOR_BGR2HSV)
        lower_yellow = np.array([12, 150, 150], dtype=np.uint8)
        upper_yellow = np.array([32, 255, 255], dtype=np.uint8)
        mask = cv2.inRange(hsv, lower_yellow, upper_yellow)

        contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        clean_boxes = []
        for c in contours:
            if cv2.contourArea(c) > 20:
                bx, by, bw, bh = cv2.boundingRect(c)
                if (14 * scale <= bh <= 34 * scale) and (4 * scale <= bw <= 30 * scale):
                    patch = strip[max(0, by - 2):min(strip.shape[0], by + bh + 2), max(0, bx - 2):min(strip.shape[1], bx + bw + 2)]
                    # Nới ngưỡng tối < 70 để chịu được ảnh resize từ cửa sổ MuMu
                    black_cnt = np.count_nonzero((patch[:, :, 0] < 70) & (patch[:, :, 1] < 70) & (patch[:, :, 2] < 70))
                    is_thin_one = (bw <= int(13 * scale)) and (black_cnt >= int(30 * (scale * scale))) and (bx < int(80 * scale))
                    if black_cnt >= int(85 * (scale * scale)) or is_thin_one or (cv2.contourArea(c) >= 250 and bx < int(80 * scale)):
                        clean_boxes.append((bx, by, bw, bh))

        clean_boxes.sort(key=lambda b: b[0])
        clusters = []
        for b in clean_boxes:
            added = False
            cy_b = b[1] + b[3] / 2.0
            for cl in clusters:
                last = cl[-1]
                cy_last = last[1] + last[3] / 2.0
                dist_x = b[0] - (last[0] + last[2])
                # Cho phép dist_x từ 0px (sát nhau / tách đôi) đến 15px
                if abs(cy_b - cy_last) <= int(4.0 * scale) and (0 <= dist_x <= int(15 * scale)):
                    cl.append(b)
                    added = True
                    break
            if not added:
                clusters.append([b])

        # Lọc bỏ các cụm đơn lẻ ở rìa trái (x tuyệt đối < 155 => bx < 55 vì x1=100)
        valid_clusters = []
        for cl in clusters:
            if len(cl) >= 2 or cl[0][0] >= int(55 * scale):
                valid_clusters.append(cl)

        if not valid_clusters:
            return strip, []

        # Chọn cụm số: ưu tiên cụm có nhiều chữ số (số 2 chữ số trở lên), nếu cùng số chữ số thì chọn cụm nằm ở đáy chân avatar (bottom Y lớn nhất)
        best_cl = max(valid_clusters, key=lambda cl: (len(cl), max(b[1] + b[3] for b in cl)))
        best_cl.sort(key=lambda b: b[0])
        return strip, best_cl

    def is_input_zero(self, frame: np.ndarray, row_roi: Rect) -> bool:
        """
        Kiểm tra ô avatar có số lượng nguyên liệu = 0 hay không:
        1. Trích xuất digit boxes chân avatar: Nếu có > 1 chữ số (10, 20, 45, 0962...) -> Chắc chắn KHÔNG PHẢI số 0 đơn lẻ!
        2. So khớp template chuẩn 'input_zero' trong dải chân avatar: Y [cy - 100 .. cy + 120], X [120 .. 220].
           (Không dùng đếm pixel vàng thô bên trái để tránh nền vàng của avatar như Devil Belt đánh lừa).
        3. Fallback phân tích hình học chữ số qua contour (_extract_digit_boxes):
           - Phải có đúng 1 chữ số duy nhất.
           - Tâm chữ số phải có lỗ rỗng màu đen (black_cnt >= 10).
           - Nửa dưới chữ số phải có tính đối xứng tròn (symmetry_ratio >= 0.80).
        """
        if frame is None:
            return False

        h, w = frame.shape[:2]
        scale = w / 1080.0
        cy_reward = row_roi.y + row_roi.h // 2

        # 1. Trích xuất digit boxes trước: nếu có > 1 chữ số (10, 20, 45, 0962...) -> False ngay!
        strip_d, digits = self._extract_digit_boxes(frame, row_roi)
        if len(digits) > 1:
            return False

        y1 = max(0, int(cy_reward - 100 * scale))
        y2 = min(h, int(cy_reward + 120 * scale))
        x1 = int(120 * scale)
        x2 = int(220 * scale)

        search_strip = frame[y1:y2, x1:x2]
        if search_strip.size == 0:
            return False

        # 2. So khớp template chuẩn 'input_zero' trong dải chân avatar (cả BGR lẫn mask vàng để không lệ thuộc màu nền avatar)
        tpl = self._raw_templates.get("input_zero")
        if tpl is not None:
            if abs(scale - 1.0) > 0.05:
                tpl = cv2.resize(tpl, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)

            if search_strip.shape[0] >= tpl.shape[0] and search_strip.shape[1] >= tpl.shape[1]:
                res = cv2.matchTemplate(search_strip, tpl, cv2.TM_CCOEFF_NORMED)
                _, max_val, _, _ = cv2.minMaxLoc(res)
                min_tpl_conf = 0.72 if len(digits) == 1 else 0.78
                if max_val >= min_tpl_conf:
                    return True

            if len(digits) == 1 and strip_d.shape[0] >= tpl.shape[0] and strip_d.shape[1] >= tpl.shape[1]:
                hsv_t = cv2.cvtColor(tpl, cv2.COLOR_BGR2HSV)
                mask_t = cv2.inRange(hsv_t, np.array([12, 150, 150], dtype=np.uint8), np.array([32, 255, 255], dtype=np.uint8)).astype(np.float32)
                hsv_s = cv2.cvtColor(strip_d, cv2.COLOR_BGR2HSV)
                mask_s = cv2.inRange(hsv_s, np.array([12, 150, 150], dtype=np.uint8), np.array([32, 255, 255], dtype=np.uint8)).astype(np.float32)
                if np.any(mask_t > 0) and np.any(mask_s > 0):
                    res_m = cv2.matchTemplate(mask_s, mask_t, cv2.TM_CCOEFF_NORMED)
                    _, max_m, _, max_l = cv2.minMaxLoc(res_m)
                    if max_m >= 0.82:
                        # Xác nhận tâm của số 0 khớp được phải rỗng tối (không có nét vàng cắt ngang như số 6, 8, 9, 3)
                        mx, my = max_l
                        tw, th = tpl.shape[1], tpl.shape[0]
                        c_patch = strip_d[my + th // 2 - 3:my + th // 2 + 4, mx + tw // 2 - 3:mx + tw // 2 + 4]
                        c_mask = mask_s[my + th // 2 - 3:my + th // 2 + 4, mx + tw // 2 - 3:mx + tw // 2 + 4]
                        if c_patch.size > 0 and np.count_nonzero(c_mask > 0) <= 2:
                            b_cnt = np.count_nonzero((c_patch[:, :, 0] < 75) & (c_patch[:, :, 1] < 75) & (c_patch[:, :, 2] < 75))
                            if b_cnt >= 12:
                                return True

        # 3. Fallback nhận diện hình học viền contour
        if len(digits) == 1:
            bx, by, bw, bh = digits[0]
            patch = strip_d[by:by + bh, bx:bx + bw]
            py, px = patch.shape[0] // 2, patch.shape[1] // 2
            center_area = patch[max(0, py - 3):min(patch.shape[0], py + 4), max(0, px - 3):min(patch.shape[1], px + 4)]
            if center_area.size > 0:
                black_cnt = np.count_nonzero((center_area[:, :, 0] < 65) & (center_area[:, :, 1] < 65) & (center_area[:, :, 2] < 65))
                hsv_c = cv2.cvtColor(center_area, cv2.COLOR_BGR2HSV)
                yellow_center = np.count_nonzero((hsv_c[:, :, 0] >= 12) & (hsv_c[:, :, 0] <= 32) & (hsv_c[:, :, 1] >= 150) & (hsv_c[:, :, 2] >= 150))
                if black_cnt >= 12 and yellow_center <= 2:
                    h_p = patch.shape[0]
                    bottom_patch = patch[int(0.40 * h_p):, :]
                    mid_x = bottom_patch.shape[1] // 2
                    hsv_b = cv2.cvtColor(bottom_patch, cv2.COLOR_BGR2HSV)
                    mask_b = cv2.inRange(hsv_b, np.array([12, 160, 160], dtype=np.uint8), np.array([30, 255, 255], dtype=np.uint8))
                    cnt_l = np.count_nonzero(mask_b[:, :mid_x])
                    cnt_r = np.count_nonzero(mask_b[:, mid_x:])
                    symmetry_ratio = min(cnt_l, cnt_r) / max(1, max(cnt_l, cnt_r))
                    if symmetry_ratio >= 0.80:
                        return True

        return False

    def is_input_greater_than_30(self, frame: np.ndarray, row_roi: Rect) -> bool:
        """
        Kiểm tra số lượng nguyên liệu đầu vào ở ô avatar bên trái có lớn hơn 30 hay không (> 30).
        Quy tắc:
        1. Nếu is_input_zero là True -> Chắc chắn = 0 (không > 30) -> return False.
        2. Cắt strip chân avatar chuẩn xác qua _extract_digit_boxes.
        3. Phân loại theo số lượng chữ số:
           - Số lượng chữ số <= 1 (tức 0..9): Không > 30 -> False.
           - Số lượng chữ số >= 3 (tức >= 100): Chắc chắn > 30 -> True.
           - Số lượng chữ số == 2 (tức 10..99):
             + So khớp chữ số hàng chục với template:
             + Nếu hàng chục là '0' (conf >= 0.78) -> Không > 30 -> False.
             + Nếu hàng chục là '1' (conf >= 0.78) -> 10..19 -> False.
             + Nếu hàng chục là '2' (conf >= 0.78) -> 20..29 -> False.
             + Nếu hàng chục là '3' (conf >= 0.78) -> 30..39:
                 Kiểm tra chữ số hàng đơn vị: nếu là '0' (conf >= 0.78) -> Đúng 30 (Không > 30) -> False.
                 Nếu hàng đơn vị khác '0' -> 31..39 -> True.
             + Nếu hàng chục không phải 1, 2, 3 (là 4, 5, 6, 7, 8, 9) -> > 30 -> True.
        """
        # Nếu đã xác định số lượng = 0 thì tuyệt đối không thể > 30
        if self.is_input_zero(frame, row_roi):
            return False

        strip, digit_boxes = self._extract_digit_boxes(frame, row_roi)
        num_digits = len(digit_boxes)

        if num_digits <= 1:
            return False
        if num_digits >= 3:
            # Nếu là 3 mảnh do 1 chữ số bị tách đôi nét (tổng bề rộng cụm < 42px) -> kiểm tra như số 2 chữ số thay vì kết luận >= 100
            scale_chk = frame.shape[1] / 1080.0
            span_w = (digit_boxes[-1][0] + digit_boxes[-1][2]) - digit_boxes[0][0]
            if num_digits > 3 or span_w >= int(42 * scale_chk):
                return True

        # Đang có đúng 2 chữ số (10..99)
        # Bóc tách chữ số hàng chục (box đầu tiên) kèm viền đệm 4px
        scale = frame.shape[1] / 1080.0
        t_bx, t_by, t_bw, t_bh = digit_boxes[0]
        pad = int(4 * scale)
        py1 = max(0, t_by - pad)
        py2 = min(strip.shape[0], t_by + t_bh + pad)
        px1 = max(0, t_bx - pad)
        px2 = min(strip.shape[1], t_bx + t_bw + pad)
        crop_tens = strip[py1:py2, px1:px2]

        def _match_digit_tpl(crop_img: np.ndarray, tpl_key: str) -> float:
            tpl = self._raw_templates.get(tpl_key)
            if tpl is None:
                return 0.0
            if abs(scale - 1.0) > 0.05:
                tpl = cv2.resize(tpl, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
            if crop_img.shape[0] < tpl.shape[0] or crop_img.shape[1] < tpl.shape[1]:
                new_h = max(crop_img.shape[0], tpl.shape[0] + 4)
                new_w = max(crop_img.shape[1], tpl.shape[1] + 4)
                padded = np.zeros((new_h, new_w, 3), dtype=np.uint8)
                padded[:crop_img.shape[0], :crop_img.shape[1]] = crop_img
                crop_img = padded
            res = cv2.matchTemplate(crop_img, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_v, _, _ = cv2.minMaxLoc(res)
            return float(max_v)

        # Kiểm tra tính hợp lệ của box hàng chục: phải có pixel chữ số màu vàng cam
        lower_yellow = np.array([12, 160, 160], dtype=np.uint8)
        upper_yellow = np.array([30, 255, 255], dtype=np.uint8)
        hsv_tens = cv2.cvtColor(crop_tens, cv2.COLOR_BGR2HSV)
        mask_tens = cv2.inRange(hsv_tens, lower_yellow, upper_yellow)
        if np.count_nonzero(mask_tens) < int(35 * (scale * scale)):
            # Box hàng chục không phải chữ số màu vàng (chỉ là viền/nhiễu nền avatar) -> Không > 30!
            return False

        conf_0_tens = _match_digit_tpl(crop_tens, "input_zero")
        if conf_0_tens >= 0.75:
            return False  # Hàng chục là 0 -> không > 30

        # Trích xuất box thứ hai (hàng đơn vị)
        u_bx, u_by, u_bw, u_bh = digit_boxes[1]
        uy1 = max(0, u_by - pad)
        uy2 = min(strip.shape[0], u_by + u_bh + pad)
        ux1 = max(0, u_bx - pad)
        ux2 = min(strip.shape[1], u_bx + u_bw + pad)
        crop_units = strip[uy1:uy2, ux1:ux2]
        conf_0_units = _match_digit_tpl(crop_units, "input_zero")

        # Nếu hàng đơn vị là 0 và hàng chục cũng có hình dạng 0 (hoặc cụm số lặp 00) -> không > 30!
        if conf_0_units >= 0.78 and conf_0_tens >= 0.65:
            return False

        conf_1 = _match_digit_tpl(crop_tens, "digit_1")
        if conf_1 >= 0.72 or (t_bw <= int(12 * scale) and conf_1 >= 0.60):
            return False  # Hàng chục là 1 (10..19) -> không > 30

        conf_2 = _match_digit_tpl(crop_tens, "digit_2")
        if conf_2 >= 0.78:
            return False  # Hàng chục là 2 (20..29) -> không > 30

        conf_3 = _match_digit_tpl(crop_tens, "digit_3")
        if conf_3 >= 0.78:
            # Hàng chục là 3: Kiểm tra chữ số hàng đơn vị (box thứ hai)
            if conf_0_units >= 0.78:
                return False  # Là số 30 đúng nghĩa -> không > 30
            return True  # 31..39 -> > 30

        # Hàng chục không phải 1, 2, 3 (là 4, 5, 6, 7, 8, 9) -> chắc chắn > 30
        return True

    def get_row_frequency(self, frame: np.ndarray, row_roi: Rect) -> int:
        """
        Đọc chính xác số lượt đổi khả dụng của dòng (Frequency: X):
        - Quét dải tọa độ dòng chữ 'Frequency: ' (Y [cy - 10 .. cy + 125], X [220 .. 480]).
        - Định vị template 'freq_prefix' ('Frequency:').
        - So khớp ô chữ số ngay sau dấu ':' với các template số 'freq_d0', 'freq_d1', 'freq_d2', 'freq_d3'.
        - Trả về số nguyên X thuộc {0, 1, 2, 3}.
        - Nếu không tìm thấy template hoặc không khớp số -> Trả về -1 (không xác định).
        """
        h, w = frame.shape[:2]
        scale = w / 1080.0
        cy = row_roi.y + row_roi.h // 2
        y1 = max(0, int((cy - 10) * scale))
        y2 = min(h, int((cy + 125) * scale))
        x1 = int(220 * scale)
        x2 = int(480 * scale)
        strip = frame[y1:y2, x1:x2]
        if strip.size == 0:
            return -1

        tpl_prefix = self._raw_templates.get("freq_prefix")
        if tpl_prefix is None:
            return -1

        if abs(scale - 1.0) > 0.05:
            tpl_prefix = cv2.resize(tpl_prefix, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)

        if strip.shape[0] < tpl_prefix.shape[0] or strip.shape[1] < tpl_prefix.shape[1]:
            return -1

        strip_gray = cv2.cvtColor(strip, cv2.COLOR_BGR2GRAY) if len(strip.shape) == 3 else strip
        prefix_gray = cv2.cvtColor(tpl_prefix, cv2.COLOR_BGR2GRAY) if len(tpl_prefix.shape) == 3 else tpl_prefix

        res = cv2.matchTemplate(strip_gray, prefix_gray, cv2.TM_CCOEFF_NORMED)
        _, max_v, _, max_l = cv2.minMaxLoc(res)
        if max_v < 0.70:
            return -1

        fx, fy = max_l
        fw, fh = tpl_prefix.shape[1], tpl_prefix.shape[0]

        crop_num = strip_gray[fy:fy + fh, fx + fw:min(strip_gray.shape[1], fx + fw + int(35 * scale))]

        best_digit = -1
        best_score = -1.0
        for digit in [0, 1, 2, 3]:
            tpl_d = self._raw_templates.get(f"freq_d{digit}")
            if tpl_d is None:
                continue
            if abs(scale - 1.0) > 0.05:
                tpl_d = cv2.resize(tpl_d, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
            tpl_d_gray = cv2.cvtColor(tpl_d, cv2.COLOR_BGR2GRAY) if len(tpl_d.shape) == 3 else tpl_d

            cur_crop = crop_num
            if cur_crop.shape[0] < tpl_d_gray.shape[0] or cur_crop.shape[1] < tpl_d_gray.shape[1]:
                new_h = max(cur_crop.shape[0], tpl_d_gray.shape[0] + 4)
                new_w = max(cur_crop.shape[1], tpl_d_gray.shape[1] + 4)
                p = np.zeros((new_h, new_w), dtype=np.uint8)
                p[:cur_crop.shape[0], :cur_crop.shape[1]] = cur_crop
                cur_crop = p

            res_d = cv2.matchTemplate(cur_crop, tpl_d_gray, cv2.TM_CCOEFF_NORMED)
            _, v_d, _, _ = cv2.minMaxLoc(res_d)
            if v_d > best_score:
                best_score = v_d
                best_digit = digit

        if best_score >= 0.72:
            return best_digit
        return -1

    def is_frequency_zero(self, frame: np.ndarray, row_roi: Rect) -> bool:
        """
        Kiểm tra số lượt đổi của dòng (Frequency: X) có bằng 0 hay không:
        Trả về True nếu Frequency == 0 (đã hết sạch lượt đổi), ngược lại False (còn lượt).
        """
        freq = self.get_row_frequency(frame, row_roi)
        return freq == 0

    def check_row_for_targets(
        self,
        frame: np.ndarray,
        row_roi: Rect,
        min_threshold: float = 0.75,
        enable_coin_300k: bool = False,
        coin_threshold: float = 0.75
    ) -> Tuple[MatchResult, str]:
        """
        Kiểm tra một dòng cụ thể xem có chứa mục tiêu nhận quà hay không:
        1. Luôn ưu tiên kiểm tra Kim Cương: 'kim_cuong_inner', 'kim_cuong'
        2. Nếu bật enable_coin_300k: kiểm tra thêm phần thưởng 300,000 Coin ('coin_300k', 'coin_300000_text')
        Trả về (MatchResult, target_type) với target_type là 'DIAMOND', 'COIN_300K' hoặc 'NONE'.
        """
        # 1. Ưu tiên kiểm tra Kim Cương
        diamond_match = self.check_row_for_diamond(frame, row_roi, min_threshold)
        if diamond_match.found:
            return diamond_match, "DIAMOND"

        # 2. Nếu bật xả kho Coin 300k: kiểm tra nguyên liệu > 30 (~1ms) TRƯỚC, nếu <= 30 thì bỏ qua matchTemplate
        if enable_coin_300k and self.is_input_greater_than_30(frame, row_roi):
            best_coin = MatchResult(found=False, confidence=0.0)
            for c_key in ["coin_300k", "coin_300000_text"]:
                match_c = self.find_template(
                    frame=frame,
                    template_key_or_path=c_key,
                    threshold=coin_threshold,
                    roi=row_roi,
                    multi_scale=False,
                )
                if match_c.confidence > best_coin.confidence:
                    best_coin = match_c
                if best_coin.confidence >= coin_threshold:
                    best_coin.found = True
                    return best_coin, "COIN_300K"

        return diamond_match, "NONE"

    def find_best_matching_row(
        self,
        frame: np.ndarray,
        template_key_or_path: Union[str, Path],
        rows: List[Rect],
        min_threshold: float = 0.80
    ) -> Tuple[Optional[int], Optional[MatchResult], List[float]]:
        """
        Quét tất cả các dòng (ROIs), so khớp template và trả về dòng có điểm cao nhất.
        """
        # Sử dụng duy nhất mẫu 'kim_cuong'
        template_keys = [template_key_or_path]
        if str(template_key_or_path) == "kim_cuong":
            template_keys = ["kim_cuong"]

        best_overall_idx = None
        best_overall_match = None
        best_overall_scores = []
        highest_score = -1.0

        f_h, f_w = frame.shape[:2]

        for t_key in template_keys:
            scores: List[float] = []
            matches: List[MatchResult] = []

            for i, row_roi in enumerate(rows):
                match = self.find_template(
                    frame=frame,
                    template_key_or_path=t_key,
                    threshold=0.0,
                    roi=row_roi
                )
                scores.append(match.confidence)
                matches.append(match)

            if scores:
                idx = int(np.argmax(scores))
                if scores[idx] > highest_score:
                    highest_score = scores[idx]
                    best_overall_idx = idx
                    best_overall_match = matches[idx]
                    best_overall_scores = scores

        if best_overall_scores:
            logger.info(f"Frame ({f_w}x{f_h}) -> Điểm quét từng dòng: {[round(s, 3) for s in best_overall_scores]} (Dòng cao nhất: #{best_overall_idx+1}: {highest_score:.3f})")

        if highest_score >= min_threshold and best_overall_match is not None:
            best_overall_match.found = True
            return best_overall_idx, best_overall_match, best_overall_scores
        else:
            logger.warning(f"Không có dòng nào đạt ngưỡng {min_threshold:.2f} (Điểm cao nhất: #{best_overall_idx+1 if best_overall_idx is not None else '?'} = {highest_score:.3f})")
            return None, best_overall_match, best_overall_scores

    def save_debug_image(
        self,
        frame: np.ndarray,
        label: str,
        highlight_rects: Optional[List[Union[Rect, Tuple[int, int, int, int]]]] = None,
        highlight_points: Optional[List[Tuple[int, int]]] = None
    ) -> Path:
        """Lưu ảnh debug kèm các vùng highlight."""
        debug_img = frame.copy()

        if highlight_rects:
            for r in highlight_rects:
                if isinstance(r, Rect):
                    cv2.rectangle(debug_img, (r.x, r.y), (r.x2, r.y2), (0, 255, 0), 2)
                elif isinstance(r, (tuple, list)) and len(r) == 4:
                    cv2.rectangle(debug_img, (r[0], r[1]), (r[0] + r[2], r[1] + r[3]), (0, 255, 0), 2)

        if highlight_points:
            for pt in highlight_points:
                cv2.circle(debug_img, pt, 8, (0, 0, 255), -1)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"{timestamp}_{label}.png"
        out_path = DEBUG_DIR / filename
        cv2.imwrite(str(out_path), debug_img)
        logger.info(f"Đã lưu ảnh debug: {out_path}")
        return out_path
