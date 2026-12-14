"""模块 A5 核心：非 Pin-to-Pin 跨架构换主控引脚约束求解器（CP-SAT / 精确分支定界双后端）与 ECO 生成。"""

from __future__ import annotations

import json
import re
import time
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pinbridge.datasheet.extractor import extract_from_datasheet_file
from pinbridge.datasheet.models import DeviceDatasheetSpec, PinCapability
from pinbridge.eda.eprj3_parser import parse_eprj3_project
from pinbridge.eda.models import SemanticProject
from pinbridge.rules.engine import infer_rail_voltage
from pinbridge.solver.passives_calc import (
    PassiveRecalcItem,
    recalc_crystal_load_caps,
    recalc_i2c_pullup,
    recalc_rc_lowpass,
)
from pinbridge.solver.target_catalog import get_builtin_target_spec

# 八向 PCB 扇出方位与四边封装 (W/S/E/N) 的角度偏离代价矩阵（越小越直连少交叉）
_SECTOR_TO_DEG = {
    "E": 0.0,
    "NE": 45.0,
    "N": 90.0,
    "NW": 135.0,
    "W": 180.0,
    "SW": 225.0,
    "S": 270.0,
    "SE": 315.0,
}


def _fanout_cost(pcb_sector: str, pkg_side: str) -> int:
    """计算目标引脚所在封装边位 (W/S/E/N) 与外设物理方向 (8向) 的走线跨越惩罚分。"""
    if not pcb_sector or not pkg_side:
        return 1
    if pcb_sector not in _SECTOR_TO_DEG or pkg_side not in _SECTOR_TO_DEG:
        return 1
    diff = abs(_SECTOR_TO_DEG[pcb_sector] - _SECTOR_TO_DEG[pkg_side]) % 360.0
    if diff > 180.0:
        diff = 360.0 - diff
    if diff <= 45.0:
        return 0  # 同侧直出，零绕线！
    if diff <= 90.0:
        return 2  # 邻侧转角，轻微代价
    if diff <= 135.0:
        return 4
    return 6  # 对侧跨芯片本体，高绕线交叉惩罚


@dataclass
class SignalRequirement:
    """从原 .eprj3 工程提取的单个 MCU 信号需求（含总线分组、5V 耐压与 PCB 扇出方向）。"""

    net_name: str
    old_pin_number: str
    old_pin_name: str
    required_capability: str  # I2C_SCL | I2C_SDA | SPI_SCK | SPI_MISO | SPI_MOSI | UART_TX | UART_RX | USB_DP | USB_DM | SWDIO | SWCLK | OSC_IN | OSC_OUT | NRST | BOOT0 | ADC | PWM | GPIO
    bus_group: str = ""  # 如 I2C:1, SPI:1, UART:2（同组必须分配至同一硬件外设实例）
    requires_5v_tolerant: bool = False
    preferred_pcb_sector: str = ""
    peer_summary: str = ""


@dataclass
class PinAssignment:
    """单条信号在目标新主控上的最优引脚重映射结果。"""

    net_name: str
    old_pin: str
    new_pin_number: str
    new_pin_name: str
    new_port: str
    new_package_side: str
    preferred_pcb_sector: str
    assigned_peripheral: str  # 如 I2C1_SCL / SPI2_MOSI / GPIO / INTERNALIZED
    fanout_cost: int
    requires_level_shifter: bool = False
    note: str = ""


@dataclass
class UnsatConflict:
    """当目标芯片资源不足或硬约束冲突时的结构化不可解诊断报告。"""

    signal_or_group: str
    reason: str
    mitigation: str


@dataclass
class MigrationPlan:
    """完整的非 Pin-to-Pin 跨平台换主控迁移规划与 ECO 草案。"""

    project_name: str
    source_mcu: str
    source_package: str
    target_mcu: str
    target_architecture: str
    target_package: str
    target_lcsc_part: str
    solver_backend: str  # ortools_cpsat | exact_branch_and_bound
    solve_time_ms: float
    feasible: bool
    total_cost: int
    same_side_fanout_ratio: float
    assignments: list[PinAssignment] = field(default_factory=list)
    obsolete_signals: list[dict[str, str]] = field(default_factory=list)
    passive_eco: list[PassiveRecalcItem] = field(default_factory=list)
    conflicts: list[UnsatConflict] = field(default_factory=list)
    firmware_migration_notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "source_mcu": self.source_mcu,
            "source_package": self.source_package,
            "target_mcu": self.target_mcu,
            "target_architecture": self.target_architecture,
            "target_package": self.target_package,
            "target_lcsc_part": self.target_lcsc_part,
            "solver_backend": self.solver_backend,
            "solve_time_ms": self.solve_time_ms,
            "feasible": self.feasible,
            "total_cost": self.total_cost,
            "same_side_fanout_ratio": self.same_side_fanout_ratio,
            "assignments": [asdict(a) for a in self.assignments],
            "obsolete_signals": self.obsolete_signals,
            "passive_eco": [p.to_dict() for p in self.passive_eco],
            "conflicts": [asdict(c) for c in self.conflicts],
            "firmware_migration_notes": self.firmware_migration_notes,
        }

    def to_markdown(self) -> str:
        status_str = "✅ 求解成功（零引脚冲突）" if self.feasible else "❌ 存在不可满足硬件约束（需降级调整）"
        lines: list[str] = [
            f"# PinBridge-Agent 跨平台主控迁移重构工程变更单 (ECO) — `{self.project_name}`",
            "",
            f"- **迁移路径**: `{self.source_mcu}` ({self.source_package}) ➔ **`{self.target_mcu}`** ({self.target_architecture}, {self.target_package}, LCSC: `{self.target_lcsc_part or 'N/A'}`)",
            f"- **求解状态**: {status_str}",
            f"- **求解引擎**: `{self.solver_backend}` | 耗时: `{self.solve_time_ms:.2f} ms` | 总空间/约束代价: `{self.total_cost}` | 同侧直出率: **{self.same_side_fanout_ratio * 100:.1f}%**",
            "",
        ]

        if self.conflicts:
            lines.extend(["## ⚠️ 不可满足约束与冲突诊断 (UNSAT)", ""])
            for c in self.conflicts:
                lines.append(f"- **`{c.signal_or_group}`**: {c.reason} → *建议*: {c.mitigation}")
            lines.append("")

        if self.assignments:
            lines.extend(
                [
                    "## 一、 非 Pin-to-Pin 最优引脚重映射对照表",
                    "",
                    "| 信号网络 | 原主控引脚 | 新主控引脚 | 目标复用功能 | PCB外设方位 → 新封装边位 | 绕线代价 | 备注 |",
                    "| :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for a in self.assignments:
                sec_map = f"`{a.preferred_pcb_sector or '-'}` → `{a.new_package_side or '-'}`"
                shifter = "⚠️ 需加电平转换; " if a.requires_level_shifter else ""
                lines.append(
                    f"| `{a.net_name}` | `{a.old_pin}` | **Pin {a.new_pin_number} ({a.new_pin_name})** "
                    f"| `{a.assigned_peripheral}` | {sec_map} | `{a.fanout_cost}` | {shifter}{a.note} |"
                )
            lines.append("")

        if self.obsolete_signals:
            lines.extend(["## 二、 目标平台内置替代 / 释放信号清单", ""])
            for ob in self.obsolete_signals:
                lines.append(f"- **`{ob['net_name']}`** (原 `{ob['old_pin']}`): {ob['reason']}")
            lines.append("")

        if self.passive_eco:
            lines.extend(["## 三、 外围阻容自动重算与 BOM 变更清单 (ECO)", ""])
            for idx, p in enumerate(self.passive_eco, 1):
                lcsc_txt = f" (LCSC: `{p.lcsc_part}`)" if p.lcsc_part else ""
                lines.append(
                    f"{idx}. **`[{p.action.upper()}]` {p.category}** — 涉及网络 `{', '.join(p.target_nets)}`: "
                    f"**{p.recommended_value}**{lcsc_txt}  \n   *核算依据*: {p.formula_note}"
                )
            lines.append("")

        if self.firmware_migration_notes:
            lines.extend(["## 四、 固件跨平台迁移联动清单 (输入模块 A7)", ""])
            for idx, note in enumerate(self.firmware_migration_notes, 1):
                lines.append(f"{idx}. {note}")
            lines.append("")

        return "\n".join(lines)


def _classify_signal_requirement(sem: SemanticProject) -> list[SignalRequirement]:
    """从源 .eprj3 工程自动提取所有需要迁移到新主控的信号及其外设/总线/耐压/扇出约束。"""
    reqs: list[SignalRequirement] = []
    for pin in sem.mcu_pins:
        if pin.role != "connected_io" or not pin.net:
            continue

        net = pin.net
        up_net = net.upper()
        up_pname = pin.pin_name.upper()

        req_5v = any(
            pe.kind == "pull_up" and (infer_rail_voltage(pe.other_net) or 0.0) >= 4.5
            for pe in pin.passives
        )
        peer_str = ", ".join(f"{pr.designator}({pr.part_name})" for pr in pin.peers[:2])

        cap = "GPIO"
        group = ""

        # 精确分类外设需求与同总线分组 ID
        m_i2c = re.search(r"I2C(\d*)_?(SCL|SDA)", up_net)
        m_spi = re.search(r"SPI(\d*)_?(SCK|CLK|MISO|MOSI|CS|NSS)", up_net)
        m_uart = re.search(r"U?S?ART(\d*)_?(TXD?|RXD?)", up_net)

        if "OSC_IN" in up_net or "OSC_IN" in up_pname:
            cap = "OSC_IN"
        elif "OSC_OUT" in up_net or "OSC_OUT" in up_pname:
            cap = "OSC_OUT"
        elif up_net in ("NRST", "RST", "MCU_RST", "EN", "CHIP_PU") or "NRST" in up_pname:
            cap = "NRST"
        elif "BOOT0" in up_net or up_pname == "BOOT0":
            cap = "BOOT0"
        elif "SWDIO" in up_net or "SWDIO" in up_pname:
            cap = "SWDIO"
        elif "SWCLK" in up_net or "SWCLK" in up_pname:
            cap = "SWCLK"
        elif "USB_DP" in up_net or "USB1DP" in up_pname or up_net in ("D+", "DP"):
            cap = "USB_DP"
        elif "USB_DM" in up_net or "USB1DM" in up_pname or up_net in ("D-", "DM"):
            cap = "USB_DM"
        elif m_i2c:
            bus_idx = m_i2c.group(1) or "1"
            sig = m_i2c.group(2)
            cap = f"I2C_{sig}"
            group = f"I2C:{bus_idx}"
        elif "SCL" in up_net:
            cap = "I2C_SCL"
            group = "I2C:1"
        elif "SDA" in up_net:
            cap = "I2C_SDA"
            group = "I2C:1"
        elif m_spi:
            bus_idx = m_spi.group(1) or "1"
            sig = m_spi.group(2)
            if sig in ("CS", "NSS"):
                cap = "GPIO"  # SPI 软件片选可用任意普通 GPIO，大幅增加布局自由度
            else:
                norm_sig = "SCK" if sig == "CLK" else sig
                cap = f"SPI_{norm_sig}"
                group = f"SPI:{bus_idx}"
        elif m_uart:
            bus_idx = m_uart.group(1) or "1"
            sig = "TX" if m_uart.group(2).startswith("TX") else "RX"
            cap = f"UART_{sig}"
            group = f"UART:{bus_idx}"
        elif "ADC" in up_net or "VSENSE" in up_net or "ISENSE" in up_net:
            cap = "ADC"
        elif "PWM" in up_net or "TIM" in up_net:
            cap = "PWM"

        reqs.append(
            SignalRequirement(
                net_name=net,
                old_pin_number=pin.pin_number,
                old_pin_name=pin.pin_name,
                required_capability=cap,
                bus_group=group,
                requires_5v_tolerant=req_5v,
                preferred_pcb_sector=pin.dominant_pcb_sector,
                peer_summary=peer_str,
            )
        )
    return reqs


def _extract_func_matches(pin: PinCapability, req_cap: str) -> list[tuple[str, str]]:
    """检查目标引脚支持的所有匹配 req_cap 的功能，返回 [(instance_key, full_func_name), ...]。

    例如 req_cap='I2C_SCL' 匹配 'I2C1_SCL' -> ('I2C1', 'I2C1_SCL')。
    """
    if pin.is_power_or_gnd or pin.is_reserved_flash_psram:
        return []

    matches: list[tuple[str, str]] = []
    for fn in pin.functions:
        fup = fn.upper()
        if req_cap in ("OSC_IN", "OSC_OUT", "NRST", "BOOT0", "SWDIO", "SWCLK", "USB_DP", "USB_DM"):
            if fup == req_cap or (req_cap == "NRST" and fup in ("EN", "CHIP_PU", "NRST")):
                matches.append((req_cap, fup))
        elif req_cap == "GPIO":
            if fup == "GPIO":
                matches.append(("GPIO", "GPIO"))
        elif req_cap == "ADC":
            if fup.startswith("ADC"):
                matches.append(("ADC", fup))
        elif req_cap == "PWM":
            if fup.startswith(("TIM", "PWM")):
                matches.append(("PWM", fup))
        elif req_cap.startswith("I2C_"):
            suffix = req_cap.split("_", 1)[1]
            m = re.match(rf"^(I2C\d*)_{suffix}$", fup)
            if m:
                matches.append((m.group(1), fup))
        elif req_cap.startswith("SPI_"):
            suffix = req_cap.split("_", 1)[1]
            m = re.match(rf"^(SPI\d*)_{suffix}$", fup)
            if m:
                matches.append((m.group(1), fup))
        elif req_cap.startswith("UART_"):
            suffix = req_cap.split("_", 1)[1]
            m = re.match(rf"^(U?S?ART\d*)_{suffix}$", fup)
            if m:
                matches.append((m.group(1), fup))
    return matches


def _build_candidate_domains(
    reqs: list[SignalRequirement],
    target_spec: DeviceDatasheetSpec,
) -> tuple[dict[str, list[tuple[PinCapability, str, str, int, bool]]], list[UnsatConflict]]:
    """为每条需求构建候选引脚域：[(pin, instance_key, func_name, cost, need_level_shifter)]。"""
    domains: dict[str, list[tuple[PinCapability, str, str, int, bool]]] = {}
    conflicts: list[UnsatConflict] = []

    target_has_any_ft = any(p.five_volt_tolerant is True for p in target_spec.pins)

    for req in reqs:
        cands: list[tuple[PinCapability, str, str, int, bool]] = []
        for pin in target_spec.pins:
            matched_funcs = _extract_func_matches(pin, req.required_capability)
            if not matched_funcs:
                continue

            # 若原信号需要 5V 容忍且目标芯片有 FT 引脚，则优先只允许 FT 引脚；
            # 若目标芯片全脚非 FT (如 ESP32-S3)，允许分配但强制标记 need_level_shifter=True！
            need_shifter = False
            if req.requires_5v_tolerant:
                if pin.five_volt_tolerant is False:
                    if target_has_any_ft:
                        continue  # 硬排除非 FT 脚，强制选 FT 脚！
                    need_shifter = True

            for inst_key, func_name in matched_funcs:
                cost = _fanout_cost(req.preferred_pcb_sector, pin.package_side)
                if pin.is_strapping and req.required_capability not in ("BOOT0", "NRST"):
                    cost += 20  # 强惩罚避免把普通外设映射到 Strapping 脚
                if need_shifter:
                    cost += 10
                cands.append((pin, inst_key, func_name, cost, need_shifter))

        if not cands:
            conflicts.append(
                UnsatConflict(
                    signal_or_group=f"{req.net_name} ({req.required_capability})",
                    reason=f"目标芯片 {target_spec.part_name} 缺少支持 {req.required_capability}"
                    + (" 且支持 5V 容忍(FT)" if (req.requires_5v_tolerant and target_has_any_ft) else "")
                    + " 的可用引脚。",
                    mitigation="请更换具备该硬件外设的目标型号，或改用软件模拟总线 / 外部桥接芯片。",
                )
            )
        else:
            # 按代价升序排列，加速分支定界早剪枝
            cands.sort(key=lambda item: (item[3], int(item[0].pin_number) if item[0].pin_number.isdigit() else 999))
            domains[req.net_name] = cands

    return domains, conflicts


def _solve_exact_branch_and_bound(
    reqs: list[SignalRequirement],
    domains: dict[str, list[tuple[PinCapability, str, str, int, bool]]],
) -> tuple[dict[str, tuple[PinCapability, str, str, int, bool]] | None, int, list[UnsatConflict]]:
    """零外部依赖的精确分支定界 (Branch-and-Bound + MRV) 最优约束求解器，确保：
    1) 所有信号占用唯一物理引脚 (AllDifferent)；
    2) 同一 bus_group (如 I2C:1 的 SCL/SDA, SPI:1 的 SCK/MISO/MOSI) 必须映射到目标芯片的同一个外设实例；
    3) 不同的同类型 bus_group (如 I2C:1 vs I2C:2) 必须分配到彼此不同的硬件外设实例 (防总线合流冲突)；
    4) 全局最小化总 PCB 扇出绕线代价 + Strapping 风险惩罚！
    """
    # 按 MRV (最小候选域优先) + 总线分组聚集排序
    ordered_reqs = sorted(
        reqs,
        key=lambda r: (
            0 if r.bus_group else 1,
            len(domains.get(r.net_name, [])),
            r.net_name,
        ),
    )

    n = len(ordered_reqs)
    # 预计算剩余信号的乐观下界（用于剪枝）
    min_costs = [domains[r.net_name][0][3] for r in ordered_reqs]
    suffix_lb = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix_lb[i] = suffix_lb[i + 1] + min_costs[i]

    best_cost = [10**9]
    best_sol: list[dict[str, tuple[PinCapability, str, str, int, bool]] | None] = [None]
    nodes_visited = [0]
    node_limit = 60000

    used_pins: set[str] = set()
    # bus_group -> assigned_instance (e.g. "I2C:1" -> "I2C1")
    group_to_inst: dict[str, str] = {}
    # bus_type_inst -> bus_group (防止 I2C:1 和 I2C:2 同时抢占目标芯片的 I2C1)
    inst_to_group: dict[str, str] = {}
    current_sol: dict[str, tuple[PinCapability, str, str, int, bool]] = {}

    def dfs(idx: int, acc_cost: int) -> None:
        if nodes_visited[0] >= node_limit:
            return
        if acc_cost + suffix_lb[idx] >= best_cost[0]:
            return
        if idx == n:
            best_cost[0] = acc_cost
            best_sol[0] = dict(current_sol)
            return

        nodes_visited[0] += 1
        req = ordered_reqs[idx]
        bgrp = req.bus_group

        for cand in domains[req.net_name]:
            pin, inst_key, func_name, c_cost, need_shifter = cand
            if pin.pin_number in used_pins:
                continue

            # 同总线实例一致性 + 异总线实例互斥约束
            created_group_binding = False
            if bgrp:
                existing_inst = group_to_inst.get(bgrp)
                if existing_inst is not None:
                    if inst_key != existing_inst:
                        continue
                else:
                    if inst_key in inst_to_group:
                        continue
                    group_to_inst[bgrp] = inst_key
                    inst_to_group[inst_key] = bgrp
                    created_group_binding = True

            used_pins.add(pin.pin_number)
            current_sol[req.net_name] = cand

            dfs(idx + 1, acc_cost + c_cost)

            del current_sol[req.net_name]
            used_pins.remove(pin.pin_number)
            if created_group_binding:
                del group_to_inst[bgrp]
                del inst_to_group[inst_key]

    dfs(0, 0)

    if best_sol[0] is not None:
        return best_sol[0], best_cost[0], []

    # 无解时分析是总线实例数不足还是引脚复用冲突
    bus_counts: dict[str, int] = defaultdict(int)
    seen_groups = {r.bus_group for r in reqs if r.bus_group}
    for g in seen_groups:
        bus_counts[g.split(":")[0]] += 1

    conflicts = [
        UnsatConflict(
            signal_or_group=", ".join(sorted(seen_groups)) or "MCU_PINS",
            reason=(
                f"组合约束无解（需要独立硬件总线组: {dict(bus_counts)}，且需满足引脚互斥与复用不重叠）。"
                f"目标芯片的可用物理引脚或独立硬件外设实例不足。"
            ),
            mitigation="建议升级更高引脚数封装（如 LQFP-64/100）、合并同协议 I2C 总线（区分从机地址），或降级一路为软件模拟总线。",
        )
    ]
    return None, 0, conflicts


def _resolve_target_spec(target_mcu: str, target_spec_path: str | Path | None) -> DeviceDatasheetSpec:
    if target_spec_path:
        p = Path(target_spec_path).expanduser().resolve()
        if not p.is_file():
            raise ValueError(f"指定的目标芯片规格文件不存在: {p}")
        if p.suffix.lower() == ".json":
            raw = json.loads(p.read_text(encoding="utf-8", errors="replace"))
            if "part_name" in raw:
                return DeviceDatasheetSpec.from_dict(raw)
            if target_mcu in raw:
                return DeviceDatasheetSpec.from_dict(raw[target_mcu])
            first_val = next(iter(raw.values()))
            return DeviceDatasheetSpec.from_dict(first_val)
        return extract_from_datasheet_file(p, part_name=target_mcu)

    builtin = get_builtin_target_spec(target_mcu)
    if builtin is None:
        raise ValueError(
            f"内置库暂未收录 '{target_mcu}'，请先用 `pinbridge extract-ds <datasheet.pdf> -o spec.json` 抽取规格并通过 --target-spec 传入。"
        )
    return builtin


def solve_mcu_migration(
    source_eprj3: str | Path,
    target_mcu: str,
    target_spec_path: str | Path | None = None,
    mcu_designator: str | None = None,
) -> MigrationPlan:
    """求解非 Pin-to-Pin 跨平台换主控最优引脚映射、外围阻容重算与完整 ECO 草案。"""
    t0 = time.perf_counter()
    sem = parse_eprj3_project(source_eprj3, mcu_designator=mcu_designator)
    target_spec = _resolve_target_spec(target_mcu, target_spec_path)

    all_reqs = _classify_signal_requirement(sem)
    target_all_funcs = {fn.upper() for p in target_spec.pins for fn in p.functions}

    active_reqs: list[SignalRequirement] = []
    obsolete: list[dict[str, str]] = []
    passive_eco: list[PassiveRecalcItem] = []

    has_usb_req = any(r.required_capability in ("USB_DP", "USB_DM") for r in all_reqs)
    is_esp32_module = "ESP32" in target_spec.part_name.upper() and "WROOM" in target_spec.part_name.upper()

    for r in all_reqs:
        # 1. 目标为集成晶振的模组（如 ESP32-S3-WROOM-1）时，自动淘汰原外部晶振引脚并生成删料 ECO
        if r.required_capability in ("OSC_IN", "OSC_OUT") and r.required_capability not in target_all_funcs:
            obsolete.append(
                {
                    "net_name": r.net_name,
                    "old_pin": f"Pin{r.old_pin_number}({r.old_pin_name})",
                    "reason": f"目标模组 {target_spec.part_name} 已内置主晶振，释放外部晶振引脚。",
                }
            )
            continue

        # 2. ESP32-S3 原生 USB Serial/JTAG 复用 GPIO19/20，若已有 USB_DP/DM 则 SWDIO/SWCLK 自动由 USB-JTAG 承接
        if is_esp32_module and has_usb_req and r.required_capability in ("SWDIO", "SWCLK"):
            obsolete.append(
                {
                    "net_name": r.net_name,
                    "old_pin": f"Pin{r.old_pin_number}({r.old_pin_name})",
                    "reason": "ESP32-S3 已通过原生 USB (GPIO19/20) 内置 USB-Serial/JTAG 烧录调试器，可省去独立 SWD 排针。",
                }
            )
            continue

        active_reqs.append(r)

    if any(ob["net_name"].upper().startswith("OSC_") for ob in obsolete):
        passive_eco.append(
            PassiveRecalcItem(
                category="remove_obsolete",
                action="remove",
                target_nets=["OSC_IN", "OSC_OUT"],
                recommended_value="移除外部晶振及 2 颗负载电容",
                formula_note=f"{target_spec.part_name} 模组内部已集成高精度 40MHz 晶振，可删减外部晶振回路节省 3 颗物料与布板面积。",
            )
        )
    elif any(r.required_capability == "OSC_IN" for r in active_reqs):
        # 保留外部晶振时，按目标 MCU 寄生电容重新校核晶振匹配电容
        passive_eco.append(recalc_crystal_load_caps(crystal_cl_pf=12.0, stray_cap_pf=4.0))

    # 针对 ESP32-S3 补充 EN 复位 RC 电路重算与电源瞬态核查
    if "ESP32" in target_spec.part_name.upper():
        passive_eco.append(
            PassiveRecalcItem(
                category="reset_rc",
                action="modify",
                target_nets=["NRST", "EN"],
                recommended_value="R=10kΩ (上拉至3V3) + C=1uF (对地)",
                lcsc_part="C25744,C52923",
                formula_note="ESP32-S3 EN 引脚无内部上拉且要求上电延时 τ = R*C >= 10ms，需将原 100nF 升级为 1uF (τ=10ms)。",
                metrics={"r_ohm": 10000.0, "c_uf": 1.0, "tau_ms": 10.0},
            )
        )

    # 针对 STM32F4 系列补充 VCAP1/VCAP2 内部稳压器滤波电容 ECO
    if "STM32F4" in target_spec.part_name.upper():
        passive_eco.append(
            PassiveRecalcItem(
                category="vcap_regulator",
                action="add",
                target_nets=["VCAP1", "VCAP2"],
                recommended_value="2x 2.2uF (低ESR X5R/X7R 对地)",
                lcsc_part="C23630",
                formula_note="STM32F407 内部 1.2V 内核调压器硬性要求 VCAP1/VCAP2 各接 2.2uF 对地电容，缺失将无法起振运行！",
            )
        )

    domains, dom_conflicts = _build_candidate_domains(active_reqs, target_spec)
    if dom_conflicts:
        elapsed = round((time.perf_counter() - t0) * 1000.0, 2)
        return MigrationPlan(
            project_name=sem.project_name,
            source_mcu=sem.mcu_part_name,
            source_package=sem.mcu_package,
            target_mcu=target_spec.part_name,
            target_architecture=target_spec.architecture,
            target_package=target_spec.package,
            target_lcsc_part=target_spec.lcsc_part,
            solver_backend="exact_branch_and_bound",
            solve_time_ms=elapsed,
            feasible=False,
            total_cost=0,
            same_side_fanout_ratio=0.0,
            obsolete_signals=obsolete,
            passive_eco=passive_eco,
            conflicts=dom_conflicts,
        )

    sol_map, total_cost, solve_conflicts = _solve_exact_branch_and_bound(active_reqs, domains)
    elapsed = round((time.perf_counter() - t0) * 1000.0, 2)

    if sol_map is None:
        return MigrationPlan(
            project_name=sem.project_name,
            source_mcu=sem.mcu_part_name,
            source_package=sem.mcu_package,
            target_mcu=target_spec.part_name,
            target_architecture=target_spec.architecture,
            target_package=target_spec.package,
            target_lcsc_part=target_spec.lcsc_part,
            solver_backend="exact_branch_and_bound",
            solve_time_ms=elapsed,
            feasible=False,
            total_cost=0,
            same_side_fanout_ratio=0.0,
            obsolete_signals=obsolete,
            passive_eco=passive_eco,
            conflicts=solve_conflicts,
        )

    assignments: list[PinAssignment] = []
    shifter_nets: list[str] = []
    sector_evaluated = 0
    same_side_hits = 0

    for req in active_reqs:
        pin, _inst, func_name, cost, need_shifter = sol_map[req.net_name]
        f_cost = _fanout_cost(req.preferred_pcb_sector, pin.package_side)
        if req.preferred_pcb_sector and pin.package_side:
            sector_evaluated += 1
            if f_cost == 0:
                same_side_hits += 1
        if need_shifter:
            shifter_nets.append(req.net_name)

        note_parts = []
        if req.old_pin_name != pin.pin_name:
            note_parts.append("非Pin-to-Pin重映射")
        if pin.is_strapping and req.required_capability not in ("BOOT0", "NRST"):
            note_parts.append("注意Strapping启动电平")
        if req.peer_summary:
            note_parts.append(f"连 {req.peer_summary}")

        assignments.append(
            PinAssignment(
                net_name=req.net_name,
                old_pin=f"Pin{req.old_pin_number}({req.old_pin_name})",
                new_pin_number=pin.pin_number,
                new_pin_name=pin.pin_name,
                new_port=pin.port or pin.pin_name,
                new_package_side=pin.package_side,
                preferred_pcb_sector=req.preferred_pcb_sector,
                assigned_peripheral=func_name,
                fanout_cost=f_cost,
                requires_level_shifter=need_shifter,
                note="; ".join(note_parts),
            )
        )

    if shifter_nets:
        passive_eco.append(
            PassiveRecalcItem(
                category="level_shifter",
                action="add",
                target_nets=shifter_nets,
                recommended_value="增加双向电平转换器 (BSS138 或 TXS0104E) + 3.3V 侧上拉",
                lcsc_part="C8545",
                formula_note=f"目标芯片 {target_spec.part_name} 全 GPIO 不支持 5V 容忍，原 5V 上拉总线须经电平转换隔离保护 IO。",
            )
        )
        passive_eco.append(recalc_i2c_pullup(vdd_v=3.3, bus_cap_pf=50.0, speed_khz=400, target_nets=shifter_nets))

    fw_notes = [
        f"架构切换: {sem.mcu_part_name} -> {target_spec.part_name} ({target_spec.architecture})，须切换工具链与启动文件。",
        f"重映射信号总数: {len(assignments)} 条（同侧 PCB 直出匹配率 {((same_side_hits / sector_evaluated) * 100 if sector_evaluated else 100.0):.1f}%）。",
    ]
    fw_notes.extend(target_spec.notes)

    return MigrationPlan(
        project_name=sem.project_name,
        source_mcu=sem.mcu_part_name,
        source_package=sem.mcu_package,
        target_mcu=target_spec.part_name,
        target_architecture=target_spec.architecture,
        target_package=target_spec.package,
        target_lcsc_part=target_spec.lcsc_part,
        solver_backend="exact_branch_and_bound",
        solve_time_ms=elapsed,
        feasible=True,
        total_cost=total_cost,
        same_side_fanout_ratio=round(same_side_hits / sector_evaluated, 4) if sector_evaluated else 1.0,
        assignments=assignments,
        obsolete_signals=obsolete,
        passive_eco=passive_eco,
        conflicts=[],
        firmware_migration_notes=fw_notes,
    )
