# -*- coding: utf-8 -*-
"""图片学习资料校验与 OCR 提取单元测试。"""
from __future__ import annotations

import os
import tempfile
import unittest
from unittest import mock

from PIL import Image

import materials


class MaterialsImageUploadTests(unittest.TestCase):
    def test_validate_image_extensions(self) -> None:
        for ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
            self.assertEqual(materials.validate_filename(f"slide{ext}"), ext)
            self.assertTrue(materials.mime_for(f"slide{ext}").startswith("image/"))

        with self.assertRaises(ValueError):
            materials.validate_filename("legacy.ppt")
        with self.assertRaises(ValueError):
            materials.validate_filename("archive.zip")

    def test_extract_image_uses_local_ocr(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = os.path.join(tmpdir, "board.png")
            Image.new("RGB", (64, 32), color=(255, 255, 255)).save(img_path)

            with mock.patch.object(
                materials,
                "_ocr_image_local",
                return_value="动态规划状态转移方程 dp[i] = dp[i-1] + dp[i-2]",
            ) as mock_local:
                text = materials.extract_text(img_path, "board.png")

            mock_local.assert_called_once()
            self.assertIn("动态规划状态转移方程", text)

    def test_extract_image_falls_back_to_model_ocr(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = os.path.join(tmpdir, "formula.jpg")
            Image.new("RGB", (64, 32), color=(255, 255, 255)).save(img_path)

            with (
                mock.patch.object(materials, "_ocr_image_local", return_value=""),
                mock.patch.object(
                    materials,
                    "_ocr_image_model",
                    return_value="E = mc^2",
                ) as mock_model,
            ):
                text = materials.extract_text(
                    img_path,
                    "formula.jpg",
                    ocr_config={"base_url": "https://example.com/v1", "model": "gpt-4o-mini"},
                )

            mock_model.assert_called_once()
            self.assertEqual(text, "E = mc^2")

    def test_extract_image_rejects_empty_ocr(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            img_path = os.path.join(tmpdir, "blank.webp")
            Image.new("RGB", (32, 32), color=(255, 255, 255)).save(img_path)

            with mock.patch.object(materials, "_ocr_image_local", return_value=""):
                with self.assertRaises(ValueError):
                    materials.extract_text(img_path, "blank.webp")


if __name__ == "__main__":
    unittest.main()
