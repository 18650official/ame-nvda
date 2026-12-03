# -*- coding: utf-8 -*-
"""逐字 OCR 的切分测试：不加载识别引擎，只验证格子切得对。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "stt"))

import ocr  # noqa: E402


def synthetic(width=200, height=60):
    """黑底上四个白块，模拟四个字符的位置。"""
    gray = np.zeros((height, width), dtype=np.uint8)
    centers = [25, 75, 125, 175]
    for center in centers:
        gray[15:45, center - 12 : center + 12] = 255
    return gray


class CellBoxTests(unittest.TestCase):
    def test_boxes_are_ordered_and_separate(self):
        gray = synthetic()
        mask = ocr._ink_mask(gray)
        boxes = ocr._cell_boxes(mask, 4)
        self.assertEqual(len(boxes), 4)
        for x1, y1, x2, y2 in boxes:
            self.assertLess(x1, x2)
            self.assertLess(y1, y2)
            self.assertGreaterEqual(x1, 0)
            self.assertGreaterEqual(y1, 0)
            self.assertLessEqual(x2, gray.shape[1])
            self.assertLessEqual(y2, gray.shape[0])
        for left, right in zip(boxes, boxes[1:]):
            self.assertLess(left[0], right[0])
            self.assertLess(left[2], right[2])
            # 允许 6% 的留白互相压住几个像素，但不能整块重叠
            self.assertLess(left[2] - right[0], 8)

    def test_count_is_clamped(self):
        gray = synthetic()
        mask = ocr._ink_mask(gray)
        self.assertEqual(len(ocr._cell_boxes(mask, 0)), 1)
        self.assertEqual(len(ocr._cell_boxes(mask, 99)), 8)

    def test_blank_image_falls_back(self):
        gray = np.zeros((40, 120), dtype=np.uint8)
        mask = ocr._ink_mask(gray)
        boxes = ocr._cell_boxes(mask, 4)
        self.assertEqual(len(boxes), 4)
        self.assertLess(boxes[0][0], boxes[-1][2])

    def test_ink_mask_handles_dark_text_on_light(self):
        gray = np.full((40, 120), 255, dtype=np.uint8)
        gray[10:30, 20:40] = 0
        mask = ocr._ink_mask(gray)
        self.assertGreater(int((mask > 0).sum()), 0)
        self.assertGreater(float(mask[20, 30]), 0)


if __name__ == "__main__":
    unittest.main(verbosity=1)
