"""模块 A4 (跨芯片手册电气与热安全裕量定量审查引擎) 自动化单元测试。"""

from __future__ import annotations

import unittest

from pinbridge.datasheet.models import DeviceDatasheetSpec, PinCapability, ThermalElectricalSpec
from pinbridge.eda.models import ComponentInfo, McuPinSummary, PeerPinRef, PinInstance, PullElement, SemanticProject
from pinbridge.rules.engine import infer_rail_voltage, run_cross_datasheet_rules


class TestCrossDatasheetAudit(unittest.TestCase):
    def test_infer_rail_voltage_variants(self) -> None:
        self.assertEqual(infer_rail_voltage("3V3"), 3.3)
        self.assertEqual(infer_rail_voltage("5V"), 5.0)
        self.assertEqual(infer_rail_voltage("VBUS"), 5.0)
        self.assertEqual(infer_rail_voltage("1V8"), 1.8)
        self.assertEqual(infer_rail_voltage("+12V"), 12.0)
        self.assertEqual(infer_rail_voltage("GND"), 0.0)

    def test_thermal_derating_and_supply_overvoltage_and_vih_deficit(self) -> None:
        # 构造一个含 3 大经典硬件坑的跨手册板级拓扑：
        # 1) U_LDO (ME6211 SOT-23-5, 5V->3V3, 500mA, θJA=220°C/W): 满载结温 212°C > 150°C 热降额预警
        # 2) U_SEN (LSM6DS3, max 3.6V): 供电脚误接 5V -> CRITICAL 烧片报警
        # 3) U_MCU (ESP32-S3, 3.3V 非 5V 容忍):
        #    - GPIO45 外接上拉 -> CRITICAL Strapping 陷阱
        #    - GPIO35 连接外设 -> ERROR Octal PSRAM 冲突
        #    - GPIO4 (I2C_SCL) 无上拉且直连 5V 器件 U_DRV (VIH=3.5V) -> ERROR 缺失上拉 + ERROR 跨压 VIH 欠压 (-0.2V)
        #    - GPIO5 上拉到 5V -> CRITICAL 5V 过压倒灌
        #    - EN 无上拉 -> CRITICAL 复位缺失上拉
        u_ldo = ComponentInfo(
            primitive_id="c_ldo", sheet_name="P1", designator="U5", part_name="ME6211C33M5G-N",
            manufacturer="MICRONE", lcsc_part="C82942", part_class="Extended Part", package="SOT-23-5",
            value="ME6211", supply_voltage="6V", datasheet="",
            pins={
                "1": PinInstance("c_ldo-1", "1", "VIN", 0, 0, net="5V"),
                "2": PinInstance("c_ldo-2", "2", "GND", 0, 0, net="GND"),
                "5": PinInstance("c_ldo-5", "5", "VOUT", 0, 0, net="3V3"),
            },
        )
        u_sen = ComponentInfo(
            primitive_id="c_sen", sheet_name="P1", designator="U4", part_name="LSM6DS3TR-C",
            manufacturer="ST", lcsc_part="C967633", part_class="Extended Part", package="LGA-14",
            value="LSM6DS3", supply_voltage="1.71~3.6V", datasheet="",
            pins={
                "5": PinInstance("c_sen-5", "5", "VDDIO", 0, 0, net="5V"),  # 故意误接 5V！
                "6": PinInstance("c_sen-6", "6", "GND", 0, 0, net="GND"),
            },
        )
        u_drv = ComponentInfo(
            primitive_id="c_drv", sheet_name="P1", designator="U2", part_name="HT16K33A",
            manufacturer="HOLTEK", lcsc_part="C5444738", part_class="Extended Part", package="SSOP-28",
            value="HT16K33A", supply_voltage="5V", datasheet="",
            pins={
                "28": PinInstance("c_drv-28", "28", "VDD", 0, 0, net="5V"),
                "26": PinInstance("c_drv-26", "26", "SCL", 0, 0, net="I2C_SCL"),
            },
        )
        u_uart = ComponentInfo(
            primitive_id="c_u", sheet_name="P1", designator="U6", part_name="CH340N",
            manufacturer="WCH", lcsc_part="C2977777", part_class="Basic Part", package="SOP-8",
            value="CH340N", supply_voltage="3.3V", datasheet="",
            pins={"2": PinInstance("c_u-2", "2", "TXD", 0, 0, net="UART0_TX")},
        )

        mcu_pins = [
            McuPinSummary("3", "EN", "connected_io", "MCU_EN", 0, 0, peers=[], passives=[]),
            McuPinSummary(
                "4", "GPIO4", "connected_io", "I2C_SCL", 0, 0,
                peers=[PeerPinRef("U2", "HT16K33A", "26", "SCL", "P1", supply_rails=["5V"])],
                passives=[],
            ),
            McuPinSummary(
                "5", "GPIO5", "connected_io", "SIG_5V", 0, 0,
                peers=[],
                passives=[PullElement("R10", "pull_up", "10kΩ", "5V")],
            ),
            McuPinSummary(
                "36", "GPIO35", "connected_io", "LED_CTRL", 0, 0,
                peers=[], passives=[],
            ),
            McuPinSummary(
                "45", "GPIO45", "connected_io", "STRAP_NET", 0, 0,
                peers=[],
                passives=[PullElement("R11", "pull_up", "10kΩ", "3V3")],
            ),
            McuPinSummary(
                "43", "U0TXD/GPIO43", "connected_io", "UART0_TX", 0, 0,
                peers=[PeerPinRef("U6", "CH340N", "2", "TXD", "P1", supply_rails=["3V3"])],
                passives=[],
            ),
        ]

        sem = SemanticProject(
            project_name="FaultyAuditBoard",
            eprj3_path="dummy.eprj3",
            sheets=["P1"],
            total_components=5,
            total_nets=8,
            power_rails=["3V3", "5V"],
            ground_nets=["GND"],
            mcu_candidates=["U1"],
            primary_mcu="U1",
            mcu_part_name="ESP32-S3-WROOM-1-N16R8",
            mcu_package="Module",
            mcu_lcsc_part="C2913202",
            mcu_pins=mcu_pins,
            components={"U5": u_ldo, "U4": u_sen, "U2": u_drv, "U6": u_uart},
        )

        specs = {
            "ME6211C33M5G-N": DeviceDatasheetSpec(
                part_name="ME6211C33M5G-N", role="power_regulator", package="SOT-23-5",
                electrical=ThermalElectricalSpec(
                    vdd_max_v=6.0, vout_v=3.3, max_output_current_ma=500.0,
                    dropout_mv=120.0, theta_ja_c_per_w=220.0, tj_max_c=150.0,
                ),
            ),
            "LSM6DS3TR-C": DeviceDatasheetSpec(
                part_name="LSM6DS3TR-C", role="sensor", package="LGA-14",
                electrical=ThermalElectricalSpec(vdd_min_v=1.71, vdd_max_v=3.6),
            ),
            "HT16K33A": DeviceDatasheetSpec(
                part_name="HT16K33A", role="driver", package="SSOP-28",
                electrical=ThermalElectricalSpec(vdd_min_v=4.5, vdd_max_v=5.5, vih_vdd_ratio=0.7),
            ),
            "ESP32-S3-WROOM-1-N16R8": DeviceDatasheetSpec(
                part_name="ESP32-S3-WROOM-1-N16R8", role="mcu", architecture="Xtensa-ESP32",
                electrical=ThermalElectricalSpec(vdd_min_v=3.0, vdd_max_v=3.6, vdd_nominal_v=3.3, abs_max_io_v=3.6),
                pins=[PinCapability("5", "GPIO5", "GPIO5", five_volt_tolerant=False)],
            ),
        }

        _, findings, thermals = run_cross_datasheet_rules(sem, specs)
        rule_ids = {f.rule_id for f in findings}

        # 精确验证热降额定量公式：ΔV=1.7V, θJA=220, Tj_max=150 -> Tj_safe=125 -> (125-25)/(1.7*220) = 267.4mA
        self.assertEqual(len(thermals), 1)
        self.assertAlmostEqual(thermals[0].safe_current_25c_ma, 267.4, places=1)
        self.assertAlmostEqual(thermals[0].tj_at_rated_25c_c or 0.0, 212.0, places=1)

        # 8 项预埋跨手册与嵌入式硬伤 100% 全部检出！
        for expected_rule in (
            "R009_THERMAL_DERATING_MARGIN",
            "R012_IC_SUPPLY_OVER_VOLTAGE",
            "R005_5V_OVER_VOLTAGE_HAZARD",
            "R011_CROSS_DOMAIN_VIH_DEFICIT",
            "R006_I2C_MISSING_PULLUP",
            "R002_STRAPPING_PULLUP_TRAP",
            "R003_FLASH_PSRAM_PIN_CLASH",
            "R004_RESET_MISSING_RC",
            "R007_UART_TX_RX_NOT_CROSSED",
        ):
            self.assertIn(expected_rule, rule_ids, f"Missing expected rule {expected_rule}, got {rule_ids}")


if __name__ == "__main__":
    unittest.main()
