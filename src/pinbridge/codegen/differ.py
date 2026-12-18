"""硬件改版 (v1 -> v2) 语义 Diff 与嵌入式固件 Patch 自动同步引擎。"""

from __future__ import annotations

import difflib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pinbridge.codegen.generator import _infer_target_platform, render_board_pins_header
from pinbridge.eda.eprj3_parser import parse_eprj3_project


@dataclass
class SignalPinChange:
    change_type: str  # migrated_pin | added_signal | removed_signal | passive_changed
    net_name: str
    v1_pin: str
    v2_pin: str
    detail: str
    firmware_action: str


@dataclass
class BomComponentChange:
    change_type: str  # added | removed | part_changed
    designator: str
    v1_part: str
    v2_part: str
    detail: str


@dataclass
class ProjectDiffResult:
    v1_path: str
    v2_path: str
    mcu_v1: str
    mcu_v2: str
    signal_changes: list[SignalPinChange] = field(default_factory=list)
    bom_changes: list[BomComponentChange] = field(default_factory=list)
    firmware_patch: str = ""
    written_files: list[str] = field(default_factory=list)

    def has_changes(self) -> bool:
        return bool(self.signal_changes or self.bom_changes or self.firmware_patch)

    def to_dict(self) -> dict[str, Any]:
        return {
            "v1_path": self.v1_path,
            "v2_path": self.v2_path,
            "mcu_v1": self.mcu_v1,
            "mcu_v2": self.mcu_v2,
            "has_changes": self.has_changes(),
            "signal_changes": [asdict(x) for x in self.signal_changes],
            "bom_changes": [asdict(x) for x in self.bom_changes],
            "firmware_patch": self.firmware_patch,
            "written_files": self.written_files,
        }

    def to_markdown(self) -> str:
        lines: list[str] = [
            "# PinBridge-Agent 硬件改版 (v1 → v2) 软硬同步报告",
            "",
            f"- **基准工程 (v1)**: `{self.v1_path}` (`{self.mcu_v1}`)",
            f"- **新版工程 (v2)**: `{self.v2_path}` (`{self.mcu_v2}`)",
            f"- **MCU 引脚/网络变更数**: `{len(self.signal_changes)}` | **BOM 器件变更数**: `{len(self.bom_changes)}`",
            "",
        ]
        if not self.has_changes():
            lines.append("两版工程在 MCU 引脚拓扑与核心 BOM 上完全一致，固件无需改动。")
            return "\n".join(lines)

        lines.extend(["## 一、 MCU 引脚与信号拓扑变更（软件侧必改清单）", ""])
        if not self.signal_changes:
            lines.extend(["MCU 引脚映射无变化。", ""])
        else:
            for idx, sc in enumerate(self.signal_changes, 1):
                lines.append(f"### {idx}. `[{sc.change_type}]` 信号 `{sc.net_name}`")
                lines.append(f"- **引脚迁移**: `{sc.v1_pin or '(无)'}` → `{sc.v2_pin or '(已移除)'}`")
                lines.append(f"- **变更详情**: {sc.detail}")
                lines.append(f"- **固件同步动作**: {sc.firmware_action}")
                lines.append("")

        lines.extend(["## 二、 关键器件与无源电路 BOM 变更", ""])
        if not self.bom_changes:
            lines.extend(["元件清单无增删或换型。", ""])
        else:
            for bc in self.bom_changes:
                lines.append(f"- **`[{bc.change_type}]` {bc.designator}**: `{bc.v1_part or '-'}` → `{bc.v2_part or '-'}` ({bc.detail})")
            lines.append("")

        lines.extend(["## 三、 固件 `board_pins.h` 自动同步补丁 (Unified Diff)", ""])
        if self.firmware_patch:
            lines.extend(["```diff", self.firmware_patch.rstrip(), "```", ""])
        else:
            lines.extend(["`board_pins.h` 宏定义无变化。", ""])

        return "\n".join(lines)


def diff_eprj3_revisions(
    v1_path: str | Path,
    v2_path: str | Path,
    output_dir: str | Path | None = None,
    target_platform: str = "auto",
    mcu_designator: str | None = None,
) -> ProjectDiffResult:
    sem1 = parse_eprj3_project(target_path=v1_path, mcu_designator=mcu_designator)
    sem2 = parse_eprj3_project(target_path=v2_path, mcu_designator=mcu_designator)

    platform = _infer_target_platform(sem2.mcu_part_name or sem1.mcu_part_name, target_platform)
    sig1 = {p.net: p for p in sem1.mcu_pins if p.role == "connected_io" and p.net}
    sig2 = {p.net: p for p in sem2.mcu_pins if p.role == "connected_io" and p.net}

    signal_changes: list[SignalPinChange] = []
    for net in sorted(set(sig1.keys()) | set(sig2.keys())):
        p1, p2 = sig1.get(net), sig2.get(net)
        if p1 and p2:
            if p1.pin_number != p2.pin_number:
                signal_changes.append(
                    SignalPinChange(
                        change_type="migrated_pin",
                        net_name=net,
                        v1_pin=f"Pin{p1.pin_number}({p1.pin_name})",
                        v2_pin=f"Pin{p2.pin_number}({p2.pin_name})",
                        detail=f"信号 '{net}' 从 {p1.pin_name} 迁移至 {p2.pin_name}。",
                        firmware_action=f"同步 board_pins.h 宏，并检查 {p2.pin_name} 对应的外设复用通道(AF)/EXTI/DMA 绑定。",
                    )
                )
            else:
                pas1 = {(pe.designator, pe.kind, pe.value, pe.other_net) for pe in p1.passives}
                pas2 = {(pe.designator, pe.kind, pe.value, pe.other_net) for pe in p2.passives}
                if pas1 != pas2:
                    added_pas = pas2 - pas1
                    removed_pas = pas1 - pas2
                    parts_msg: list[str] = []
                    if added_pas:
                        parts_msg.append("新增无源配置 " + ", ".join(f"{r[0]}({r[1]}:{r[2]}->{r[3]})" for r in sorted(added_pas)))
                    if removed_pas:
                        parts_msg.append("移除无源配置 " + ", ".join(f"{r[0]}({r[1]}:{r[2]}->{r[3]})" for r in sorted(removed_pas)))
                    signal_changes.append(
                        SignalPinChange(
                            change_type="passive_changed",
                            net_name=net,
                            v1_pin=f"Pin{p1.pin_number}({p1.pin_name})",
                            v2_pin=f"Pin{p2.pin_number}({p2.pin_name})",
                            detail="；".join(parts_msg),
                            firmware_action="引脚号不变，若新增了外部上下拉可禁用软件内部弱上下拉。",
                        )
                    )
        elif p2 and not p1:
            signal_changes.append(
                SignalPinChange(
                    change_type="added_signal",
                    net_name=net,
                    v1_pin="",
                    v2_pin=f"Pin{p2.pin_number}({p2.pin_name})",
                    detail=f"v2 新增外设信号 '{net}' 连接至 {p2.pin_name}。",
                    firmware_action=f"在 BSP 初始化中新增 PIN_{net.upper()} 外设初始化。",
                )
            )
        elif p1 and not p2:
            signal_changes.append(
                SignalPinChange(
                    change_type="removed_signal",
                    net_name=net,
                    v1_pin=f"Pin{p1.pin_number}({p1.pin_name})",
                    v2_pin="",
                    detail=f"v2 移除了信号 '{net}'。",
                    firmware_action=f"清理旧引脚 {p1.pin_name} 驱动代码。",
                )
            )

    bom_changes: list[BomComponentChange] = []
    for ref in sorted(set(sem1.components.keys()) | set(sem2.components.keys())):
        c1, c2 = sem1.components.get(ref), sem2.components.get(ref)
        if c2 and not c1:
            bom_changes.append(
                BomComponentChange("added", ref, "", f"{c2.part_name} ({c2.value})", f"LCSC: {c2.lcsc_part or 'N/A'}, Sheet: {c2.sheet_name}")
            )
        elif c1 and not c2:
            bom_changes.append(BomComponentChange("removed", ref, f"{c1.part_name} ({c1.value})", "", f"原位于 {c1.sheet_name}"))
        elif c1 and c2 and (c1.part_name != c2.part_name or c1.value != c2.value):
            bom_changes.append(
                BomComponentChange("part_changed", ref, f"{c1.part_name} ({c1.value})", f"{c2.part_name} ({c2.value})", f"LCSC: {c1.lcsc_part} -> {c2.lcsc_part}")
            )

    h1_text, _, _ = render_board_pins_header(sem1, platform)
    h2_text, _, _ = render_board_pins_header(sem2, platform)
    patch_str = "".join(
        difflib.unified_diff(
            h1_text.splitlines(keepends=True),
            h2_text.splitlines(keepends=True),
            fromfile="a/board_pins.h",
            tofile="b/board_pins.h",
        )
    )

    res = ProjectDiffResult(
        v1_path=sem1.eprj3_path,
        v2_path=sem2.eprj3_path,
        mcu_v1=f"{sem1.primary_mcu}:{sem1.mcu_part_name}",
        mcu_v2=f"{sem2.primary_mcu}:{sem2.mcu_part_name}",
        signal_changes=signal_changes,
        bom_changes=bom_changes,
        firmware_patch=patch_str,
    )

    if output_dir:
        out_root = Path(output_dir).expanduser().resolve()
        out_root.mkdir(parents=True, exist_ok=True)
        md_file = out_root / "rev_diff_report.md"
        md_file.write_text(res.to_markdown(), encoding="utf-8")
        res.written_files.append(str(md_file))
        h_v2_file = out_root / "board_pins.v2.h"
        h_v2_file.write_text(h2_text, encoding="utf-8")
        res.written_files.append(str(h_v2_file))
        if patch_str:
            patch_file = out_root / "board_pins.patch"
            patch_file.write_text(patch_str, encoding="utf-8")
            res.written_files.append(str(patch_file))

    return res
