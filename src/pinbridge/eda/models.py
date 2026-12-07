"""嵌入式全板语义网表与 PCB 空间扇出图谱核心数据模型。"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class PinInstance:
    """元件单个引脚的几何与电气连接实例。"""

    pin_id: str
    number: str
    name: str
    x: float
    y: float
    net: str = ""
    no_connect: bool = False


@dataclass
class PcbPlacementInfo:
    """元件在 .epcb2 版图中的物理布局坐标与相对于主控的空间扇出方位。"""

    pcb_name: str
    side: str  # TopLayer | BottomLayer | Other
    x_mm: float
    y_mm: float
    angle_deg: float
    distance_to_mcu_mm: float | None = None
    sector_from_mcu: str = ""  # E | NE | N | NW | W | SW | S | SE | COINCIDENT


@dataclass
class PcbBoardSummary:
    """工程内 PCB 版图 (.epcb2) 的层叠、放置统计与网表同步核验摘要。"""

    pcb_files: list[str] = field(default_factory=list)
    copper_layer_count: int = 0
    copper_layers: list[str] = field(default_factory=list)
    placed_component_count: int = 0
    pad_net_checked: int = 0
    pad_net_matched: int = 0
    pad_net_match_rate: float = 1.0


@dataclass
class ComponentInfo:
    """原理图与 PCB 联合映射的单个元件实体。"""

    primitive_id: str
    sheet_name: str
    designator: str
    part_name: str
    manufacturer: str
    lcsc_part: str
    part_class: str  # Basic Part / Extended Part
    package: str
    value: str
    supply_voltage: str
    datasheet: str
    category_tags: list[str] = field(default_factory=list)
    x: float = 0.0
    y: float = 0.0
    rotation: float = 0.0
    mirror: bool = False
    pins: dict[str, PinInstance] = field(default_factory=dict)  # key = pin_number
    pcb_placement: PcbPlacementInfo | None = None


@dataclass
class PeerPinRef:
    """同一网络上连接的其他器件引脚引用（含供电轨与 PCB 扇出方位）。"""

    designator: str
    part_name: str
    pin_number: str
    pin_name: str
    sheet_name: str
    supply_rails: list[str] = field(default_factory=list)
    pcb_sector: str = ""
    pcb_distance_mm: float | None = None


@dataclass
class PullElement:
    """网络上挂载的上拉/下拉/串联无源器件语义识别结果。"""

    designator: str
    kind: str  # pull_up | pull_down | series_resistor | decoupling_or_filter_cap
    value: str
    other_net: str


@dataclass
class McuPinSummary:
    """以 MCU 引脚为中心的连接拓扑与空间扇出摘要（供规则审查与 CP-SAT 引脚重映射求解）。"""

    pin_number: str
    pin_name: str
    role: str  # power | gnd | connected_io | explicit_nc | floating
    net: str
    x: float
    y: float
    dominant_pcb_sector: str = ""
    peers: list[PeerPinRef] = field(default_factory=list)
    passives: list[PullElement] = field(default_factory=list)


@dataclass
class SemanticProject:
    """整个 .eprj3 工程的全板语义拓扑与 PCB 空间视图。"""

    project_name: str
    eprj3_path: str
    sheets: list[str]
    total_components: int
    total_nets: int
    power_rails: list[str]
    ground_nets: list[str]
    mcu_candidates: list[str]
    primary_mcu: str | None
    mcu_part_name: str
    mcu_package: str
    mcu_lcsc_part: str
    pcb_summary: PcbBoardSummary | None = None
    mcu_pcb_placement: PcbPlacementInfo | None = None
    mcu_pins: list[McuPinSummary] = field(default_factory=list)
    components: dict[str, ComponentInfo] = field(default_factory=dict)  # key = designator
    nets: dict[str, list[tuple[str, str, str]]] = field(default_factory=dict)  # net -> [(ref, pin_num, pin_name)]
    netlist_cross_check: dict[str, Any] | None = None

    def to_compact_dict(self, include_all_components: bool = False) -> dict[str, Any]:
        """生成精简无噪音的全息工程 JSON（保留主控拓扑、PCB 空间扇出方位与关键 IC 信息）。"""
        data: dict[str, Any] = {
            "project_name": self.project_name,
            "eprj3_path": self.eprj3_path,
            "sheets": self.sheets,
            "summary": {
                "total_components": self.total_components,
                "total_nets": self.total_nets,
                "power_rails": self.power_rails,
                "ground_nets": self.ground_nets,
                "mcu_candidates": self.mcu_candidates,
            },
            "pcb": asdict(self.pcb_summary) if self.pcb_summary else None,
            "mcu": {
                "designator": self.primary_mcu,
                "part_name": self.mcu_part_name,
                "package": self.mcu_package,
                "lcsc_part": self.mcu_lcsc_part,
                "pcb_placement": asdict(self.mcu_pcb_placement) if self.mcu_pcb_placement else None,
                "pin_count": len(self.mcu_pins),
                "pins": [asdict(p) for p in self.mcu_pins],
            },
        }
        if self.netlist_cross_check is not None:
            data["netlist_cross_check"] = self.netlist_cross_check
        if include_all_components:
            data["components"] = {k: asdict(v) for k, v in self.components.items()}
        else:
            key_ics = {}
            for ref, comp in sorted(self.components.items()):
                if ref.startswith(("U", "IC", "Y", "X", "USB", "J", "H", "P", "SW", "F", "Q")):
                    key_ics[ref] = {
                        "part_name": comp.part_name,
                        "lcsc_part": comp.lcsc_part,
                        "part_class": comp.part_class,
                        "package": comp.package,
                        "value": comp.value,
                        "supply_voltage": comp.supply_voltage,
                        "sheet": comp.sheet_name,
                        "pcb": asdict(comp.pcb_placement) if comp.pcb_placement else None,
                    }
            data["key_devices"] = key_ics
        return data
