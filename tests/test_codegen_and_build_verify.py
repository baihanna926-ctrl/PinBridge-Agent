"""模块 A6 & A7 (事务快照回滚、跨平台固件迁移生成与编译在环验证) 自动化单元测试。"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pinbridge.codegen import generate_firmware_from_migration_plan, verify_firmware_build
from pinbridge.eda.fixer import create_project_snapshot, restore_project_snapshot
from pinbridge.solver.pinmux_solver import MigrationPlan, PinAssignment


class TestMigrationFirmwareAndRollback(unittest.TestCase):
    def test_snapshot_and_lossless_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj = Path(tmp) / "Board"
            (proj / "sch").mkdir(parents=True)
            (proj / "pcb").mkdir(parents=True)
            sch_file = proj / "sch" / "p1.esch2"
            pcb_file = proj / "pcb" / "pcb1.epcb2"
            sch_file.write_text("ORIGINAL_SCH_DATA", encoding="utf-8")
            pcb_file.write_text("ORIGINAL_PCB_DATA", encoding="utf-8")

            snap = create_project_snapshot(proj, label="unit_test")
            # 模拟写回中途故障损坏磁盘工程
            sch_file.write_text("CORRUPTED", encoding="utf-8")
            pcb_file.unlink()

            restore_project_snapshot(proj, snap)
            self.assertEqual(sch_file.read_text(encoding="utf-8"), "ORIGINAL_SCH_DATA")
            self.assertEqual(pcb_file.read_text(encoding="utf-8"), "ORIGINAL_PCB_DATA")

    def test_generate_migrated_stm32f4_and_esp32s3_firmware_and_verify(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. 验证迁移至 STM32F407VET6 后生成的 HAL 固件通过编译/契约验证
            f4_plan = MigrationPlan(
                project_name="CtrlBoard",
                source_mcu="CH32V203C8T6",
                source_package="LQFP-48",
                target_mcu="STM32F407VET6",
                target_architecture="ARM-Cortex-M",
                target_package="LQFP-100",
                target_lcsc_part="C17343",
                solver_backend="exact_branch_and_bound",
                solve_time_ms=10.0,
                feasible=True,
                total_cost=2,
                same_side_fanout_ratio=0.8,
                assignments=[
                    PinAssignment("SPI1_CS", "Pin14(PA4)", "96", "PB9", "PB9", "N", "N", "GPIO", 0),
                    PinAssignment("I2C1_SCL", "Pin42(PB6)", "92", "PB6", "PB6", "N", "N", "I2C1_SCL", 0),
                    PinAssignment("BTN_MODE", "Pin10(PA0)", "26", "PA3", "PA3", "S", "SE", "GPIO", 0),
                ],
            )
            f4_dir = Path(tmp) / "fw_f4"
            res_f4 = generate_firmware_from_migration_plan(f4_plan, f4_dir)
            self.assertEqual(res_f4.target_platform, "stm32-hal")
            bv_f4 = verify_firmware_build(f4_dir)
            self.assertTrue(bv_f4.passed, f"F4 verify failed: {bv_f4.errors}")

            # 2. 验证迁移至 ESP32-S3 后生成的 ESP-IDF 固件通过编译/契约验证
            esp_plan = MigrationPlan(
                project_name="IoTBoard",
                source_mcu="STM32F103C8T6",
                source_package="LQFP-48",
                target_mcu="ESP32-S3-WROOM-1-N16R8",
                target_architecture="Xtensa-ESP32",
                target_package="WROOM-1-41P",
                target_lcsc_part="C2913202",
                solver_backend="exact_branch_and_bound",
                solve_time_ms=8.0,
                feasible=True,
                total_cost=0,
                same_side_fanout_ratio=1.0,
                assignments=[
                    PinAssignment("I2C1_SCL", "Pin42(PB6)", "7", "GPIO7", "GPIO7", "W", "W", "I2C1_SCL", 0, requires_level_shifter=True),
                    PinAssignment("I2C1_SDA", "Pin43(PB7)", "8", "GPIO15", "GPIO15", "W", "W", "I2C1_SDA", 0, requires_level_shifter=True),
                    PinAssignment("BTN_MODE", "Pin10(PA0)", "17", "GPIO9", "GPIO9", "S", "SE", "GPIO", 0),
                ],
            )
            esp_dir = Path(tmp) / "fw_esp"
            res_esp = generate_firmware_from_migration_plan(esp_plan, esp_dir)
            self.assertEqual(res_esp.target_platform, "esp-idf")
            bv_esp = verify_firmware_build(esp_dir)
            self.assertTrue(bv_esp.passed, f"ESP32-S3 verify failed: {bv_esp.errors}")

            # 3. 负向测试：故意破坏 C 代码引入未定义宏 -> 验证器必须精确捕获并判 FAIL
            c_file = f4_dir / "board_bringup.c"
            c_file.write_text(c_file.read_text(encoding="utf-8") + "\n/* bad */ int x = PIN_NON_EXISTENT_MACRO;\n", encoding="utf-8")
            bv_bad = verify_firmware_build(f4_dir)
            self.assertFalse(bv_bad.passed)
            self.assertTrue(any("PIN_NON_EXISTENT_MACRO" in e for e in bv_bad.errors))


if __name__ == "__main__":
    unittest.main()
