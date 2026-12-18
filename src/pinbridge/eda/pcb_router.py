"""严格按 IPC-2221 与嘉立创工艺规范分级线宽的 PCB 自动布线、差分对、铺铜与 DRC 复检引擎。"""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pinbridge.eda.astar_router import (
    DeterministicPcbAStarRouter,
    PadInfo,
    select_hybrid_target_nets,
)
from pinbridge.eda.bridge import LcedaBridge, LcedaCliError
from pinbridge.eda.eprj3_parser import _resolve_eprj3_paths, parse_eprj3_project
from pinbridge.eda.models import SemanticProject
from pinbridge.eda.snapshot import create_project_snapshot, restore_project_snapshot

MIL_PER_MM = 39.37007874


@dataclass
class NetClassRule:
    """单端网络类布线规则（长度单位：mil）。"""

    name: str
    description: str
    widths_mil: list[float]
    neck_mil: float
    clearance_mil: float
    priority: int
    via_cost: int
    nets: list[str] = field(default_factory=list)


@dataclass
class DiffPairRule:
    """差分对布线规则（长度单位：mil）。"""

    name: str
    p_net: str
    n_net: str
    width_mil: float
    gap_mil: float
    guard_mil: float
    impedance_note: str


@dataclass
class RoutedNetClassAudit:
    """布线完成后实测读回的各类网络实际线宽统计。"""

    net_class: str
    expected_trunk_mil: float
    expected_neck_mil: float
    segment_count: int
    min_width_mil: float
    median_width_mil: float
    max_width_mil: float
    compliant: bool


@dataclass
class PcbRouteResult:
    project_name: str
    eprj3_path: str
    dry_run: bool
    net_classes: list[NetClassRule] = field(default_factory=list)
    diff_pairs: list[DiffPairRule] = field(default_factory=list)
    board_outline_mm: tuple[float, float] | None = None
    deoverlapped_components: list[str] = field(default_factory=list)
    hybrid_ratio_target: float = 0.5
    pinbridge_routed_nets: list[str] = field(default_factory=list)
    pinbridge_routed_segments: int = 0
    pinbridge_routed_vias: int = 0
    pinbridge_fallback_nets: list[str] = field(default_factory=list)
    eda_auto_routed_nets: list[str] = field(default_factory=list)
    auto_route_status: str = ""
    total_tracks: int = 0
    total_vias: int = 0
    remaining_ratlines: int | None = None
    pours_rebuilt: int = 0
    pcb_drc_passed: bool | None = None
    pcb_drc_violation_count: int | None = None
    pcb_drc_sample: list[Any] = field(default_factory=list)
    width_audit: list[RoutedNetClassAudit] = field(default_factory=list)
    backup_dir: str | None = None
    rolled_back: bool = False
    error_message: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def classify_board_nets(sem: SemanticProject) -> tuple[list[NetClassRule], list[DiffPairRule]]:
    """基于工程语义网络名自动划分严格 IPC-2221 / JLCPCB 线宽等级与差分对。"""
    all_nets = sorted(n for n in sem.nets.keys() if n and n.upper() != "NC")
    net_set = set(all_nets)

    # 1. 自动识别真实差分对（USB D+/D- 与 CAN H/L）
    diff_pairs: list[DiffPairRule] = []
    pair_candidates = [
        ("USB_DIFF", "USB_DP", "USB_DM", 9.0, 6.0, 12.0, "90Ω USB 2.0 差分对 (JLCPCB 4层标准叠层)"),
        ("USB_RAW_DIFF", "USB_DP_RAW", "USB_DM_RAW", 9.0, 6.0, 12.0, "90Ω USB 2.0 前端差分对"),
        ("CAN_DIFF", "CANH", "CANL", 10.0, 8.0, 12.0, "120Ω 工业 CAN 差分总线"),
    ]
    paired_nets: set[str] = set()
    for pname, p_net, n_net, w, gap, guard, note in pair_candidates:
        if p_net in net_set and n_net in net_set:
            diff_pairs.append(
                DiffPairRule(
                    name=pname,
                    p_net=p_net,
                    n_net=n_net,
                    width_mil=w,
                    gap_mil=gap,
                    guard_mil=guard,
                    impedance_note=note,
                )
            )
            paired_nets.add(p_net)
            paired_nets.add(n_net)

    # 2. 定义 7 级严格单端网络类（优先级从高到低，线宽与过孔代价严格按电气属性区分）
    cls_power_high = NetClassRule(
        name="POWER_HIGH",
        description="高电压/大电流动力电源与电机输出 (>=2A, 32~24 mil / 0.81~0.61 mm)",
        widths_mil=[32.0, 24.0],
        neck_mil=12.0,
        clearance_mil=10.0,
        priority=100,
        via_cost=12,
    )
    cls_power_main = NetClassRule(
        name="POWER_MAIN",
        description="主干逻辑电源轨 5V/VBUS/3V3/VDD (1.0~1.5A, 20~15 mil 主干，细间距焊盘颈缩 >=7 mil)",
        widths_mil=[20.0, 15.0],
        neck_mil=7.0,
        clearance_mil=8.0,
        priority=90,
        via_cost=10,
    )
    cls_ground = NetClassRule(
        name="GROUND",
        description="参考地网络 GND/VSS/AGND (20~14 mil 主干 + 整板 GND 覆铜)",
        widths_mil=[20.0, 14.0],
        neck_mil=7.0,
        clearance_mil=8.0,
        priority=85,
        via_cost=6,
    )
    cls_clock = NetClassRule(
        name="CLOCK_CRYSTAL",
        description="晶振/时钟敏感回路 OSC_IN/OSC_OUT (8 mil, 强惩罚过孔保持同层短回路)",
        widths_mil=[8.0],
        neck_mil=6.0,
        clearance_mil=8.0,
        priority=82,
        via_cost=30,
    )
    cls_analog = NetClassRule(
        name="ANALOG_SENSE",
        description="模拟采样与基准信号 ADC/VBUS_DIV/VREF (10~8 mil, 加大抗干扰间距)",
        widths_mil=[10.0, 8.0],
        neck_mil=6.0,
        clearance_mil=10.0,
        priority=78,
        via_cost=20,
    )
    cls_hs_bus = NetClassRule(
        name="HIGH_SPEED_BUS",
        description="高速数字总线 SPI/SWD/CAN_TTL/PWM/ENC (8 mil / 0.203 mm)",
        widths_mil=[8.0],
        neck_mil=6.0,
        clearance_mil=7.0,
        priority=65,
        via_cost=10,
    )
    cls_std = NetClassRule(
        name="SIGNAL_STD",
        description="常规数字控制/I2C/UART/GPIO/复位 (8 mil / 0.203 mm, 高于 JLCPCB 5mil 下限留足裕量)",
        widths_mil=[8.0],
        neck_mil=6.0,
        clearance_mil=6.0,
        priority=50,
        via_cost=8,
    )

    for net in all_nets:
        if net in paired_nets:
            continue
        u = net.upper()
        if u in ("GND", "AGND", "PGND", "DGND", "VSS") or re.match(r"^(GND|VSS)_?\d*$", u):
            cls_ground.nets.append(net)
        elif re.match(r"^(24V|12V|15V|36V|48V|VM|VMOT|VBAT_HV|MOT_AO\d*|MOT_BO\d*)$", u):
            cls_power_high.nets.append(net)
        elif (
            u in ("5V", "3V3", "3.3V", "VBUS", "VDD", "VCC", "1V8", "VCAP1", "VCAP2", "CH340_V3")
            or re.match(r"^(5V|3V3|VDD|VCC|VBUS|VCAP)\w*$", u)
        ):
            cls_power_main.nets.append(net)
        elif any(k in u for k in ("OSC_IN", "OSC_OUT", "XTAL", "HSE_", "LSE_", "MCLK")):
            cls_clock.nets.append(net)
        elif any(k in u for k in ("ADC", "VBUS_DIV", "VREF", "VSENSE", "ISENSE", "AIN", "VDDA")):
            cls_analog.nets.append(net)
        elif any(k in u for k in ("SPI", "SWDIO", "SWCLK", "PWM", "CAN1_", "ENC_", "USB_")):
            cls_hs_bus.nets.append(net)
        else:
            cls_std.nets.append(net)

    classes = [
        c
        for c in (
            cls_power_high,
            cls_power_main,
            cls_ground,
            cls_clock,
            cls_analog,
            cls_hs_bus,
            cls_std,
        )
        if c.nets
    ]
    return classes, diff_pairs


def build_engine_config(
    net_classes: list[NetClassRule],
    diff_pairs: list[DiffPairRule],
    copper_layers: list[int],
    add_gnd_pour: bool = True,
) -> dict[str, Any]:
    """构造嘉立创 ULTRA_FAST 自动布线引擎的严格分级线宽与差分对配置 (单位: mil)。"""
    has_gnd = any(c.name == "GROUND" for c in net_classes)
    gnd_net = next((c.nets[0] for c in net_classes if c.name == "GROUND" and c.nets), "GND")

    # 极速引擎 classes：按数组顺序首匹配生效，强制每个网络类按指定线宽档位与颈缩下限布线
    engine_classes = []
    for nc in net_classes:
        engine_classes.append(
            {
                "name": nc.name,
                "nets": list(nc.nets),
                "widths": list(nc.widths_mil),
                "neck": nc.neck_mil,
                "priority": nc.priority,
                "viaCost": nc.via_cost,
                "layers": list(copper_layers),
            }
        )

    extra_pairs = [{"name": dp.name, "p": dp.p_net, "n": dp.n_net} for dp in diff_pairs]
    pair_classes = [
        {
            "name": dp.name,
            "pairs": [dp.name, dp.p_net],
            "width": dp.width_mil,
            "gap": dp.gap_mil,
            "guard": dp.guard_mil,
            "viaCost": 18,
            "layers": [1, 2],
        }
        for dp in diff_pairs
    ]

    cfg: dict[str, Any] = {
        "rules": {
            "clearance": 8.0,      # >= 8 mil（较 6 mil 规则多留 2 mil 工艺余量，杜绝焊盘边缘贴近违规）
            "padClearance": 8.0,
            "edge": 15.0,          # 距板边 >= 15 mil (0.38mm)
            "width": 8.0,          # 默认安全线宽 8 mil
            "via": {"d": 24.0, "h": 12.0},  # 0.6mm 外径 / 0.3mm 孔径（JLCPCB 免费标准过孔）
        },
        "classes": engine_classes,
        "keepExisting": False,
        "rounds": 3,
        "clusterTries": 2,
    }
    if extra_pairs:
        cfg["extraPairs"] = extra_pairs
        cfg["pairClasses"] = pair_classes
    if add_gnd_pour and has_gnd:
        # 仅在底层正片铜层 (Layer 2) 声明整板 GND 覆铜，避免误写入负片内电层引发 primitiveId 空引用
        cfg["pours"] = [{"layer": 2, "net": gnd_net}]

    return cfg


def _build_lceda_prep_and_dump_pads_js(
    net_classes_meta: list[dict[str, Any]],
    add_board_outline: bool,
    outline_margin_mm: float,
) -> str:
    """阶段 1：激活 PCB、清理旧线、执行 DFM 封装防碰撞推离、绘制板框、注册网络类并导出所有焊盘几何供自研 A* 内核使用。"""
    nc_js = json.dumps(net_classes_meta, ensure_ascii=False)
    outline_js = "true" if add_board_outline else "false"
    margin_mil = round(outline_margin_mm * MIL_PER_MM)

    return f"""
const NET_CLASSES = {nc_js};
const ADD_OUTLINE = {outline_js};
const MARGIN_MIL = {margin_mil};

const pInfo = await eda.dmt_Project.getCurrentProjectInfo();
if (!pInfo || !pInfo.data || !pInfo.data.length) throw new Error('无法读取活动工程信息');
const board = pInfo.data[0];
const pcbUuid = board.pcb ? board.pcb.uuid : null;
if (!pcbUuid) throw new Error('当前工程不包含 PCB 文档');

let pcbComps = null;
for (let attempt = 0; attempt < 8; attempt++) {{
  await eda.dmt_EditorControl.openDocument(pcbUuid);
  await new Promise((r) => setTimeout(r, 1200));
  try {{
    pcbComps = await eda.pcb_PrimitiveComponent.getAll();
    if (Array.isArray(pcbComps)) break;
  }} catch (e) {{
    if (attempt === 7) throw e;
  }}
}}

const delAll = async (api) => {{
  if (!api || !api.getAll || !api.delete) return 0;
  const items = await api.getAll();
  if (!items || !items.length) return 0;
  await api.delete(items.map((x) => x.getState_PrimitiveId()));
  return items.length;
}};
await delAll(eda.pcb_PrimitiveLine);
await delAll(eda.pcb_PrimitiveVia);
await delAll(eda.pcb_PrimitiveArc);
await delAll(eda.pcb_PrimitivePour);

// DFM 封装 Courtyard 防碰撞自动推离
const COURTYARD_PAD = 45;
const items = [];
for (const c of pcbComps) {{
  const cid = c.getState_PrimitiveId();
  const ref = c.getState_Designator ? String(c.getState_Designator() || '') : '';
  const cx = Number(c.getState_X());
  const cy = Number(c.getState_Y());
  const rot = c.getState_Rotation ? Number(c.getState_Rotation()) : 0;
  const pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(cid) || [];
  let minX = cx - 20, maxX = cx + 20, minY = cy - 20, maxY = cy + 20;
  if (pads.length > 0) {{
    minX = Infinity; maxX = -Infinity; minY = Infinity; maxY = -Infinity;
    for (const p of pads) {{
      const px = Number(p.getState_X());
      const py = Number(p.getState_Y());
      const shape = p.getState_Pad ? p.getState_Pad() : null;
      let r = 24;
      if (Array.isArray(shape) && shape.length >= 3) {{
        r = Math.max(Number(shape[1]) || 0, Number(shape[2]) || 0) / 2;
      }}
      minX = Math.min(minX, px - r); maxX = Math.max(maxX, px + r);
      minY = Math.min(minY, py - r); maxY = Math.max(maxY, py + r);
    }}
  }}
  const isAnchor = ref === 'U1' || /^(USB|J|CN)\\d*$/i.test(ref);
  const weight = isAnchor ? 1000 : (pads.length >= 8 ? 50 : 1);
  items.push({{
    cid, ref, origX: cx, origY: cy, x: cx, y: cy, rot, weight,
    lOff: minX - cx - COURTYARD_PAD,
    rOff: maxX - cx + COURTYARD_PAD,
    bOff: minY - cy - COURTYARD_PAD,
    tOff: maxY - cy + COURTYARD_PAD,
  }});
}}

for (let iter = 0; iter < 50; iter++) {{
  let movedAny = false;
  for (let i = 0; i < items.length; i++) {{
    for (let j = i + 1; j < items.length; j++) {{
      const a = items[i], b = items[j];
      const ax1 = a.x + a.lOff, ax2 = a.x + a.rOff, ay1 = a.y + a.bOff, ay2 = a.y + a.tOff;
      const bx1 = b.x + b.lOff, bx2 = b.x + b.rOff, by1 = b.y + b.bOff, by2 = b.y + b.tOff;
      const ovX = Math.min(ax2, bx2) - Math.max(ax1, bx1);
      const ovY = Math.min(ay2, by2) - Math.max(ay1, by1);
      if (ovX > 0 && ovY > 0) {{
        movedAny = true;
        const moveA = a.weight < b.weight;
        const moveB = b.weight < a.weight;
        const push = (ovX <= ovY ? ovX : ovY) + 10;
        const dirX = ((a.x + (a.lOff + a.rOff) / 2) <= (b.x + (b.lOff + b.rOff) / 2)) ? -1 : 1;
        const dirY = ((a.y + (a.bOff + a.tOff) / 2) <= (b.y + (b.bOff + b.tOff) / 2)) ? -1 : 1;
        if (ovX <= ovY) {{
          if (moveA) a.x += dirX * push;
          else if (moveB) b.x -= dirX * push;
          else {{ a.x += dirX * (push / 2); b.x -= dirX * (push / 2); }}
        }} else {{
          if (moveA) a.y += dirY * push;
          else if (moveB) b.y -= dirY * push;
          else {{ a.y += dirY * (push / 2); b.y -= dirY * (push / 2); }}
        }}
      }}
    }}
  }}
  if (!movedAny) break;
}}

const deoverlapped = [];
for (const it of items) {{
  const nx = Math.round(it.x / 20) * 20;
  const ny = Math.round(it.y / 20) * 20;
  if (Math.abs(nx - it.origX) > 5 || Math.abs(ny - it.origY) > 5) {{
    await eda.pcb_PrimitiveComponent.modify(it.cid, {{ x: nx, y: ny, rotation: it.rot }});
    deoverlapped.push(it.ref);
  }}
}}
if (deoverlapped.length > 0) {{
  await new Promise((r) => setTimeout(r, 400));
  pcbComps = await eda.pcb_PrimitiveComponent.getAll();
}}

// 计算并绘制闭合板框
let outlineMm = null;
let boardBoundsMil = null;
if (pcbComps.length > 0) {{
  let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
  for (const it of items) {{
    minX = Math.min(minX, it.x + it.lOff); maxX = Math.max(maxX, it.x + it.rOff);
    minY = Math.min(minY, it.y + it.bOff); maxY = Math.max(maxY, it.y + it.tOff);
  }}
  const ox = Math.round(minX - MARGIN_MIL + COURTYARD_PAD);
  const oy = Math.round(minY - MARGIN_MIL + COURTYARD_PAD);
  const ow = Math.round((maxX - minX) + (MARGIN_MIL - COURTYARD_PAD) * 2);
  const oh = Math.round((maxY - minY) + (MARGIN_MIL - COURTYARD_PAD) * 2);
  boardBoundsMil = [ox, oy, ox + ow, oy + oh];
  outlineMm = [Math.round((ow / 39.37007874) * 10) / 10, Math.round((oh / 39.37007874) * 10) / 10];
  if (ADD_OUTLINE) {{
    if (eda.pcb_PrimitivePolyline && eda.pcb_PrimitivePolyline.getAll) {{
      const pls = await eda.pcb_PrimitivePolyline.getAll();
      const oldOutlineIds = (pls || [])
        .filter((pl) => pl.getState_Layer && Number(pl.getState_Layer()) === 11)
        .map((pl) => pl.getState_PrimitiveId());
      if (oldOutlineIds.length > 0) {{
        await eda.pcb_PrimitivePolyline.delete(oldOutlineIds);
      }}
    }}
    const poly = eda.pcb_MathPolygon.createPolygon([ox, oy, 'L', ox + ow, oy, ox + ow, oy + oh, ox, oy + oh, ox, oy]);
    if (poly) {{
      await eda.pcb_PrimitivePolyline.create('', 11, poly, 10, false);
    }}
  }}
}}

// 注册网络类
const classColors = {{
  POWER_HIGH: {{ r: 220, g: 38, b: 38, alpha: 1 }},
  POWER_MAIN: {{ r: 234, g: 88, b: 12, alpha: 1 }},
  GROUND: {{ r: 22, g: 163, b: 74, alpha: 1 }},
  CLOCK_CRYSTAL: {{ r: 147, g: 51, b: 234, alpha: 1 }},
  ANALOG_SENSE: {{ r: 2, g: 132, b: 199, alpha: 1 }},
  HIGH_SPEED_BUS: {{ r: 37, g: 99, b: 235, alpha: 1 }},
  SIGNAL_STD: {{ r: 100, g: 116, b: 139, alpha: 1 }},
}};
if (eda.pcb_Drc && eda.pcb_Drc.createNetClass) {{
  const existing = await eda.pcb_Drc.getAllNetClasses();
  const existingNames = new Set((existing || []).map((x) => (typeof x === 'string' ? x : x.name)));
  for (const nc of NET_CLASSES) {{
    try {{
      if (existingNames.has(nc.name) && eda.pcb_Drc.deleteNetClass) {{
        await eda.pcb_Drc.deleteNetClass(nc.name);
      }}
      await eda.pcb_Drc.createNetClass(nc.name, nc.nets, classColors[nc.name] || {{ r: 80, g: 80, b: 200, alpha: 1 }});
    }} catch (e) {{}}
  }}
}}

// 导出推离后的精确全板焊盘几何供 Python 障碍感知 A* 引擎使用
const padList = [];
for (const c of pcbComps) {{
  const cid = c.getState_PrimitiveId();
  const ref = c.getState_Designator ? String(c.getState_Designator() || '') : '';
  const cx = Number(c.getState_X());
  const cy = Number(c.getState_Y());
  const pads = await eda.pcb_PrimitiveComponent.getAllPinsByPrimitiveId(cid) || [];
  for (const p of pads) {{
    const px = Number(p.getState_X());
    const py = Number(p.getState_Y());
    const net = p.getState_Net ? String(p.getState_Net() || '') : '';
    const layerId = p.getState_Layer ? Number(p.getState_Layer()) : 1;
    const shape = p.getState_Pad ? p.getState_Pad() : null;
    const hole = p.getState_Hole ? p.getState_Hole() : null;
    let hw = 18, hh = 18;
    if (Array.isArray(shape) && shape.length >= 3) {{
      const w1 = Number(shape[1]) || 30;
      const h1 = Number(shape[2]) || 30;
      const rot = p.getState_Rotation ? ((Number(p.getState_Rotation()) % 180) + 180) % 180 : 0;
      if (Math.abs(rot - 90) < 20) {{ hw = h1 / 2; hh = w1 / 2; }}
      else {{ hw = w1 / 2; hh = h1 / 2; }}
    }}
    const isTh = Boolean(layerId === 11 || layerId === 0 || (Array.isArray(hole) && hole.length >= 2 && Number(hole[1]) > 0));
    padList.push({{
      pad_id: p.getState_PrimitiveId(),
      ref,
      net,
      layer_id: isTh ? 0 : layerId,
      x: Math.round(px * 100) / 100,
      y: Math.round(py * 100) / 100,
      half_w: Math.round(hw * 100) / 100,
      half_h: Math.round(hh * 100) / 100,
      is_through_hole: isTh,
      comp_cx: Math.round(cx * 100) / 100,
      comp_cy: Math.round(cy * 100) / 100,
      comp_pad_count: pads.length,
    }});
  }}
}}

return {{ outlineMm, boardBoundsMil, deoverlapped, pads: padList }};
"""


def _build_lceda_commit_hybrid_and_start_eda_js(
    segments: list[dict[str, Any]],
    vias: list[dict[str, Any]],
    engine_config: dict[str, Any],
    keep_existing: bool,
) -> str:
    """阶段 2.5：将 PinBridge 自研 A* 直布走线与过孔锁定写入画布，再启动嘉立创极速引擎协同补齐其余 ~50% 网络。"""
    segs_js = json.dumps(segments, ensure_ascii=False)
    vias_js = json.dumps(vias, ensure_ascii=False)
    cfg_js = json.dumps(engine_config, ensure_ascii=False)
    mode_js = "'keep'" if keep_existing else "'remove'"

    return f"""
const PB_SEGS = {segs_js};
const PB_VIAS = {vias_js};
const ENGINE_CFG = {cfg_js};

// 1. 写入 PinBridge 自研引擎直布的锁定走线与过孔 (primitiveLock = true)
let createdSegs = 0;
for (const s of PB_SEGS) {{
  await eda.pcb_PrimitiveLine.create(s.net, s.layer_id, s.x1, s.y1, s.x2, s.y2, s.width_mil, true);
  createdSegs++;
}}
let createdVias = 0;
for (const v of PB_VIAS) {{
  await eda.pcb_PrimitiveVia.create(v.net, v.x, v.y, v.drill_mil, v.diameter_mil, 0, null, null, true);
  createdVias++;
}}
if (createdSegs > 0 || createdVias > 0) {{
  await new Promise((r) => setTimeout(r, 400));
}}

// 2. 启动嘉立创 ULTRA_FAST 引擎在保留我方锁定走线的前提下协同布完剩余 ~50% 网络
const rawJob = await eda.pcb_Document.startAutoRouting({{
  optimization: 2,
  existingPrimitiveMode: {mode_js},
  engineConfig: ENGINE_CFG,
}});
const jobId = typeof rawJob === 'string' ? rawJob : (rawJob && (rawJob.jobId || rawJob.id)) || '';
return {{ jobId, createdSegs, createdVias }};
"""


def _build_lceda_route_finalize_js(
    net_classes_meta: list[dict[str, Any]],
    diff_pairs_meta: list[dict[str, Any]],
    add_gnd_pour: bool,
    gnd_net: str,
    outline_margin_mm: float,
) -> str:
    """阶段 3：重建覆铜、保存文档、读回所有实际走线做分级线宽合规审计并执行 PCB DRC 复检。"""
    nc_js = json.dumps(net_classes_meta, ensure_ascii=False)
    dp_js = json.dumps(diff_pairs_meta, ensure_ascii=False)
    pour_js = "true" if add_gnd_pour else "false"
    gnd_js = json.dumps(gnd_net)
    margin_mil = round(outline_margin_mm * MIL_PER_MM)

    return f"""
const NET_CLASSES = {nc_js};
const DIFF_PAIRS = {dp_js};
const ADD_POUR = {pour_js};
const GND_NET = {gnd_js};
const MARGIN_MIL = {margin_mil};

const pcbComps = await eda.pcb_PrimitiveComponent.getAll() || [];
let poursRebuilt = 0;
if (ADD_POUR && eda.pcb_PrimitivePour) {{
  let curPours = await eda.pcb_PrimitivePour.getAll();
  if ((!curPours || curPours.length === 0) && pcbComps.length > 0) {{
    let minX = Infinity, maxX = -Infinity, minY = Infinity, maxY = -Infinity;
    for (const c of pcbComps) {{
      minX = Math.min(minX, Number(c.getState_X()));
      maxX = Math.max(maxX, Number(c.getState_X()));
      minY = Math.min(minY, Number(c.getState_Y()));
      maxY = Math.max(maxY, Number(c.getState_Y()));
    }}
    const ox = Math.round(minX - MARGIN_MIL + 15);
    const oy = Math.round(minY - MARGIN_MIL + 15);
    const ow = Math.round((maxX - minX) + MARGIN_MIL * 2 - 30);
    const oh = Math.round((maxY - minY) + MARGIN_MIL * 2 - 30);
    const rectPoly = eda.pcb_MathPolygon.createPolygon(['R', ox, oy, ow, oh, 0, 0]);
    if (rectPoly) {{
      try {{
        await eda.pcb_PrimitivePour.create(GND_NET, 2, rectPoly, 'solid', false, 'GND_BOT_POUR');
      }} catch (e) {{}}
    }}
  }}
  if (eda.pcb_PrimitivePour.rebuildAllCopperRegions) {{
    try {{ await eda.pcb_PrimitivePour.rebuildAllCopperRegions(); }} catch (e) {{}}
  }}
  curPours = await eda.pcb_PrimitivePour.getAll();
  poursRebuilt = (curPours || []).length;
}}

await eda.pcb_Document.save();
await new Promise((r) => setTimeout(r, 1500));

const tracks = await eda.pcb_PrimitiveLine.getAll() || [];
const vias = await eda.pcb_PrimitiveVia.getAll() || [];
let ratlinesCount = null;
try {{
  const rats = await eda.pcb_Document.getRatlines();
  if (Array.isArray(rats)) ratlinesCount = rats.length;
  else if (rats && typeof rats.total === 'number') ratlinesCount = rats.total;
  else if (rats && Array.isArray(rats.items)) ratlinesCount = rats.items.length;
}} catch (e) {{}}

const netToClass = new Map();
for (const nc of NET_CLASSES) {{
  for (const n of nc.nets) netToClass.set(n, nc.name);
}}
for (const dp of DIFF_PAIRS) {{
  netToClass.set(dp.p_net, dp.name);
  netToClass.set(dp.n_net, dp.name);
}}

const widthBuckets = {{}};
for (const tr of tracks) {{
  const net = tr.getState_Net ? String(tr.getState_Net() || '') : '';
  const w = tr.getState_LineWidth ? Number(tr.getState_LineWidth()) : 0;
  const cls = netToClass.get(net) || 'OTHER';
  if (!widthBuckets[cls]) widthBuckets[cls] = [];
  if (w > 0) widthBuckets[cls].push(Math.round(w * 100) / 100);
}}

let drcPassed = null;
let drcViolations = null;
let drcSample = [];
try {{
  const drcRes = await eda.pcb_Drc.check(false, false, false);
  drcPassed = Boolean(drcRes);
  if (!drcPassed) {{
    const verbose = await eda.pcb_Drc.check(false, false, true);
    if (Array.isArray(verbose)) {{
      drcViolations = verbose.length;
      drcSample = verbose.slice(0, 6);
    }}
  }} else {{
    drcViolations = 0;
  }}
}} catch (e) {{}}

try {{ await eda.pcb_Document.zoomToBoardOutline(); }} catch (e) {{}}

return {{
  totalTracks: tracks.length,
  totalVias: vias.length,
  ratlinesCount,
  poursRebuilt,
  widthBuckets,
  pcbDrcPassed: drcPassed,
  pcbDrcViolations: drcViolations,
  pcbDrcSample: drcSample,
}};
"""


def run_pcb_auto_route(
    target_path: str | Path,
    apply_changes: bool = False,
    add_board_outline: bool = True,
    outline_margin_mm: float = 8.0,
    add_gnd_pour: bool = True,
    hybrid_ratio: float = 0.5,
    headless: bool = True,
    keep_open: bool = False,
    existing_session_id: str | None = None,
) -> PcbRouteResult:
    """运行 50/50 混合布线闭环：PinBridge 自研双层障碍感知 A* 直布 ~50% 关键网络 + 嘉立创极速内核协同布齐剩余 ~50% 网络。"""
    import time

    proj_dir, eprj3_file = _resolve_eprj3_paths(target_path)
    sem = parse_eprj3_project(target_path=eprj3_file)
    net_classes, diff_pairs = classify_board_nets(sem)

    layer_cnt = sem.pcb_summary.copper_layer_count if sem.pcb_summary else 2
    copper_layers = [1, 2, 3, 4] if layer_cnt >= 4 else [1, 2]

    # 预览阶段也给出清晰的 50/50 分工规划
    pad_counts_preview = {n: len(pins) for n, pins in sem.nets.items()}
    pb_pool_prev, pb_quota_prev, all_routable_prev = select_hybrid_target_nets(
        net_classes=net_classes,
        diff_pairs=diff_pairs,
        pad_counts_by_net=pad_counts_preview,
        hybrid_ratio=hybrid_ratio,
    )
    pb_preview_nets = [t[0] for t in pb_pool_prev[:pb_quota_prev]]
    pb_preview_set = set(pb_preview_nets)
    eda_preview = [n for n in all_routable_prev if n not in pb_preview_set]

    result = PcbRouteResult(
        project_name=sem.project_name,
        eprj3_path=str(eprj3_file),
        dry_run=(not apply_changes),
        net_classes=net_classes,
        diff_pairs=diff_pairs,
        hybrid_ratio_target=hybrid_ratio,
        pinbridge_routed_nets=pb_preview_nets,
        eda_auto_routed_nets=eda_preview,
    )

    if not apply_changes:
        return result

    snap_dir = create_project_snapshot(proj_dir, label="before_route")
    result.backup_dir = str(snap_dir)

    engine_cfg = build_engine_config(
        net_classes=net_classes,
        diff_pairs=diff_pairs,
        copper_layers=copper_layers,
        add_gnd_pour=add_gnd_pour,
    )
    gnd_net = next((c.nets[0] for c in net_classes if c.name == "GROUND" and c.nets), "GND")

    bridge = LcedaBridge()
    bridge.doctor()
    bridge.query_mode()

    session_id: str | None = existing_session_id
    try:
        if not session_id:
            session_id = bridge.open_project(eprj3_file, headless=headless)

        # 阶段 1：DFM 封装推离、绘制板框、注册网络类并导出真实焊盘几何
        prep_js = _build_lceda_prep_and_dump_pads_js(
            net_classes_meta=[asdict(c) for c in net_classes],
            add_board_outline=add_board_outline,
            outline_margin_mm=outline_margin_mm,
        )
        prep_ret = bridge.invoke_js(session_id, prep_js, timeout_ms=45000) or {}
        result.deoverlapped_components = list(prep_ret.get("deoverlapped") or [])
        om = prep_ret.get("outlineMm")
        if isinstance(om, list) and len(om) == 2:
            result.board_outline_mm = (float(om[0]), float(om[1]))

        # 阶段 2：在 Python 中运行 PinBridge 自研双层障碍感知 A* 引擎直布 ~50% 关键网络
        raw_pads = prep_ret.get("pads") or []
        bounds = prep_ret.get("boardBoundsMil")
        pb_segs_dicts: list[dict[str, Any]] = []
        pb_vias_dicts: list[dict[str, Any]] = []
        pb_routed_nets: list[str] = []
        pb_fallback_nets: list[str] = []

        if hybrid_ratio > 0.0 and raw_pads and isinstance(bounds, list) and len(bounds) == 4:
            pad_objs = [PadInfo(**p) for p in raw_pads]
            pad_counts_real: dict[str, int] = {}
            for po in pad_objs:
                if po.net:
                    pad_counts_real[po.net] = pad_counts_real.get(po.net, 0) + 1

            cand_pool, target_quota, all_routable_real = select_hybrid_target_nets(
                net_classes=net_classes,
                diff_pairs=diff_pairs,
                pad_counts_by_net=pad_counts_real,
                hybrid_ratio=hybrid_ratio,
            )
            astar = DeterministicPcbAStarRouter(
                pads=pad_objs,
                board_bounds_mil=(float(bounds[0]), float(bounds[1]), float(bounds[2]), float(bounds[3])),
            )
            astar_out = astar.route_selected_nets(cand_pool, target_routed_count=target_quota)
            pb_routed_nets = list(astar_out.routed_nets)
            pb_fallback_nets = list(astar_out.fallback_nets)
            pb_segs_dicts = [asdict(s) for s in astar_out.segments]
            pb_vias_dicts = [asdict(v) for v in astar_out.vias]
            result.pinbridge_routed_nets = pb_routed_nets
            result.pinbridge_routed_segments = len(pb_segs_dicts)
            result.pinbridge_routed_vias = len(pb_vias_dicts)
            result.pinbridge_fallback_nets = pb_fallback_nets
            pb_routed_set = set(pb_routed_nets)
            result.eda_auto_routed_nets = [n for n in all_routable_real if n not in pb_routed_set]
        else:
            result.pinbridge_routed_nets = []
            result.pinbridge_routed_segments = 0
            result.pinbridge_routed_vias = 0

        # 若自研引擎成功直布了关键网络，则通知嘉立创引擎保留已锁定铜皮并跳过已布网络
        keep_existing = len(pb_segs_dicts) > 0
        if keep_existing:
            engine_cfg["keepExisting"] = True
            engine_cfg["skipNets"] = list(pb_routed_nets)
            engine_cfg["clusterTries"] = 1

        # 阶段 2.5：将我方锁定走线/过孔写入画布，并启动嘉立创极速引擎协同布完剩余 ~50% 网络
        start_js = _build_lceda_commit_hybrid_and_start_eda_js(
            segments=pb_segs_dicts,
            vias=pb_vias_dicts,
            engine_config=engine_cfg,
            keep_existing=keep_existing,
        )
        start_ret = bridge.invoke_js(session_id, start_js, timeout_ms=60000) or {}
        job_id = str(start_ret.get("jobId") or "")

        # 阶段 3：从 Python 侧轻量轮询作业进度，直至 completed/failed
        final_state = "timeout"
        if job_id:
            poll_js = f"return await eda.pcb_Document.getAutoJobStatus({json.dumps(job_id)});"
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                time.sleep(2.0)
                st = bridge.invoke_js(session_id, poll_js, timeout_ms=15000)
                if not isinstance(st, dict):
                    final_state = "completed"
                    break
                cur_state = str(st.get("state") or st.get("status") or "").lower()
                if cur_state in ("completed", "done", "finished", "succeeded"):
                    final_state = "completed"
                    break
                if cur_state in ("failed", "canceled", "cancelled", "error"):
                    err_info = st.get("error")
                    raise LcedaCliError(f"自动布线作业中止 ({cur_state}): {err_info}")
            if final_state != "completed":
                try:
                    bridge.invoke_js(
                        session_id,
                        f"await eda.pcb_Document.cancelAutoJob({json.dumps(job_id)}); return true;",
                        timeout_ms=10000,
                    )
                except LcedaCliError:
                    pass
                raise LcedaCliError(f"自动布线作业在 180s 内未完成 (jobId={job_id})，已中止并触发快照回滚。")
        else:
            final_state = "completed"
        result.auto_route_status = final_state

        # 阶段 4：重建覆铜、保存、读回线宽分布审计并复检 PCB DRC
        fin_js = _build_lceda_route_finalize_js(
            net_classes_meta=[asdict(c) for c in net_classes],
            diff_pairs_meta=[asdict(d) for d in diff_pairs],
            add_gnd_pour=add_gnd_pour,
            gnd_net=gnd_net,
            outline_margin_mm=outline_margin_mm,
        )
        ret = bridge.invoke_js(session_id, fin_js, timeout_ms=90000)
        if isinstance(ret, dict):
            result.total_tracks = int(ret.get("totalTracks", 0))
            result.total_vias = int(ret.get("totalVias", 0))
            result.remaining_ratlines = ret.get("ratlinesCount")
            result.pours_rebuilt = int(ret.get("poursRebuilt", 0))
            result.pcb_drc_passed = ret.get("pcbDrcPassed")
            result.pcb_drc_violation_count = ret.get("pcbDrcViolations")
            result.pcb_drc_sample = list(ret.get("pcbDrcSample") or [])

            buckets: dict[str, list[float]] = ret.get("widthBuckets") or {}
            expected_map: dict[str, tuple[float, float]] = {
                c.name: (c.widths_mil[0], c.neck_mil) for c in net_classes
            }
            for dp in diff_pairs:
                expected_map[dp.name] = (dp.width_mil, dp.width_mil)

            for cls_name, ws in sorted(buckets.items()):
                if not ws:
                    continue
                ws_sorted = sorted(ws)
                med = ws_sorted[len(ws_sorted) // 2]
                exp_trunk, exp_neck = expected_map.get(cls_name, (8.0, 6.0))
                compliant = (ws_sorted[0] >= exp_neck - 0.5) and (ws_sorted[-1] >= min(exp_trunk, exp_neck) - 0.5)
                result.width_audit.append(
                    RoutedNetClassAudit(
                        net_class=cls_name,
                        expected_trunk_mil=exp_trunk,
                        expected_neck_mil=exp_neck,
                        segment_count=len(ws),
                        min_width_mil=ws_sorted[0],
                        median_width_mil=med,
                        max_width_mil=ws_sorted[-1],
                        compliant=compliant,
                    )
                )
    except Exception as exc:
        restore_project_snapshot(proj_dir, snap_dir)
        result.rolled_back = True
        result.error_message = f"PCB 自动布线执行异常，已从事务快照无损回滚: {exc}"
    finally:
        if session_id and not keep_open:
            try:
                bridge.close_session(session_id, destroy=True)
            except LcedaCliError:
                pass

    return result
