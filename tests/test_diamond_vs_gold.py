import cv2
import numpy as np

from src.core.config import BotConfig
from src.core.vision import VisionEngine


def test_diamond_vs_gold_card_not_confused():
    cfg = BotConfig()
    vision = VisionEngine(cfg.templates)
    roi = cfg.vip9_initial_rows[0]

    kc_raw = cv2.imread("assets/templates/kim_cuong_icon.png")
    assert kc_raw is not None
    scale = cfg.target_width / 590.0
    kc = cv2.resize(kc_raw, (0, 0), fx=scale, fy=scale, interpolation=cv2.INTER_LINEAR)

    # 1. Đặt thẻ Kim Cương thật vào ROI Dòng #1 VIP9 -> phải nhận diện là DIAMOND
    frame_diamond = np.zeros((cfg.target_height, cfg.target_width, 3), dtype=np.uint8)
    y0, x0 = roi.y + 40, roi.x + 40
    frame_diamond[y0:y0 + kc.shape[0], x0:x0 + kc.shape[1]] = kc

    match_d, type_d = vision.check_row_for_targets(
        frame_diamond, roi, min_threshold=cfg.diamond_threshold, enable_coin_300k=True, coin_threshold=cfg.coin_threshold
    )
    assert match_d.found is True
    assert type_d == "DIAMOND"

    # 2. Thay vùng kim cương xanh ở giữa bằng màu vàng/đồng (giữ nguyên khung nền tia nắng + viền + chữ 100)
    # Trước đây TM_CCOEFF_NORMED đạt ~0.75-0.87 và nhận nhầm là Kim Cương; giờ phải bị loại hoàn toàn.
    fake_gold = kc.copy()
    ch, cw = fake_gold.shape[:2]
    center_patch = fake_gold[int(0.22 * ch):int(0.73 * ch), int(0.22 * cw):int(0.78 * cw)]
    b = center_patch[:, :, 0].astype(np.int16)
    r = center_patch[:, :, 2].astype(np.int16)
    center_patch[(b - r) > 15] = [45, 195, 220]

    frame_gold = np.zeros((cfg.target_height, cfg.target_width, 3), dtype=np.uint8)
    frame_gold[y0:y0 + fake_gold.shape[0], x0:x0 + fake_gold.shape[1]] = fake_gold

    match_g, type_g = vision.check_row_for_targets(
        frame_gold, roi, min_threshold=0.72, enable_coin_300k=True, coin_threshold=cfg.coin_threshold
    )
    assert match_g.found is False
    assert type_g != "DIAMOND"
