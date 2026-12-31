import cv2
import numpy as np

from src.core.config import BotConfig
from src.core.popup_handler import PopupHandlerMixin
from src.core.vision import VisionEngine


class _DummyBot(PopupHandlerMixin):
    def __init__(self, cfg: BotConfig, vision: VisionEngine):
        self.cfg = cfg
        self.vision = vision


def test_ok_button_rejects_orange_row_artifact_and_accepts_real_ok():
    cfg = BotConfig()
    vision = VisionEngine(cfg.templates)
    bot = _DummyBot(cfg, vision)

    # 1. Tạo một mảng vàng/cam giống chi tiết trên dòng item tại (538, 1337) -> không được nhận là Modal OK
    frame_fake = np.zeros((cfg.target_height, cfg.target_width, 3), dtype=np.uint8)
    frame_fake[1305:1370, 440:635] = (30, 175, 235)  # cam/vàng đặc nhưng không có chữ OK
    match_fake, key_fake = bot._find_ok_button(frame_fake, check_wd=False, fast=True)
    assert match_fake is None
    assert key_fake == ""

    # 2. Đặt nút OK thật (đã scale theo 1080/590) tại (538, 1337) -> phải nhận diện chuẩn xác
    ok_raw = cv2.imread("assets/templates/ok_button.png")
    assert ok_raw is not None
    scale = cfg.target_width / 590.0
    ok_scaled = cv2.resize(ok_raw, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)
    oh, ow = ok_scaled.shape[:2]
    y0 = 1337 - oh // 2
    x0 = 538 - ow // 2

    frame_real = np.zeros((cfg.target_height, cfg.target_width, 3), dtype=np.uint8)
    frame_real[y0:y0 + oh, x0:x0 + ow] = ok_scaled
    match_real, key_real = bot._find_ok_button(frame_real, check_wd=False, fast=True)
    assert match_real is not None and match_real.found is True
    assert key_real in ("color_ok_btn", "ok_btn", "ok_btn_vi")
