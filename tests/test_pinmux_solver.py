"""模块 A5 (非 Pin-to-Pin 引脚约束求解器与外围阻容重算引擎) 自动化单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pinbridge.datasheet.models import DeviceDatasheetSpec, PinCapability
from pinbridge.solver import (
    recalc_crystal_load_caps,
    recalc_i2c_pullup,
    recalc_rc_lowpass,
    recalc_voltage_divider,
    solve_mcu_migration,
)
from pinbridge.solver.pinmux_solver import (
    SignalRequirement,
    _build_candidate_domains,
    _solve_exact_branch_and_bound,
)
from pinbridge.solver.target_catalog import get_builtin_target_spec


class TestPinmuxSolverAndPassives(unittest.TestCase):
    def test_passive_recalculations_precision(self) -> None:
        # 1. 晶振匹配电容: CL=12pF, Cstray=4pF -> 2*(12-4)=16pF -> 选用标准 15pF (C1548)
        xtal = recalc_crystal_load_caps(crystal_cl_pf=12.0, stray_cap_pf=4.0)
        self.assertEqual(xtal.metrics["selected_pf"], 15.0)
        self.assertEqual(xtal.lcsc_part, "C1548")

        # 2. I2C 400kHz 上拉核算: tr <= 300ns
        i2c = recalc_i2c_pullup(vdd_v=3.3, bus_cap_pf=50.0, speed_khz=400)
        self.assertLessEqual(i2c.metrics["est_rise_time_ns"], 300.0)
        self.assertIn(i2c.recommended_value, ("4.7kΩ", "2.2kΩ"))

        # 3. 12V -> 3.0V ADC 分压 E24 寻优误差 < 1%
        div = recalc_voltage_divider(vin_max_v=12.0, vout_target_v=3.0)
        self.assertLess(div.metrics["error_percent"], 1.0)
        self.assertAlmostEqual(div.metrics["actual_vout_v"], 3.0, delta=0.05)

        # 4. RC 低通滤波 1kHz
        rc = recalc_rc_lowpass(cutoff_hz=1000.0, preferred_cap_nf=100.0)
        self.assertAlmostEqual(rc.metrics["actual_cutoff_hz"], 1000.0, delta=100.0)

    def test_dual_i2c_same_instance_and_fanout_optimization(self) -> None:
        target = get_builtin_target_spec("STM32F407VET6")
        assert target is not None

        reqs = [
            SignalRequirement("I2C1_SCL", "42", "PB6", "I2C_SCL", bus_group="I2C:1", requires_5v_tolerant=True, preferred_pcb_sector="N"),
            SignalRequirement("I2C1_SDA", "43", "PB7", "I2C_SDA", bus_group="I2C:1", requires_5v_tolerant=True, preferred_pcb_sector="N"),
            SignalRequirement("I2C2_SCL", "21", "PB10", "I2C_SCL", bus_group="I2C:2", requires_5v_tolerant=True, preferred_pcb_sector="S"),
            SignalRequirement("I2C2_SDA", "22", "PB11", "I2C_SDA", bus_group="I2C:2", requires_5v_tolerant=True, preferred_pcb_sector="S"),
            SignalRequirement("SPI1_SCK", "15", "PA5", "SPI_SCK", bus_group="SPI:1", preferred_pcb_sector="S"),
            SignalRequirement("SPI1_MISO", "16", "PA6", "SPI_MISO", bus_group="SPI:1", preferred_pcb_sector="S"),
            SignalRequirement("SPI1_MOSI", "17", "PA7", "SPI_MOSI", bus_group="SPI:1", preferred_pcb_sector="S"),
        ]

        domains, dom_conflicts = _build_candidate_domains(reqs, target)
        self.assertEqual(dom_conflicts, [])
        sol, cost, solve_conflicts = _solve_exact_branch_and_bound(reqs, domains)
        self.assertIsNotNone(sol)
        self.assertEqual(solve_conflicts, [])
        assert sol is not None

        # 验证所有信号占用唯一引脚、同组 I2C 同外设实例、异组 I2C 异实例
        pins_used = [sol[r.net_name][0].pin_number for r in reqs]
        self.assertEqual(len(pins_used), len(set(pins_used)))
        self.assertEqual(sol["I2C1_SCL"][1], sol["I2C1_SDA"][1])
        self.assertEqual(sol["I2C2_SCL"][1], sol["I2C2_SDA"][1])
        self.assertNotEqual(sol["I2C1_SCL"][1], sol["I2C2_SCL"][1])

        # 验证 I2C1 (北侧 N) 匹配到北侧引脚 (PB6/PB7 或 PB8/PB9 均在 LQFP-100 N 侧), I2C2 (南侧 S) 匹配到南侧 (PB10/PB11 在 S 侧) -> 总代价 0！
        self.assertEqual(sol["I2C1_SCL"][0].package_side, "N")
        self.assertEqual(sol["I2C2_SCL"][0].package_side, "S")
        self.assertEqual(cost, 0)

    def test_unsat_conflict_diagnosis_when_hardware_insufficient(self) -> None:
        # 构造一颗仅有 1 路 I2C 的微型目标芯片，请求 2 路独立 I2C -> 必须优雅输出 UNSAT 诊断而非崩溃
        tiny_mcu = DeviceDatasheetSpec(
            part_name="TINY-MCU-8P", role="mcu", architecture="Test", package="SOP-8", pin_count=8,
            pins=[
                PinCapability("1", "PA0", "PA0", "W", False, False, functions=["I2C1_SCL", "GPIO"]),
                PinCapability("2", "PA1", "PA1", "W", False, False, functions=["I2C1_SDA", "GPIO"]),
            ],
        )
        reqs = [
            SignalRequirement("I2C1_SCL", "1", "PB6", "I2C_SCL", bus_group="I2C:1"),
            SignalRequirement("I2C1_SDA", "2", "PB7", "I2C_SDA", bus_group="I2C:1"),
            SignalRequirement("I2C2_SCL", "3", "PB10", "I2C_SCL", bus_group="I2C:2"),
            SignalRequirement("I2C2_SDA", "4", "PB11", "I2C_SDA", bus_group="I2C:2"),
        ]
        domains, dom_conflicts = _build_candidate_domains(reqs, tiny_mcu)
        self.assertEqual(dom_conflicts, [])
        sol, _, conflicts = _solve_exact_branch_and_bound(reqs, domains)
        self.assertIsNone(sol)
        self.assertGreaterEqual(len(conflicts), 1)
        self.assertIn("无解", conflicts[0].reason)


if __name__ == "__main__":
    unittest.main()
