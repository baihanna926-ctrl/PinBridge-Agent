"""模块 A3 (芯片手册 Datasheet 动态规格抽取器) 自动化单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pinbridge.datasheet import (
    DatasheetExtractError,
    DeviceDatasheetSpec,
    extract_from_datasheet_file,
    infer_package_theta_ja,
    infer_quad_package_side,
)
from pinbridge.datasheet.pdf_reader import read_datasheet_document


SAMPLE_STM32_DATASHEET_MD = """
STM32F407VET6 Arm Cortex-M4 32-bit MCU
Package: LQFP-100
Operating voltage: 1.8 V to 3.6 V
Thermal resistance junction-to-ambient RthJA = 41 °C/W
Maximum junction temperature TJmax = 125 °C
Input high voltage VIH = 0.7 * VDD

--- Page 2 ---
Pin definitions (LQFP-100):
| 1  | PE2  | I/O | FT | TRACECLK, FSMC_A23 |
| 23 | PA0  | I/O | TT | WKUP, USART2_CTS, ADC123_IN0, TIM2_CH1 |
| 50 | VDD  | S   | -  | Power supply |
| 92 | PB6  | I/O | FT | I2C1_SCL, TIM4_CH1, USART1_TX |
| 93 | PB7  | I/O | FT | I2C1_SDA, TIM4_CH2, USART1_RX |
| 94 | BOOT0 | I  | -  | Boot memory selection |
"""

SAMPLE_ESP32S3_DATASHEET_TXT = """
ESP32-S3R8 Ultra-Low-Power Wi-Fi + BLE SoC
Package: QFN-56
Supply voltage: 3.0 V to 3.6 V
Thermal resistance θJA: 32 °C/W

Pin description:
3   EN          I    Chip enable, high active
27  GPIO0       I/O  Strapping pin, Boot mode select
36  GPIO35      I/O  SPID, Octal PSRAM internal bus
45  GPIO45      I/O  Strapping pin, VDD_SPI voltage select
"""


class TestDatasheetExtractor(unittest.TestCase):
    def test_extract_stm32_pinmux_ft_and_thermal(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ds_file = Path(tmp) / "STM32F407VET6.md"
            ds_file.write_text(SAMPLE_STM32_DATASHEET_MD, encoding="utf-8")

            spec = extract_from_datasheet_file(ds_file)
            self.assertEqual(spec.part_name, "STM32F407VET6")
            self.assertEqual(spec.role, "mcu")
            self.assertEqual(spec.architecture, "ARM-Cortex-M")
            self.assertEqual(spec.package, "LQFP-100")

            # 电气与热参数
            self.assertAlmostEqual(spec.electrical.vdd_min_v or 0.0, 1.8)
            self.assertAlmostEqual(spec.electrical.vdd_max_v or 0.0, 3.6)
            self.assertAlmostEqual(spec.electrical.theta_ja_c_per_w or 0.0, 41.0)
            self.assertAlmostEqual(spec.electrical.vih_vdd_ratio or 0.0, 0.7)

            # 引脚复用与 5V 容忍 (FT vs TT) 及四边封装方位
            by_num = {p.pin_number: p for p in spec.pins}
            self.assertTrue(by_num["92"].five_volt_tolerant)
            self.assertIn("I2C1_SCL", by_num["92"].functions)
            self.assertIn("USART1_TX", by_num["92"].functions)
            self.assertFalse(by_num["23"].five_volt_tolerant)
            self.assertTrue(by_num["94"].is_strapping)

            # JSON 序列化往返一致性
            reloaded = DeviceDatasheetSpec.from_dict(spec.to_dict())
            self.assertEqual(reloaded.part_name, spec.part_name)
            self.assertEqual(len(reloaded.pins), len(spec.pins))

    def test_extract_esp32s3_strapping_and_octal_psram(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ds_file = Path(tmp) / "ESP32-S3R8.txt"
            ds_file.write_text(SAMPLE_ESP32S3_DATASHEET_TXT, encoding="utf-8")

            spec = extract_from_datasheet_file(ds_file)
            self.assertEqual(spec.role, "mcu")
            self.assertEqual(spec.architecture, "Xtensa-ESP32")
            by_num = {p.pin_number: p for p in spec.pins}
            self.assertTrue(by_num["27"].is_strapping)
            self.assertTrue(by_num["45"].is_strapping)
            self.assertTrue(by_num["36"].is_reserved_flash_psram)

    def test_quad_package_side_and_theta_ja_helpers(self) -> None:
        self.assertEqual(infer_quad_package_side("1", 48, "LQFP-48"), "W")
        self.assertEqual(infer_quad_package_side("18", 48, "LQFP-48"), "S")
        self.assertEqual(infer_quad_package_side("30", 48, "LQFP-48"), "E")
        self.assertEqual(infer_quad_package_side("42", 48, "LQFP-48"), "N")
        self.assertEqual(infer_package_theta_ja("SOT-23-5"), 220.0)

    def test_key_excerpt_selector_and_missing_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ds_file = Path(tmp) / "multi.md"
            ds_file.write_text(SAMPLE_STM32_DATASHEET_MD, encoding="utf-8")
            doc = read_datasheet_document(ds_file)
            excerpt, pages = doc.select_key_excerpts(max_chars=4000)
            self.assertIn("Pin definitions", excerpt)
            self.assertGreaterEqual(len(pages), 1)

        with self.assertRaises(DatasheetExtractError):
            extract_from_datasheet_file("missing_datasheet_xyz.pdf")


if __name__ == "__main__":
    unittest.main()
