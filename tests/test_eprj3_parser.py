"""模块 A2 (.eprj3 全板拓扑与 PCB 空间方位解析器) 自动化单元测试。"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from pinbridge.eda import Eprj3ParseError, parse_eprj3_project


def _rec(head: dict, body: dict | None = None) -> str:
    if body is None:
        return f"{json.dumps(head, separators=(',', ':'))}|||"
    return f"{json.dumps(head, separators=(',', ':'))}||{json.dumps(body, separators=(',', ':'))}|"


class TestEprj3SpatialParser(unittest.TestCase):
    def _create_mini_eprj3(self, root: Path) -> Path:
        proj_dir = root / "MiniBoard"
        (proj_dir / "sch" / "Schematic1").mkdir(parents=True)
        (proj_dir / "pcb").mkdir(parents=True)

        eprj3_file = proj_dir / "MiniBoard.eprj3"
        eprj3_file.write_text(json.dumps({"name": "MiniBoard", "format": "folder"}), encoding="utf-8")

        # 构造包含 MCU (U1)、I2C 传感器 (U2)、旋转 270 度上拉电阻 (R1) 与显式 NC 的真实格式 .esch2
        esch_lines = [
            # MCU Symbol
            _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "SYMBOL", "uuid": "sym_mcu"}),
            _rec({"type": "PIN", "ticket": 2, "id": "p1"}, {"x": -100, "y": 20}),
            _rec({"type": "ATTR", "ticket": 3, "id": "a1"}, {"parentId": "p1", "key": "Pin Number", "value": "1"}),
            _rec({"type": "ATTR", "ticket": 4, "id": "a2"}, {"parentId": "p1", "key": "Pin Name", "value": "VDD"}),
            _rec({"type": "PIN", "ticket": 5, "id": "p2"}, {"x": 100, "y": 20}),
            _rec({"type": "ATTR", "ticket": 6, "id": "a3"}, {"parentId": "p2", "key": "Pin Number", "value": "2"}),
            _rec({"type": "ATTR", "ticket": 7, "id": "a4"}, {"parentId": "p2", "key": "Pin Name", "value": "PB6/I2C1_SCL"}),
            _rec({"type": "PIN", "ticket": 8, "id": "p3"}, {"x": 100, "y": 0}),
            _rec({"type": "ATTR", "ticket": 9, "id": "a5"}, {"parentId": "p3", "key": "Pin Number", "value": "3"}),
            _rec({"type": "ATTR", "ticket": 10, "id": "a6"}, {"parentId": "p3", "key": "Pin Name", "value": "PA0"}),
            # Sensor Symbol
            _rec({"type": "DOCHEAD", "ticket": 11}, {"docType": "SYMBOL", "uuid": "sym_sen"}),
            _rec({"type": "PIN", "ticket": 12, "id": "sp1"}, {"x": -20, "y": 0}),
            _rec({"type": "ATTR", "ticket": 13, "id": "sa1"}, {"parentId": "sp1", "key": "Pin Number", "value": "1"}),
            _rec({"type": "ATTR", "ticket": 14, "id": "sa2"}, {"parentId": "sp1", "key": "Pin Name", "value": "SCL"}),
            # Resistor Symbol
            _rec({"type": "DOCHEAD", "ticket": 15}, {"docType": "SYMBOL", "uuid": "sym_res"}),
            _rec({"type": "PIN", "ticket": 16, "id": "rp1"}, {"x": -20, "y": 0}),
            _rec({"type": "ATTR", "ticket": 17, "id": "ra1"}, {"parentId": "rp1", "key": "Pin Number", "value": "1"}),
            _rec({"type": "ATTR", "ticket": 18, "id": "ra2"}, {"parentId": "rp1", "key": "Pin Name", "value": "1"}),
            _rec({"type": "PIN", "ticket": 19, "id": "rp2"}, {"x": 20, "y": 0}),
            _rec({"type": "ATTR", "ticket": 20, "id": "ra3"}, {"parentId": "rp2", "key": "Pin Number", "value": "2"}),
            _rec({"type": "ATTR", "ticket": 21, "id": "ra4"}, {"parentId": "rp2", "key": "Pin Name", "value": "2"}),
            # Devices
            _rec({"type": "DOCHEAD", "ticket": 22}, {"docType": "DEVICE", "uuid": "dev_mcu"}),
            _rec(
                {"type": "META", "ticket": 23, "id": "META"},
                {
                    "title": "STM32F103C8T6",
                    "tags": ["单片机(MCU/MPU/SOC)"],
                    "attributes": {"Manufacturer Part": "STM32F103C8T6", "Supplier Part": "C8734", "Supplier Footprint": "LQFP-48"},
                },
            ),
            # Schematic Page
            _rec({"type": "DOCHEAD", "ticket": 30}, {"docType": "SCH_PAGE", "uuid": "page1"}),
            _rec({"type": "META", "ticket": 31, "id": "META"}, {"title": "P1"}),
            # Deleted ghost component (empty payload |||) should be ignored
            _rec({"type": "COMPONENT", "ticket": 32, "id": "deleted_ghost"}, None),
            # U1 at (500, 500) -> p1=(400,520), p2=(600,520), p3=(600,500)
            _rec({"type": "COMPONENT", "ticket": 33, "id": "comp_u1"}, {"x": 500, "y": 500, "rotation": 0, "isMirror": False}),
            _rec({"type": "ATTR", "ticket": 34, "id": "u1a1"}, {"parentId": "comp_u1", "key": "Designator", "value": "U1"}),
            _rec({"type": "ATTR", "ticket": 35, "id": "u1a2"}, {"parentId": "comp_u1", "key": "Symbol", "value": "sym_mcu"}),
            _rec({"type": "ATTR", "ticket": 36, "id": "u1a3"}, {"parentId": "comp_u1", "key": "Device", "value": "dev_mcu"}),
            # U2 at (800, 520) -> sp1=(780, 520)
            _rec({"type": "COMPONENT", "ticket": 37, "id": "comp_u2"}, {"x": 800, "y": 520, "rotation": 0, "isMirror": False}),
            _rec({"type": "ATTR", "ticket": 38, "id": "u2a1"}, {"parentId": "comp_u2", "key": "Designator", "value": "U2"}),
            _rec({"type": "ATTR", "ticket": 39, "id": "u2a2"}, {"parentId": "comp_u2", "key": "Symbol", "value": "sym_sen"}),
            _rec({"type": "ATTR", "ticket": 40, "id": "u2a3"}, {"parentId": "comp_u2", "key": "Manufacturer Part", "value": "TMP102"}),
            # R1 at (700, 540) rot=270 -> rp1=(-20,0)->(700,560), rp2=(20,0)->(700,520) (T-junction on wire 600..780, y=520!)
            _rec({"type": "COMPONENT", "ticket": 41, "id": "comp_r1"}, {"x": 700, "y": 540, "rotation": 270, "isMirror": False}),
            _rec({"type": "ATTR", "ticket": 42, "id": "r1a1"}, {"parentId": "comp_r1", "key": "Designator", "value": "R1"}),
            _rec({"type": "ATTR", "ticket": 43, "id": "r1a2"}, {"parentId": "comp_r1", "key": "Symbol", "value": "sym_res"}),
            _rec({"type": "ATTR", "ticket": 44, "id": "r1a3"}, {"parentId": "comp_r1", "key": "Value", "value": "4.7kΩ"}),
            # Wires: 3V3 on U1.p1 and R1.rp1; I2C1_SCL straight from (600,520) to (780,520) hitting R1.rp2 at (700,520)
            _rec({"type": "WIRE", "ticket": 50, "id": "w_vdd"}, {"zIndex": 1}),
            _rec({"type": "LINE", "ticket": 51, "id": "l_vdd"}, {"lineGroup": "w_vdd", "startX": 400, "startY": 520, "endX": 380, "endY": 520}),
            _rec({"type": "ATTR", "ticket": 52, "id": "a_vdd"}, {"parentId": "w_vdd", "key": "NET", "value": "3V3"}),
            _rec({"type": "WIRE", "ticket": 53, "id": "w_pu"}, {"zIndex": 2}),
            _rec({"type": "LINE", "ticket": 54, "id": "l_pu"}, {"lineGroup": "w_pu", "startX": 700, "startY": 560, "endX": 700, "endY": 580}),
            _rec({"type": "ATTR", "ticket": 55, "id": "a_pu"}, {"parentId": "w_pu", "key": "NET", "value": "3V3"}),
            _rec({"type": "WIRE", "ticket": 56, "id": "w_scl"}, {"zIndex": 3}),
            _rec({"type": "LINE", "ticket": 57, "id": "l_scl"}, {"lineGroup": "w_scl", "startX": 600, "startY": 520, "endX": 780, "endY": 520}),
            _rec({"type": "ATTR", "ticket": 58, "id": "a_scl"}, {"parentId": "w_scl", "key": "NET", "value": "I2C1_SCL"}),
            # Explicit NC on U1.p3
            _rec({"type": "ATTR", "ticket": 59, "id": "nc_p3"}, {"parentId": "comp_u1-p3", "key": "NO_CONNECT", "value": "yes"}),
        ]
        (proj_dir / "sch" / "Schematic1" / "p1.esch2").write_text("\n".join(esch_lines), encoding="utf-8")

        # 构造 .epcb2：4 层板，U1 在 (1000mil, 1000mil)，U2 在正东侧 (1787.4mil, 1000mil) -> 距离约 20.0mm，方位 'E'
        epcb_lines = [
            _rec({"type": "DOCHEAD", "ticket": 1}, {"docType": "PCB", "uuid": "pcb1"}),
            _rec({"type": "LAYER", "ticket": 2, "id": '["LAYER",1]'}, {"layerType": "TOP", "layerName": "Top Layer", "use": True}),
            _rec({"type": "LAYER", "ticket": 3, "id": '["LAYER",15]'}, {"layerType": "INNER", "layerName": "In1_GND", "use": True}),
            _rec({"type": "LAYER", "ticket": 4, "id": '["LAYER",16]'}, {"layerType": "INNER", "layerName": "In2_3V3", "use": True}),
            _rec({"type": "LAYER", "ticket": 5, "id": '["LAYER",2]'}, {"layerType": "BOTTOM", "layerName": "Bottom Layer", "use": True}),
            _rec({"type": "PAD_NET", "ticket": 6, "id": '["PAD_NET","pcb_u1","2","e2"]'}, {"padNet": "I2C1_SCL"}),
            _rec({"type": "COMPONENT", "ticket": 7, "id": "pcb_u1"}, {"layerId": 1, "x": 1000.0, "y": 1000.0, "angle": 0}),
            _rec({"type": "ATTR", "ticket": 8, "id": "pa1"}, {"parentId": "pcb_u1", "key": "Designator", "value": "U1"}),
            _rec({"type": "COMPONENT", "ticket": 9, "id": "pcb_u2"}, {"layerId": 1, "x": 1787.4016, "y": 1000.0, "angle": 90}),
            _rec({"type": "ATTR", "ticket": 10, "id": "pa2"}, {"parentId": "pcb_u2", "key": "Designator", "value": "U2"}),
        ]
        (proj_dir / "pcb" / "pcb1.epcb2").write_text("\n".join(epcb_lines), encoding="utf-8")
        return eprj3_file

    def test_parse_topology_t_junction_and_pcb_sector(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            eprj3_file = self._create_mini_eprj3(Path(tmp))
            sem = parse_eprj3_project(eprj3_file)

            self.assertEqual(sem.project_name, "MiniBoard")
            self.assertEqual(sem.primary_mcu, "U1")
            self.assertEqual(sem.mcu_part_name, "STM32F103C8T6")
            self.assertEqual(sem.total_components, 3)

            # 验证 4 层板与焊盘网络一致性
            self.assertIsNotNone(sem.pcb_summary)
            assert sem.pcb_summary is not None
            self.assertEqual(sem.pcb_summary.copper_layer_count, 4)
            self.assertEqual(sem.pcb_summary.pad_net_match_rate, 1.0)

            pin_by_num = {p.pin_number: p for p in sem.mcu_pins}
            self.assertEqual(pin_by_num["1"].role, "power")
            self.assertEqual(pin_by_num["3"].role, "explicit_nc")

            # 验证 T 型连线识别 R1 上拉 + U2 对端八向扇出方位 'E' (20.0mm)
            scl_pin = pin_by_num["2"]
            self.assertEqual(scl_pin.net, "I2C1_SCL")
            self.assertEqual(scl_pin.dominant_pcb_sector, "E")
            self.assertEqual(len(scl_pin.passives), 1)
            self.assertEqual(scl_pin.passives[0].kind, "pull_up")
            self.assertEqual(scl_pin.passives[0].other_net, "3V3")
            self.assertEqual(scl_pin.peers[0].pcb_sector, "E")
            self.assertAlmostEqual(scl_pin.peers[0].pcb_distance_mm or 0.0, 20.0, places=1)

    def test_invalid_path_raises_clean_error(self) -> None:
        with self.assertRaises(Eprj3ParseError):
            parse_eprj3_project("non_existent_folder_xyz/missing.eprj3")


if __name__ == "__main__":
    unittest.main()
