"""嘉立创 EDA .eprj3 文件夹化工程全板语义网表与 PCB 空间方位解析引擎。"""

from __future__ import annotations

import json
import math
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from pinbridge.eda.models import (
    ComponentInfo,
    McuPinSummary,
    PcbBoardSummary,
    PcbPlacementInfo,
    PeerPinRef,
    PinInstance,
    PullElement,
    SemanticProject,
)

MIL_PER_MM = 39.37007874

MCU_PART_PREFIXES = (
    "STM32",
    "ESP32",
    "CH32V",
    "GD32",
    "AT32",
    "APM32",
    "RP2040",
    "RP2350",
    "NRF52",
    "MSP430",
    "MSPM0",
    "HC32",
    "R7FA",
)

GROUND_NET_PATTERNS = re.compile(r"^(GND|AGND|DGND|PGND|VSS|VSSA|GNDA|COM_GND)$", re.IGNORECASE)
POWER_NET_PATTERNS = re.compile(
    r"^(\+?\d+(\.\d+)?V\d*|3V3|5V|1V8|2V5|12V|24V|VCC.*|VDD.*|VBUS.*|VBAT.*|VIN|AVDD|DVDD|VSYS)$",
    re.IGNORECASE,
)


class Eprj3ParseError(ValueError):
    """当 .eprj3 工程目录损坏、缺失原理图或格式非法时抛出。"""


class _UnionFind:
    def __init__(self) -> None:
        self.parent: dict[str, str] = {}

    def add(self, item: str) -> None:
        if item not in self.parent:
            self.parent[item] = item

    def find(self, item: str) -> str:
        self.add(item)
        root = item
        while self.parent[root] != root:
            root = self.parent[root]
        curr = item
        while self.parent[curr] != root:
            nxt = self.parent[curr]
            self.parent[curr] = root
            curr = nxt
        return root

    def union(self, a: str, b: str) -> None:
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.parent[rb] = ra


def _pt_key(x: float, y: float) -> tuple[float, float]:
    return (round(float(x), 2), round(float(y), 2))


def _transform_pin_xy(
    comp_x: float,
    comp_y: float,
    px: float,
    py: float,
    rotation_deg: float,
    is_mirror: bool,
) -> tuple[float, float]:
    """将符号局部引脚坐标变换到原理图世界坐标（yAxisDirection='up' 右手笛卡尔系）。"""
    lx = -float(px) if is_mirror else float(px)
    ly = float(py)
    rad = math.radians(float(rotation_deg or 0.0))
    cos_a = math.cos(rad)
    sin_a = math.sin(rad)
    wx = float(comp_x) + (lx * cos_a - ly * sin_a)
    wy = float(comp_y) + (lx * sin_a + ly * cos_a)
    return _pt_key(wx, wy)


def _point_on_segment(
    px: float,
    py: float,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    eps: float = 0.05,
) -> bool:
    """判断点 (px, py) 是否落在导线线段 (x1, y1)-(x2, y2) 内部（处理 T 型连接）。"""
    if abs(px - x1) <= eps and abs(py - y1) <= eps:
        return True
    if abs(px - x2) <= eps and abs(py - y2) <= eps:
        return True
    min_x, max_x = min(x1, x2) - eps, max(x1, x2) + eps
    min_y, max_y = min(y1, y2) - eps, max(y1, y2) + eps
    if not (min_x <= px <= max_x and min_y <= py <= max_y):
        return False
    cross = (px - x1) * (y2 - y1) - (py - y1) * (x2 - x1)
    seg_len = math.hypot(x2 - x1, y2 - y1)
    if seg_len <= eps:
        return False
    return abs(cross) / seg_len <= eps


def _compute_eight_way_sector(dx: float, dy: float) -> str:
    """计算目标器件相对于主控中心的八向扇出方位（供 PCB 飞线交叉优化使用）。"""
    if math.hypot(dx, dy) < 0.05:
        return "COINCIDENT"
    deg = math.degrees(math.atan2(dy, dx)) % 360.0
    sectors = ("E", "NE", "N", "NW", "W", "SW", "S", "SE")
    idx = int(((deg + 22.5) % 360.0) // 45.0)
    return sectors[idx]


def _resolve_eprj3_paths(target_path: str | Path) -> tuple[Path, Path]:
    p = Path(target_path).expanduser().resolve()
    if not p.exists():
        raise Eprj3ParseError(f"工程路径不存在: {p}")

    if p.is_file():
        if p.suffix.lower() != ".eprj3":
            raise Eprj3ParseError(f"输入文件不是 .eprj3 格式: {p.name}")
        return p.parent, p

    eprj3_files = sorted(p.glob("*.eprj3"))
    if not eprj3_files:
        raise Eprj3ParseError(f"目录中未找到 .eprj3 索引文件: {p}")
    return p, eprj3_files[0]


def _is_ground_net(net: str) -> bool:
    return bool(net and GROUND_NET_PATTERNS.match(net))


def _is_power_net(net: str) -> bool:
    return bool(net and not _is_ground_net(net) and POWER_NET_PATTERNS.match(net))


def _pin_sort_key(pin_num: str) -> tuple[int, int | str]:
    return (0, int(pin_num)) if pin_num.isdigit() else (1, pin_num)


def _parse_single_esch2(esch2_path: Path, sheet_fallback_name: str) -> dict[str, Any]:
    """解析单个 .esch2 图页文件，提取元件、引脚世界坐标、导线连通性与显式 NC 标记。"""
    symbols: dict[str, dict[str, Any]] = {}
    devices: dict[str, dict[str, Any]] = {}

    cur_doc_type: str | None = None
    cur_doc_uuid: str | None = None
    sheet_title = sheet_fallback_name

    raw_components: dict[str, dict[str, Any]] = {}
    comp_attrs: dict[str, dict[str, Any]] = defaultdict(dict)

    wires: set[str] = set()
    wire_lines: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    wire_net_labels: dict[str, str] = {}
    point_net_labels: dict[tuple[float, float], str] = {}
    no_connect_targets: set[str] = set()

    for raw_line in esch2_path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "||" not in raw_line:
            continue
        head_str, body_str = raw_line.split("||", 1)
        body_str = body_str.rstrip("|").strip()
        if not body_str:
            continue

        try:
            head = json.loads(head_str)
            body = json.loads(body_str)
        except json.JSONDecodeError:
            continue

        rec_type = head.get("type")
        rec_id = str(head.get("id", ""))

        if rec_type == "DOCHEAD":
            cur_doc_type = body.get("docType")
            cur_doc_uuid = str(body.get("uuid", ""))
            if cur_doc_type == "SYMBOL" and cur_doc_uuid not in symbols:
                symbols[cur_doc_uuid] = {"pins": {}, "attrs": []}
            elif cur_doc_type == "DEVICE" and cur_doc_uuid not in devices:
                devices[cur_doc_uuid] = {"title": "", "tags": [], "attributes": {}}
            continue

        if cur_doc_type == "SYMBOL" and cur_doc_uuid:
            if rec_type == "PIN":
                symbols[cur_doc_uuid]["pins"][rec_id] = {
                    "pin_elem_id": rec_id,
                    "x": float(body.get("x", 0.0)),
                    "y": float(body.get("y", 0.0)),
                    "Pin Name": "",
                    "Pin Number": "",
                }
            elif rec_type == "ATTR":
                symbols[cur_doc_uuid]["attrs"].append(body)

        elif cur_doc_type == "DEVICE" and cur_doc_uuid:
            if rec_type == "META":
                devices[cur_doc_uuid]["title"] = str(body.get("title", ""))
                devices[cur_doc_uuid]["tags"] = list(body.get("tags") or [])
                devices[cur_doc_uuid]["attributes"] = dict(body.get("attributes") or {})

        elif cur_doc_type == "SCH_PAGE":
            if rec_type == "META":
                sheet_title = str(body.get("title") or sheet_fallback_name)
            elif rec_type == "COMPONENT":
                raw_components[rec_id] = body
            elif rec_type == "WIRE":
                wires.add(rec_id)
            elif rec_type == "LINE":
                lg = str(body.get("lineGroup", ""))
                if lg and body.get("startX") is not None and body.get("endX") is not None:
                    p1 = _pt_key(body["startX"], body["startY"])
                    p2 = _pt_key(body["endX"], body["endY"])
                    wire_lines.append((lg, p1, p2))
            elif rec_type in ("NETLABEL", "NETFLAG", "PORT"):
                net_val = str(body.get("net") or body.get("name") or body.get("value") or "").strip()
                if net_val and body.get("x") is not None and body.get("y") is not None:
                    point_net_labels[_pt_key(body["x"], body["y"])] = net_val
            elif rec_type == "ATTR":
                parent_id = str(body.get("parentId", ""))
                key = str(body.get("key", ""))
                val = body.get("value")
                if parent_id in raw_components:
                    comp_attrs[parent_id][key] = val
                elif parent_id in wires and key == "NET" and val:
                    wire_net_labels[parent_id] = str(val).strip()
                elif key == "NO_CONNECT" and str(val).lower() in ("yes", "true", "1") and parent_id:
                    no_connect_targets.add(parent_id)

    for sym in symbols.values():
        for attr in sym["attrs"]:
            pid = str(attr.get("parentId", ""))
            if pid in sym["pins"]:
                k = str(attr.get("key", ""))
                if k in ("Pin Name", "Pin Number"):
                    sym["pins"][pid][k] = str(attr.get("value") or "")

    components: list[ComponentInfo] = []
    all_pin_points: list[tuple[ComponentInfo, PinInstance, tuple[float, float]]] = []

    for comp_id, cbody in raw_components.items():
        cattrs = comp_attrs.get(comp_id, {})
        dev_uuid = str(cattrs.get("Device") or "")
        sym_uuid = str(cattrs.get("Symbol") or "")
        dev_meta = devices.get(dev_uuid, {})
        dev_defaults: dict[str, Any] = dev_meta.get("attributes", {})

        def _attr(k: str, _ca: dict[str, Any] = cattrs, _dd: dict[str, Any] = dev_defaults) -> str:
            v = _ca.get(k)
            if v is None or v == "":
                v = _dd.get(k, "")
            return str(v).strip() if v is not None else ""

        designator = _attr("Designator")
        if not designator or designator.endswith("?"):
            continue

        part_name = _attr("Manufacturer Part") or dev_meta.get("title", "") or _attr("Name")
        val_str = _attr("Value") or _attr("Name")
        if val_str == "={Manufacturer Part}":
            val_str = part_name
        elif val_str == "={Value}":
            val_str = _attr("Value")

        package = _attr("Supplier Footprint")
        if not package:
            fp_json = _attr("FootprintName")
            if fp_json.startswith("{"):
                try:
                    package = str(json.loads(fp_json).get("name", ""))
                except json.JSONDecodeError:
                    package = fp_json

        comp = ComponentInfo(
            primitive_id=comp_id,
            sheet_name=sheet_title,
            designator=designator,
            part_name=part_name,
            manufacturer=_attr("Manufacturer"),
            lcsc_part=_attr("Supplier Part"),
            part_class=_attr("JLCPCB Part Class"),
            package=package,
            value=val_str,
            supply_voltage=_attr("Voltage - Supply"),
            datasheet=_attr("Datasheet"),
            category_tags=list(dev_meta.get("tags") or []),
            x=float(cbody.get("x", 0.0)),
            y=float(cbody.get("y", 0.0)),
            rotation=float(cbody.get("rotation", 0.0) or 0.0),
            mirror=bool(cbody.get("isMirror", False)),
        )

        symbol = symbols.get(sym_uuid)
        if not symbol or not symbol["pins"]:
            continue

        for pin_elem_id, pdata in symbol["pins"].items():
            pnum = str(pdata.get("Pin Number") or pin_elem_id).strip()
            pname = str(pdata.get("Pin Name") or "").strip()
            wx, wy = _transform_pin_xy(
                comp.x,
                comp.y,
                pdata["x"],
                pdata["y"],
                comp.rotation,
                comp.mirror,
            )
            full_pin_id = f"{comp_id}-{pin_elem_id}"
            pinst = PinInstance(
                pin_id=full_pin_id,
                number=pnum,
                name=pname,
                x=wx,
                y=wy,
                no_connect=(full_pin_id in no_connect_targets),
            )
            comp.pins[pnum] = pinst
            all_pin_points.append((comp, pinst, (wx, wy)))

        components.append(comp)

    uf = _UnionFind()
    interesting_points: set[tuple[float, float]] = set(point_net_labels.keys())

    for _, _, pt in all_pin_points:
        interesting_points.add(pt)
        uf.add(f"PT:{pt[0]},{pt[1]}")

    active_lines: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    for lg, p1, p2 in wire_lines:
        if lg not in wires:
            continue
        active_lines.append((lg, p1, p2))
        interesting_points.add(p1)
        interesting_points.add(p2)
        w_node = f"W:{lg}"
        n1 = f"PT:{p1[0]},{p1[1]}"
        n2 = f"PT:{p2[0]},{p2[1]}"
        uf.union(w_node, n1)
        uf.union(w_node, n2)

    pts_list = list(interesting_points)
    for lg, p1, p2 in active_lines:
        w_node = f"W:{lg}"
        x1, y1 = p1
        x2, y2 = p2
        min_x, max_x = min(x1, x2) - 0.05, max(x1, x2) + 0.05
        min_y, max_y = min(y1, y2) - 0.05, max(y1, y2) + 0.05
        for px, py in pts_list:
            if min_x <= px <= max_x and min_y <= py <= max_y:
                if _point_on_segment(px, py, x1, y1, x2, y2):
                    uf.union(w_node, f"PT:{px},{py}")

    cluster_explicit_names: dict[str, set[str]] = defaultdict(set)
    for lg, net_name in wire_net_labels.items():
        if lg in wires and net_name:
            cluster_explicit_names[uf.find(f"W:{lg}")].add(net_name)
    for pt, net_name in point_net_labels.items():
        if net_name:
            cluster_explicit_names[uf.find(f"PT:{pt[0]},{pt[1]}")].add(net_name)

    cluster_pin_members: dict[str, list[PinInstance]] = defaultdict(list)
    for _, pinst, pt in all_pin_points:
        root = uf.find(f"PT:{pt[0]},{pt[1]}")
        cluster_pin_members[root].append(pinst)

    auto_idx = 1
    for root, pin_list in cluster_pin_members.items():
        explicit = sorted(cluster_explicit_names.get(root, set()))
        if explicit:
            chosen_net = explicit[0]
        elif len(pin_list) >= 2:
            chosen_net = f"$AUTO_{sheet_title}_{auto_idx}"
            auto_idx += 1
        else:
            chosen_net = ""

        for pinst in pin_list:
            pinst.net = chosen_net

    return {
        "sheet_title": sheet_title,
        "components": components,
    }


def _parse_pcb_files(
    epcb2_files: list[Path],
    components: dict[str, ComponentInfo],
) -> PcbBoardSummary | None:
    """解析工程内 .epcb2 PCB 源码，提取层叠结构、元件毫米级物理坐标与焊盘网络一致性。"""
    if not epcb2_files:
        return None

    copper_layers: list[str] = []
    placed_total = 0
    pad_checked = 0
    pad_matched = 0

    for pcb_file in epcb2_files:
        pcb_name = pcb_file.stem
        cur_doc_type: str | None = None
        pcb_comps: dict[str, dict[str, Any]] = {}
        pcb_comp_designator: dict[str, str] = {}
        pad_nets: list[tuple[str, str, str]] = []  # (comp_id, pad_num, net_name)

        for raw_line in pcb_file.read_text(encoding="utf-8", errors="replace").splitlines():
            if "||" not in raw_line:
                continue
            head_str, body_str = raw_line.split("||", 1)
            body_str = body_str.rstrip("|").strip()
            if not body_str:
                continue
            try:
                head = json.loads(head_str)
                body = json.loads(body_str)
            except json.JSONDecodeError:
                continue

            rec_type = head.get("type")
            rec_id = str(head.get("id", ""))

            if rec_type == "DOCHEAD":
                cur_doc_type = str(body.get("docType") or "")
                continue

            # 仅统计 PCB 主文档段（排除前置内嵌 SYMBOL / FOOTPRINT 库段）
            if cur_doc_type in ("SYMBOL", "FOOTPRINT", "DEVICE"):
                continue

            if rec_type == "LAYER":
                ltype = str(body.get("layerType") or "").upper()
                if body.get("use") and ltype in ("TOP", "BOTTOM", "INNER", "SIGNAL", "PLANE"):
                    lname = str(body.get("layerName") or rec_id)
                    if lname not in copper_layers:
                        copper_layers.append(lname)
            elif rec_type == "COMPONENT":
                pcb_comps[rec_id] = body
            elif rec_type == "ATTR":
                parent_id = str(body.get("parentId") or "")
                if parent_id in pcb_comps and str(body.get("key")) == "Designator":
                    val = str(body.get("value") or "").strip()
                    if val:
                        pcb_comp_designator[parent_id] = val
            elif rec_type == "PAD_NET" and rec_id.startswith("["):
                try:
                    id_arr = json.loads(rec_id)
                    if isinstance(id_arr, list) and len(id_arr) >= 3 and id_arr[0] == "PAD_NET":
                        pad_nets.append((str(id_arr[1]), str(id_arr[2]), str(body.get("padNet") or "")))
                except json.JSONDecodeError:
                    continue

        for cid, cbody in pcb_comps.items():
            ref = pcb_comp_designator.get(cid, "")
            if not ref:
                continue
            placed_total += 1
            layer_id = int(cbody.get("layerId") or 1)
            side = "TopLayer" if layer_id == 1 else ("BottomLayer" if layer_id == 2 else f"Layer{layer_id}")
            x_mm = round(float(cbody.get("x", 0.0)) / MIL_PER_MM, 3)
            y_mm = round(float(cbody.get("y", 0.0)) / MIL_PER_MM, 3)
            angle = float(cbody.get("angle", 0.0) or 0.0)
            if ref in components:
                components[ref].pcb_placement = PcbPlacementInfo(
                    pcb_name=pcb_name,
                    side=side,
                    x_mm=x_mm,
                    y_mm=y_mm,
                    angle_deg=angle,
                )

        # 核验原理图网表与 PCB 焊盘网络一致性
        for cid, pad_num, pad_net in pad_nets:
            ref = pcb_comp_designator.get(cid, "")
            sch_comp = components.get(ref)
            if not sch_comp or pad_num not in sch_comp.pins:
                continue
            pad_checked += 1
            sch_net = sch_comp.pins[pad_num].net
            effective_sch_net = sch_net if not sch_net.startswith("$AUTO_") else pad_net
            if effective_sch_net == pad_net:
                pad_matched += 1

    return PcbBoardSummary(
        pcb_files=[f.name for f in epcb2_files],
        copper_layer_count=len(copper_layers),
        copper_layers=copper_layers,
        placed_component_count=placed_total,
        pad_net_checked=pad_checked,
        pad_net_matched=pad_matched,
        pad_net_match_rate=round(pad_matched / pad_checked, 4) if pad_checked else 1.0,
    )


def _detect_mcu_candidates(components: dict[str, ComponentInfo]) -> list[str]:
    scored: list[tuple[int, int, str]] = []
    for ref, comp in components.items():
        upper_part = comp.part_name.upper()
        tags_text = " ".join(comp.category_tags).upper()
        score = 0
        if any(upper_part.startswith(pfx) or pfx in upper_part for pfx in MCU_PART_PREFIXES):
            score += 100
        if any(k in tags_text for k in ("单片机", "MCU", "微控制器", "SOC", "无线模块")):
            score += 60
        if ref.upper().startswith(("U", "IC")) and len(comp.pins) >= 20:
            score += 10
        if score >= 60:
            scored.append((-score, -len(comp.pins), ref))
    scored.sort()
    return [item[2] for item in scored]


def _infer_component_supply_rails(comp: ComponentInfo) -> list[str]:
    rails: set[str] = set()
    for p in comp.pins.values():
        if _is_power_net(p.net):
            pname = p.name.upper()
            if (
                not pname
                or any(k in pname for k in ("VCC", "VDD", "VIN", "VBUS", "VBAT", "3V3", "5V", "AVDD", "DVDD", "IOVDD"))
                or comp.designator.startswith(("U", "IC"))
            ):
                if len(comp.pins) > 6 and pname and not any(
                    k in pname for k in ("VCC", "VDD", "VIN", "VBUS", "VBAT", "3V3", "5V", "AVDD", "DVDD", "VDDA")
                ):
                    continue
                rails.add(p.net)
    return sorted(rails)


def _cross_check_with_exported_netlist(
    components: dict[str, ComponentInfo],
    netlist_file: Path,
) -> dict[str, Any]:
    """与嘉立创 EDA CLI 导出的 .net JSON 网表做引脚级交叉验证。"""
    raw = json.loads(netlist_file.read_text(encoding="utf-8", errors="replace"))
    net_comps = raw.get("components") or {}

    by_ref: dict[str, dict[str, Any]] = {}
    for item in net_comps.values():
        props = item.get("props") or {}
        ref = str(props.get("Designator") or "").strip()
        if ref:
            by_ref[ref] = item

    checked_pins = 0
    matched_pins = 0
    mismatches: list[dict[str, str]] = []

    for ref, comp in sorted(components.items()):
        target = by_ref.get(ref)
        if not target:
            continue
        pin_map = target.get("pinInfoMap") or {}
        for pnum, pinst in comp.pins.items():
            if pnum not in pin_map:
                continue
            checked_pins += 1
            expected_net = str(pin_map[pnum].get("net") or "").strip()
            actual_net = pinst.net if not pinst.net.startswith("$AUTO_") else expected_net
            if actual_net == expected_net:
                matched_pins += 1
            else:
                mismatches.append(
                    {
                        "designator": ref,
                        "pin": pnum,
                        "esch2_net": pinst.net,
                        "exported_net": expected_net,
                    }
                )

    return {
        "netlist_file": str(netlist_file),
        "checked_pins": checked_pins,
        "matched_pins": matched_pins,
        "match_rate": round(matched_pins / checked_pins, 4) if checked_pins else 1.0,
        "mismatch_count": len(mismatches),
        "mismatches_sample": mismatches[:10],
    }


def parse_eprj3_project(
    target_path: str | Path,
    mcu_designator: str | None = None,
    netlist_path: str | Path | None = None,
) -> SemanticProject:
    """解析 .eprj3 工程目录（.esch2 + .epcb2 + 可选 .net），生成全息语义拓扑与空间扇出视图。"""
    proj_dir, eprj3_file = _resolve_eprj3_paths(target_path)

    try:
        meta = json.loads(eprj3_file.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise Eprj3ParseError(f".eprj3 索引文件 JSON 损坏: {eprj3_file} ({exc})") from exc

    project_name = str(meta.get("name") or eprj3_file.stem)
    sch_root = proj_dir / "sch"
    esch2_files = sorted(sch_root.rglob("*.esch2")) if sch_root.is_dir() else []
    if not esch2_files:
        raise Eprj3ParseError(f"工程 {project_name} 下未找到任何原理图图页 (*.esch2): {sch_root}")

    sheets: list[str] = []
    components: dict[str, ComponentInfo] = {}

    for esch2 in esch2_files:
        parsed_page = _parse_single_esch2(esch2, esch2.stem)
        sheets.append(parsed_page["sheet_title"])
        for comp in parsed_page["components"]:
            components[comp.designator] = comp

    if not components:
        raise Eprj3ParseError(f"工程 {project_name} 原理图中未解析到任何有效元件")

    # 解析 PCB 版图空间坐标与焊盘网络一致性
    pcb_root = proj_dir / "pcb"
    epcb2_files = sorted(pcb_root.rglob("*.epcb2")) if pcb_root.is_dir() else []
    pcb_summary = _parse_pcb_files(epcb2_files, components)

    nets: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for ref, comp in sorted(components.items()):
        for pnum, pinst in sorted(comp.pins.items(), key=lambda kv: _pin_sort_key(kv[0])):
            if pinst.net:
                nets[pinst.net].append((ref, pnum, pinst.name))

    power_rails = sorted(n for n in nets if _is_power_net(n))
    ground_nets = sorted(n for n in nets if _is_ground_net(n))

    comp_rails: dict[str, list[str]] = {
        ref: _infer_component_supply_rails(comp) for ref, comp in components.items()
    }

    mcu_candidates = _detect_mcu_candidates(components)
    if mcu_designator:
        if mcu_designator not in components:
            raise Eprj3ParseError(
                f"指定的 MCU 位号 '{mcu_designator}' 不存在于工程中。可用候选: {mcu_candidates or list(components.keys())[:10]}"
            )
        chosen_mcu: str | None = mcu_designator
    else:
        chosen_mcu = mcu_candidates[0] if mcu_candidates else None

    mcu_pins: list[McuPinSummary] = []
    mcu_part_name = ""
    mcu_package = ""
    mcu_lcsc_part = ""
    mcu_pcb_loc: PcbPlacementInfo | None = None

    if chosen_mcu:
        mcu_comp = components[chosen_mcu]
        mcu_part_name = mcu_comp.part_name
        mcu_package = mcu_comp.package
        mcu_lcsc_part = mcu_comp.lcsc_part
        mcu_pcb_loc = mcu_comp.pcb_placement

        # 若 PCB 坐标存在，计算全板各元件相对于主控中心的距离与八向扇出方位
        if mcu_pcb_loc:
            for ref, comp in components.items():
                if comp.pcb_placement and ref != chosen_mcu:
                    dx = comp.pcb_placement.x_mm - mcu_pcb_loc.x_mm
                    dy = comp.pcb_placement.y_mm - mcu_pcb_loc.y_mm
                    comp.pcb_placement.distance_to_mcu_mm = round(math.hypot(dx, dy), 2)
                    comp.pcb_placement.sector_from_mcu = _compute_eight_way_sector(dx, dy)

        for pnum, pinst in sorted(mcu_comp.pins.items(), key=lambda kv: _pin_sort_key(kv[0])):
            net = pinst.net
            pname_upper = pinst.name.upper()
            if _is_ground_net(net) or pname_upper in ("VSS", "VSSA", "GND", "AGND", "PGND"):
                role = "gnd" if net else "floating"
            elif _is_power_net(net) or pname_upper in ("VDD", "VDDA", "VDDIO", "VBAT", "VDD3P3", "VDD_SPI"):
                role = "power" if net else "floating"
            elif net:
                role = "connected_io"
            elif pinst.no_connect:
                role = "explicit_nc"
            else:
                role = "floating"

            peers: list[PeerPinRef] = []
            passives: list[PullElement] = []
            sector_votes: list[str] = []

            if net and role == "connected_io":
                for peer_ref, peer_pnum, peer_pname in nets.get(net, []):
                    if peer_ref == chosen_mcu and peer_pnum == pnum:
                        continue
                    peer_comp = components[peer_ref]

                    if peer_ref.startswith(("R", "C")) and len(peer_comp.pins) == 2:
                        other_pins = [op for opnum, op in peer_comp.pins.items() if opnum != peer_pnum]
                        other_net = other_pins[0].net if other_pins else ""
                        if peer_ref.startswith("R"):
                            if _is_power_net(other_net):
                                pkind = "pull_up"
                            elif _is_ground_net(other_net):
                                pkind = "pull_down"
                            else:
                                pkind = "series_resistor"
                        else:
                            pkind = "decoupling_or_filter_cap"

                        passives.append(
                            PullElement(
                                designator=peer_ref,
                                kind=pkind,
                                value=peer_comp.value,
                                other_net=other_net,
                            )
                        )
                        if peer_comp.pcb_placement and peer_comp.pcb_placement.sector_from_mcu:
                            sector_votes.append(peer_comp.pcb_placement.sector_from_mcu)
                    else:
                        p_sec = peer_comp.pcb_placement.sector_from_mcu if peer_comp.pcb_placement else ""
                        p_dist = peer_comp.pcb_placement.distance_to_mcu_mm if peer_comp.pcb_placement else None
                        if p_sec:
                            # 主动外设芯片/连接器的扇出方向权重高于无源器件
                            sector_votes.extend([p_sec, p_sec])
                        peers.append(
                            PeerPinRef(
                                designator=peer_ref,
                                part_name=peer_comp.part_name,
                                pin_number=peer_pnum,
                                pin_name=peer_pname,
                                sheet_name=peer_comp.sheet_name,
                                supply_rails=comp_rails.get(peer_ref, []),
                                pcb_sector=p_sec,
                                pcb_distance_mm=p_dist,
                            )
                        )

            dom_sector = Counter(sector_votes).most_common(1)[0][0] if sector_votes else ""

            mcu_pins.append(
                McuPinSummary(
                    pin_number=pnum,
                    pin_name=pinst.name,
                    role=role,
                    net=net,
                    x=pinst.x,
                    y=pinst.y,
                    dominant_pcb_sector=dom_sector,
                    peers=peers,
                    passives=passives,
                )
            )

    cross_check: dict[str, Any] | None = None
    resolved_netlist: Path | None = None
    if netlist_path:
        resolved_netlist = Path(netlist_path).expanduser().resolve()
        if not resolved_netlist.is_file():
            raise Eprj3ParseError(f"指定的网表文件不存在: {resolved_netlist}")
    else:
        export_candidates = sorted((proj_dir / "exports").glob("*.net")) if (proj_dir / "exports").is_dir() else []
        if export_candidates:
            resolved_netlist = export_candidates[0]

    if resolved_netlist:
        cross_check = _cross_check_with_exported_netlist(components, resolved_netlist)

    return SemanticProject(
        project_name=project_name,
        eprj3_path=str(eprj3_file),
        sheets=sheets,
        total_components=len(components),
        total_nets=len(nets),
        power_rails=power_rails,
        ground_nets=ground_nets,
        mcu_candidates=mcu_candidates,
        primary_mcu=chosen_mcu,
        mcu_part_name=mcu_part_name,
        mcu_package=mcu_package,
        mcu_lcsc_part=mcu_lcsc_part,
        pcb_summary=pcb_summary,
        mcu_pcb_placement=mcu_pcb_loc,
        mcu_pins=mcu_pins,
        components=components,
        nets=dict(nets),
        netlist_cross_check=cross_check,
    )
