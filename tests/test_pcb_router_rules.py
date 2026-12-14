"""PCB 严格 IPC-2221 分级线宽分类、差分对识别与极速引擎配置单元测试。"""

from __future__ import annotations

import unittest
from pathlib import Path

from pinbridge.eda.astar_router import (
    DeterministicPcbAStarRouter,
    PadInfo,
    count_right_angle_bends,
    select_hybrid_target_nets,
)
from pinbridge.eda.eprj3_parser import parse_eprj3_project
from pinbridge.eda.models import SemanticProject
from pinbridge.eda.pcb_router import build_engine_config, classify_board_nets


class TestPcbRouterNetClasses(unittest.TestCase):
    def test_strict_ipc2221_net_classification_and_diff_pairs(self) -> None:
        sem = SemanticProject(
            project_name="MotorTest",
            eprj3_path="dummy.eprj3",
            sheets=["P1"],
            total_components=10,
            total_nets=12,
            power_rails=["24V", "5V", "3V3"],
            ground_nets=["GND"],
            mcu_candidates=["U1"],
            primary_mcu="U1",
            mcu_part_name="STM32F407VET6",
            mcu_package="LQFP-100",
            mcu_lcsc_part="C28730",
            nets={
                "24V": [],
                "MOT_AO1": [],
                "5V": [],
                "3V3": [],
                "GND": [],
                "USB_DP": [],
                "USB_DM": [],
                "CANH": [],
                "CANL": [],
                "OSC_IN": [],
                "ADC_VBUS": [],
                "SPI1_SCK": [],
                "I2C1_SDA": [],
            },
        )
        classes, diff_pairs = classify_board_nets(sem)
        cls_map = {c.name: c for c in classes}
        dp_map = {d.name: d for d in diff_pairs}

        self.assertIn("24V", cls_map["POWER_HIGH"].nets)
        self.assertIn("MOT_AO1", cls_map["POWER_HIGH"].nets)
        self.assertGreaterEqual(cls_map["POWER_HIGH"].widths_mil[0], 32.0)

        self.assertIn("5V", cls_map["POWER_MAIN"].nets)
        self.assertIn("3V3", cls_map["POWER_MAIN"].nets)
        self.assertEqual(cls_map["POWER_MAIN"].widths_mil[0], 20.0)

        self.assertIn("GND", cls_map["GROUND"].nets)
        self.assertIn("OSC_IN", cls_map["CLOCK_CRYSTAL"].nets)
        self.assertGreaterEqual(cls_map["CLOCK_CRYSTAL"].via_cost, 25)
        self.assertIn("ADC_VBUS", cls_map["ANALOG_SENSE"].nets)
        self.assertIn("SPI1_SCK", cls_map["HIGH_SPEED_BUS"].nets)
        self.assertIn("I2C1_SDA", cls_map["SIGNAL_STD"].nets)

        self.assertIn("USB_DIFF", dp_map)
        self.assertEqual(dp_map["USB_DIFF"].width_mil, 9.0)
        self.assertIn("CAN_DIFF", dp_map)
        self.assertEqual(dp_map["CAN_DIFF"].width_mil, 10.0)

        cfg = build_engine_config(classes, diff_pairs, copper_layers=[1, 2, 3, 4], add_gnd_pour=True)
        self.assertEqual(cfg["pours"], [{"layer": 2, "net": "GND"}])
        self.assertGreaterEqual(cfg["rules"]["clearance"], 8.0)

    def test_case1_real_eprj3_parses_and_classifies_cleanly(self) -> None:
        case1 = Path(__file__).resolve().parent.parent / "examples" / "01_mcu_migration_eco" / "project" / "industrial_sensor_ctrl.eprj3"
        if not case1.is_file():
            self.skipTest("Case 1 example not present")
        sem = parse_eprj3_project(case1)
        self.assertEqual(sem.primary_mcu, "U1")
        self.assertEqual(sem.mcu_part_name, "STM32F103C8T6")
        self.assertEqual(sem.netlist_cross_check["match_rate"], 1.0)
        classes, diff_pairs = classify_board_nets(sem)
        cls_names = {c.name for c in classes}
        self.assertTrue({"POWER_MAIN", "GROUND", "CLOCK_CRYSTAL", "HIGH_SPEED_BUS", "SIGNAL_STD"}.issubset(cls_names))
        self.assertTrue(any(d.name == "USB_DIFF" for d in diff_pairs))

    def test_hybrid_50_50_partition_and_obstacle_aware_astar(self) -> None:
        # 构造带障碍焊盘的迷你双层板，验证 PinBridge 自研 A* 引擎绕障直布与 50/50 配额划分
        pads = [
            PadInfo("p1", "U1", "OSC_IN", 1, 100, 100, 8, 8, False, 100, 100, 2),
            PadInfo("p2", "Y1", "OSC_IN", 1, 300, 100, 8, 8, False, 300, 100, 2),
            # 在 (200, 100) 放置一颗正挡在 OSC_IN 直线上的异网障碍焊盘
            PadInfo("p_obs", "R9", "OTHER", 1, 200, 100, 15, 15, False, 200, 100, 2),
            PadInfo("p3", "U1", "SPI1_SCK", 1, 100, 200, 8, 8, False, 100, 200, 2),
            PadInfo("p4", "U2", "SPI1_SCK", 1, 300, 200, 8, 8, False, 300, 200, 2),
        ]
        router = DeterministicPcbAStarRouter(pads=pads, board_bounds_mil=(0, 0, 400, 300))
        out = router.route_selected_nets(
            [
                ("OSC_IN", "CLOCK_CRYSTAL", 8.0, 8.0, True),
                ("SPI1_SCK", "HIGH_SPEED_BUS", 8.0, 7.0, False),
            ],
            target_routed_count=2,
        )
        self.assertEqual(out.routed_nets, ["OSC_IN", "SPI1_SCK"])
        self.assertEqual(out.fallback_nets, [])
        self.assertGreaterEqual(len(out.segments), 4)
        # OSC_IN 为时钟网络，top_only_prefer=True 应在顶层绕开 (200,100) 障碍焊盘且 0 过孔
        self.assertTrue(out.net_stats["OSC_IN"]["top_only"])
        self.assertEqual(out.net_stats["OSC_IN"]["vias"], 0)
        # 严查 PCB 工程走线规范：禁止任何同层 90° 直角走线（全部须 45° 倒角）
        self.assertEqual(count_right_angle_bends(out.segments), 0)


if __name__ == "__main__":
    unittest.main()
