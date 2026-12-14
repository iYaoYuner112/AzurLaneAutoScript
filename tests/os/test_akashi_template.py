"""大世界明石图标模板（CN 服）能否按 predict_akashi 的方式加载并匹配。

predict_akashi 把地图格子裁成 60×60 灰度图，再拿 TEMPLATE_SIREN_Akashi 的每一帧
（GIF 的每一帧还会额外镜像一次）做归一化相关。2026-12-14 把 CN 模板换成 betty
（AzurPilot feat/supervisor-auto-recovery）那份 10 帧 20×13 的跨视角模板，换完
必须仍然是灰度帧、每帧都小于 60×60，否则 cv2.matchTemplate 会直接抛异常而不是
返回 False。这里不校验识别率（仓库没有实机截图），只保证加载链路成立。
"""

import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import cv2
import numpy as np

from module.base.template import Template
from module.template.assets import TEMPLATE_SIREN_Akashi

# predict_akashi 的裁剪尺寸，见 module/map_detection/os_grid.py
PREDICT_CROP = 60


class AkashiTemplateTest(unittest.TestCase):
    def test_cn_template_is_an_animated_gif(self):
        self.assertTrue(TEMPLATE_SIREN_Akashi.is_gif)
        # image 里每帧存两份：原图 + 水平镜像
        self.assertGreaterEqual(len(TEMPLATE_SIREN_Akashi.image), 4)
        self.assertEqual(len(TEMPLATE_SIREN_Akashi.image) % 2, 0)

    def test_every_frame_fits_the_predict_crop(self):
        for frame in TEMPLATE_SIREN_Akashi.image:
            self.assertEqual(len(frame.shape), 2, "predict_akashi 传的是灰度图，模板帧必须是单通道")
            self.assertEqual(frame.dtype, np.uint8)
            self.assertLess(frame.shape[0], PREDICT_CROP)
            self.assertLess(frame.shape[1], PREDICT_CROP)

    def test_template_matches_itself_inside_the_predict_crop(self):
        for frame in TEMPLATE_SIREN_Akashi.image:
            image = np.full((PREDICT_CROP, PREDICT_CROP), 255, np.uint8)
            top, left = 10, 10
            image[top:top + frame.shape[0], left:left + frame.shape[1]] = frame
            self.assertTrue(TEMPLATE_SIREN_Akashi.match(image, similarity=0.85))

    def test_blank_crop_does_not_match(self):
        image = np.full((PREDICT_CROP, PREDICT_CROP), 255, np.uint8)
        self.assertFalse(TEMPLATE_SIREN_Akashi.match(image, similarity=0.85))

    def test_every_server_template_loads(self):
        for server in ("cn", "en", "jp", "tw"):
            path = os.path.join("assets", server, "template", "TEMPLATE_SIREN_Akashi.gif")
            template = Template(file=path)
            frames = template.image if template.is_gif else [template.image]
            self.assertGreaterEqual(len(frames), 1, server)
            for frame in frames:
                self.assertEqual(len(frame.shape), 2, server)
                self.assertLess(frame.shape[0], PREDICT_CROP, server)
                self.assertLess(frame.shape[1], PREDICT_CROP, server)


if __name__ == "__main__":
    unittest.main()
