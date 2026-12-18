"""模块 A4 Agent：跨芯片手册联合审查（确定性定量裕量核算 + 多模型深度推理 + 平滑降级）。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pinbridge.datasheet import (
    DatasheetExtractError,
    DeviceDatasheetSpec,
    extract_board_specs_from_eprj3,
    extract_from_datasheet_file,
)
from pinbridge.eda.eprj3_parser import parse_eprj3_project
from pinbridge.eda.models import SemanticProject
from pinbridge.llm import LlmClient, LlmClientError, LlmConfig
from pinbridge.rules.engine import (
    AuditFinding,
    FixSuggestion,
    SEVERITY_ORDER,
    ThermalMarginItem,
    run_cross_datasheet_rules,
)

AUDIT_SYSTEM_PROMPT = """你是一名拥有 15 年量产经验的资深硬件首席架构师与嵌入式系统专家。
你将收到一份由确定性引擎从嘉立创 EDA `.eprj3` 工程提取的「全板语义拓扑 + PCB 空间布局」、全板芯片规格摘要、定量热降额/压差核算表以及确定性硬规则初筛结果。

【核心纪律】
1. 零幻觉铁律：严禁捏造任何不存在于输入 JSON 中的位号、引脚号、封装或网络名。
2. 防误报铁律（极其重要）：
   - 在判定任何网络（如 USB_CC1/CC2、NRST、BOOT0、I2C）缺少上下拉或滤波器件前，必须先核对 `mcu.pins[].passives` 和 `non_mcu_signal_nets` 中是否已经连接了对应的 R/C 器件！已存在则严禁误报。
   - 若两颗同型号 I2C 器件挂载在**不同的物理 I2C 总线**（如 I2C1 vs I2C2），它们物理隔离，严禁误报 I2C 地址冲突！
   - 不要重复照搬 `deterministic_findings` 里已经报出的完全相同问题，应聚焦于高阶跨器件系统级隐患。
3. 重点审查维度：
   - 电源树上电时序、大电流冲击与保护阈值匹配（例如保险丝保持电流 vs 负载峰值电流、退耦配置）；
   - 跨芯片接口防护与信号完整性（如热插拔接口 ESD/TVS 防护、SPI 片选复位高阻无上拉、晶振负载电容与起振裕量、高速/差分对布局约束）；
   - 首版硬件 Bring-up 关键测量与固件初始化注意事项。
4. 必须严格输出如下 JSON 格式（专业简练中文）：
{
  "overall_health_score": 0到100的整数,
  "executive_summary": "2~3句话总结整板设计成熟度、最核心裕量风险与整改优先级",
  "power_and_bus_review": [
    "电源树/上电时序/热裕量/总线拓扑评估要点1",
    "要点2"
  ],
  "ai_additional_findings": [
    {
      "rule_id": "AI_001",
      "severity": "CRITICAL 或 ERROR 或 WARNING 或 INFO",
      "category": "类别名称",
      "title": "简短标题",
      "detail": "带真实元件位号与网络的定量或定性工程分析",
      "location": "涉及位号与引脚/网络",
      "firmware_impact": "对嵌入式固件驱动的具体影响或规避方式",
      "fix_action_type": "manual_review 或 add_pullup 或 add_pulldown 或 swap_nets 或 rewire_net 或 replace_part",
      "fix_description": "可执行修复建议"
    }
  ],
  "bringup_checklist": [
    "首板上电与固件自检步骤1",
    "步骤2",
    "步骤3"
  ]
}
"""


@dataclass
class AuditReport:
    project_name: str
    eprj3_path: str
    mcu_designator: str | None
    mcu_part_name: str
    mcu_family: str
    loaded_datasheets: list[str]
    mode: str  # hybrid_llm | deterministic_offline | degraded_offline_on_llm_error
    llm_model: str | None
    llm_latency_ms: int | None
    llm_total_tokens: int | None
    llm_fallback_reason: str | None
    overall_health_score: int
    executive_summary: str
    thermal_margins: list[ThermalMarginItem] = field(default_factory=list)
    findings: list[AuditFinding] = field(default_factory=list)
    power_and_bus_review: list[str] = field(default_factory=list)
    bringup_checklist: list[str] = field(default_factory=list)

    def counts_by_severity(self) -> dict[str, int]:
        counts = {"CRITICAL": 0, "ERROR": 0, "WARNING": 0, "INFO": 0}
        for f in self.findings:
            counts[f.severity] = counts.get(f.severity, 0) + 1
        return counts

    def to_dict(self) -> dict[str, Any]:
        return {
            "project_name": self.project_name,
            "eprj3_path": self.eprj3_path,
            "mcu_designator": self.mcu_designator,
            "mcu_part_name": self.mcu_part_name,
            "mcu_family": self.mcu_family,
            "loaded_datasheets": self.loaded_datasheets,
            "mode": self.mode,
            "llm_metrics": {
                "model": self.llm_model,
                "latency_ms": self.llm_latency_ms,
                "total_tokens": self.llm_total_tokens,
                "fallback_reason": self.llm_fallback_reason,
            },
            "overall_health_score": self.overall_health_score,
            "severity_counts": self.counts_by_severity(),
            "executive_summary": self.executive_summary,
            "thermal_margins": [asdict(t) for t in self.thermal_margins],
            "power_and_bus_review": self.power_and_bus_review,
            "findings": [f.to_dict() for f in self.findings],
            "fix_plan": [
                {"rule_id": f.rule_id, "severity": f.severity, **asdict(f.fix_suggestion)}
                for f in self.findings
                if f.fix_suggestion is not None
            ],
            "bringup_checklist": self.bringup_checklist,
        }

    def to_markdown(self) -> str:
        counts = self.counts_by_severity()
        lines: list[str] = [
            f"# PinBridge-Agent 跨手册电气与热安全裕量审计报告 — `{self.project_name}`",
            "",
            f"- **工程文件**: `{self.eprj3_path}`",
            f"- **主控芯片**: `{self.mcu_designator or 'N/A'}` — `{self.mcu_part_name}` ({self.mcu_family})",
            f"- **已纳入规格书器件**: `{len(self.loaded_datasheets)}` 颗 ({', '.join(self.loaded_datasheets[:8])})",
            f"- **审计模式**: `{self.mode}`"
            + (
                f" | 模型: `{self.llm_model}` | 耗时: `{self.llm_latency_ms} ms` | Token: `{self.llm_total_tokens}`"
                if self.llm_model and self.llm_latency_ms is not None
                else ""
            ),
            f"- **综合健康度评分**: **{self.overall_health_score} / 100** "
            f"(🔴 CRITICAL: {counts['CRITICAL']} | 🟠 ERROR: {counts['ERROR']} | "
            f"🟡 WARNING: {counts['WARNING']} | 🔵 INFO: {counts['INFO']})",
            "",
        ]
        if self.llm_fallback_reason:
            lines.extend([f"> ⚠️ **自动降级说明**: {self.llm_fallback_reason}", ""])

        lines.extend(["## 一、 总体评估结论", "", self.executive_summary, ""])

        if self.thermal_margins:
            lines.extend(
                [
                    "## 二、 电源芯片热降额与压差定量核算表",
                    "",
                    "| 位号 | 型号 (封装) | 输入 → 输出 | 压差裕量 | θJA | 标称满载结温 (25°C) | 25°C 安全电流 | 55°C 工业安全电流 |",
                    "| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |",
                ]
            )
            for tm in self.thermal_margins:
                drop_txt = (
                    f"{tm.headroom_mv - tm.dropout_mv:+.0f}mV"
                    if tm.dropout_mv is not None
                    else f"{tm.headroom_mv:.0f}mV"
                )
                tj_txt = f"{tm.tj_at_rated_25c_c}°C / {tm.tj_max_c:g}°C" if tm.tj_at_rated_25c_c is not None else "N/A"
                lines.append(
                    f"| `{tm.designator}` | `{tm.part_name}` ({tm.package}) | `{tm.vin_net}({tm.vin_v}V)` → `{tm.vout_net}({tm.vout_v}V)` "
                    f"| {drop_txt} | {tm.theta_ja_c_per_w:g}°C/W | {tj_txt} | **{tm.safe_current_25c_ma} mA** | **{tm.safe_current_55c_ma} mA** |"
                )
            lines.append("")

        if self.power_and_bus_review:
            lines.extend(["## 三、 电源树与外设总线拓扑复核", ""])
            for item in self.power_and_bus_review:
                lines.append(f"- {item}")
            lines.append("")

        lines.extend(["## 四、 跨手册审查发现明细 (定量引擎 + AI 联合审查)", ""])
        if not self.findings:
            lines.append("未检出任何高危或警告项。")
        else:
            badge_map = {"CRITICAL": "🔴 CRITICAL", "ERROR": "🟠 ERROR", "WARNING": "🟡 WARNING", "INFO": "🔵 INFO"}
            for idx, f in enumerate(self.findings, 1):
                src_tag = "AI 深度推理" if f.source == "llm_agent" else "跨手册定量引擎"
                lines.append(f"### {idx}. [{badge_map.get(f.severity, f.severity)}] `{f.rule_id}` {f.title} *({src_tag})*")
                lines.append(f"- **定位**: `{f.location}`")
                lines.append(f"- **问题分析**: {f.detail}")
                if f.quantitative_metrics:
                    metrics_str = ", ".join(f"`{k}={v}`" for k, v in f.quantitative_metrics.items())
                    lines.append(f"- **定量核算指标**: {metrics_str}")
                if f.firmware_impact:
                    lines.append(f"- **固件协同影响**: {f.firmware_impact}")
                if f.fix_suggestion:
                    lines.append(
                        f"- **建议修复动作 (`{f.fix_suggestion.action_type}`)**: {f.fix_suggestion.description}"
                    )
                lines.append("")

        if self.bringup_checklist:
            lines.extend(["## 五、 首板 Bring-up 与固件调试清单", ""])
            for idx, step in enumerate(self.bringup_checklist, 1):
                lines.append(f"{idx}. {step}")
            lines.append("")

        return "\n".join(lines)


def _compute_heuristic_score(findings: list[AuditFinding]) -> int:
    score = 100
    for f in findings:
        if f.severity == "CRITICAL":
            score -= 25
        elif f.severity == "ERROR":
            score -= 12
        elif f.severity == "WARNING":
            score -= 5
    return max(0, min(100, score))


def _load_external_datasheets(
    datasheets_path: str | Path | None,
    board_specs: dict[str, DeviceDatasheetSpec],
) -> dict[str, DeviceDatasheetSpec]:
    """加载用户额外提供的 PDF/MD/TXT/JSON 芯片手册，并与工程内器件型号智能匹配覆盖。"""
    if not datasheets_path:
        return board_specs
    p = Path(datasheets_path).expanduser().resolve()
    if not p.exists():
        return board_specs

    files = [p] if p.is_file() else sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in (".json", ".pdf", ".md", ".txt"))
    merged = dict(board_specs)

    for f in files:
        try:
            if f.suffix.lower() == ".json":
                raw = json.loads(f.read_text(encoding="utf-8", errors="replace"))
                if isinstance(raw, dict) and "part_name" in raw:
                    sp = DeviceDatasheetSpec.from_dict(raw)
                    merged[sp.part_name] = sp
                elif isinstance(raw, dict):
                    for k, v in raw.items():
                        if isinstance(v, dict) and "part_name" in v:
                            merged[k] = DeviceDatasheetSpec.from_dict(v)
            else:
                sp = extract_from_datasheet_file(f)
                merged[sp.part_name] = sp
        except (DatasheetExtractError, json.JSONDecodeError, TypeError):
            continue

    # 模糊前缀对齐：若工程器件是 STM32F407VET6，而用户手册名为 STM32F407，将其映射关联
    for board_part in list(board_specs.keys()):
        if board_part in merged and merged[board_part].source != "eprj3_metadata":
            continue
        for ext_part, ext_sp in list(merged.items()):
            if ext_sp.source != "eprj3_metadata" and (
                ext_part.upper() in board_part.upper() or board_part.upper() in ext_part.upper()
            ):
                merged[board_part] = ext_sp
                break
    return merged


def _build_llm_context(
    sem: SemanticProject,
    board_specs: dict[str, DeviceDatasheetSpec],
    rule_findings: list[AuditFinding],
    thermal_items: list[ThermalMarginItem],
) -> str:
    base = sem.to_compact_dict(include_all_components=False)

    ic_control_pins: dict[str, list[dict[str, str]]] = {}
    for ref, comp in sorted(sem.components.items()):
        if ref == sem.primary_mcu or not ref.startswith(("U", "IC", "USB", "Y", "F")):
            continue
        pin_items: list[dict[str, str]] = []
        for pnum, pinst in comp.pins.items():
            if any(pinst.net.startswith(pfx) for pfx in ("L_ROW", "R_ROW", "L_COM", "R_COM")):
                continue
            pin_items.append(
                {
                    "pin": pnum,
                    "name": pinst.name,
                    "net": pinst.net or ("NC" if pinst.no_connect else "FLOATING"),
                }
            )
        ic_control_pins[ref] = pin_items

    # 补充未直连 MCU 的外设信号网络（如 USB_CC1/CC2、USB_DP_RAW 等），彻底消除盲区误报
    mcu_nets = {p.net for p in sem.mcu_pins if p.net}
    non_mcu_signal_nets: dict[str, list[str]] = {}
    for net_name, members in sorted(sem.nets.items()):
        if net_name in mcu_nets or net_name in sem.ground_nets or net_name in sem.power_rails:
            continue
        if any(net_name.startswith(pfx) for pfx in ("L_ROW", "R_ROW", "L_COM", "R_COM")):
            continue
        desc_list: list[str] = []
        for ref, pnum, pname in members:
            comp = sem.components[ref]
            if ref.startswith(("R", "C", "F", "L")) and len(comp.pins) == 2:
                other = [op.net for opnum, op in comp.pins.items() if opnum != pnum]
                other_net = other[0] if other else ""
                desc_list.append(f"{ref}.{pnum}({comp.value} -> {other_net})")
            else:
                desc_list.append(f"{ref}.{pnum}({comp.part_name}:{pname})")
        non_mcu_signal_nets[net_name] = desc_list

    def _strip_empty(obj: Any) -> Any:
        if isinstance(obj, dict):
            return {k: _strip_empty(v) for k, v in obj.items() if v not in (None, "", [], {})}
        if isinstance(obj, list):
            return [_strip_empty(v) for v in obj if v not in (None, "", [], {})]
        return obj

    spec_brief = {
        name: _strip_empty({
            "role": sp.role,
            "package": sp.package,
            "electrical": asdict(sp.electrical),
        })
        for name, sp in board_specs.items()
    }

    context_obj = _strip_empty({
        "semantic_topology": base,
        "board_datasheet_specs": spec_brief,
        "thermal_margin_calculations": [asdict(t) for t in thermal_items],
        "peripheral_ic_control_pins": ic_control_pins,
        "non_mcu_signal_nets": non_mcu_signal_nets,
        "deterministic_findings": [f.to_dict() for f in rule_findings],
    })
    return json.dumps(context_obj, ensure_ascii=False, separators=(",", ":"))


def run_full_audit(
    target_path: str | Path,
    mcu_designator: str | None = None,
    datasheets_path: str | Path | None = None,
    offline: bool = False,
    model_override: str | None = None,
    base_url_override: str | None = None,
    api_key_override: str | None = None,
    env_file: Path | None = None,
) -> AuditReport:
    """执行「全板解析 -> 多源芯片手册加载 -> 定量电气/热裕量核算 -> 多模型联合审计」全流水线。"""
    sem = parse_eprj3_project(target_path=target_path, mcu_designator=mcu_designator)
    board_specs = extract_board_specs_from_eprj3(target_path, use_llm=False)
    board_specs = _load_external_datasheets(datasheets_path, board_specs)

    mcu_family, det_findings, thermal_items = run_cross_datasheet_rules(sem, board_specs)
    family_name = mcu_family.display_name if mcu_family else (
        board_specs[sem.mcu_part_name].architecture if sem.mcu_part_name in board_specs else "Generic MCU"
    )
    loaded_names = sorted(board_specs.keys())
    heuristic_score = _compute_heuristic_score(det_findings)

    if offline:
        return AuditReport(
            project_name=sem.project_name,
            eprj3_path=sem.eprj3_path,
            mcu_designator=sem.primary_mcu,
            mcu_part_name=sem.mcu_part_name,
            mcu_family=family_name,
            loaded_datasheets=loaded_names,
            mode="deterministic_offline",
            llm_model=None,
            llm_latency_ms=None,
            llm_total_tokens=None,
            llm_fallback_reason=None,
            overall_health_score=heuristic_score,
            executive_summary=(
                f"已完成跨手册离线定量电气与热裕量审查，共纳入 {len(loaded_names)} 颗器件规格、"
                f"扫描 {sem.total_components} 颗元件与 {sem.total_nets} 条网络，检出 {len(det_findings)} 项关注点。"
            ),
            thermal_margins=thermal_items,
            findings=det_findings,
        )

    try:
        cfg = LlmConfig.from_env(
            env_file=env_file,
            model_override=model_override,
            base_url_override=base_url_override,
            api_key_override=api_key_override,
        )
        client = LlmClient(cfg)
        user_prompt = _build_llm_context(sem, board_specs, det_findings, thermal_items)
        llm_json, meta = client.chat_json(system_prompt=AUDIT_SYSTEM_PROMPT, user_prompt=user_prompt)
    except LlmClientError as exc:
        return AuditReport(
            project_name=sem.project_name,
            eprj3_path=sem.eprj3_path,
            mcu_designator=sem.primary_mcu,
            mcu_part_name=sem.mcu_part_name,
            mcu_family=family_name,
            loaded_datasheets=loaded_names,
            mode="degraded_offline_on_llm_error",
            llm_model=model_override,
            llm_latency_ms=None,
            llm_total_tokens=None,
            llm_fallback_reason=str(exc),
            overall_health_score=heuristic_score,
            executive_summary=f"LLM 在线推理不可用，已平滑降级至跨手册定量确定性引擎结果（共 {len(det_findings)} 项）。",
            thermal_margins=thermal_items,
            findings=det_findings,
        )

    merged_findings = list(det_findings)
    for raw_item in llm_json.get("ai_additional_findings") or []:
        if not isinstance(raw_item, dict):
            continue
        sev = str(raw_item.get("severity") or "INFO").upper()
        if sev not in SEVERITY_ORDER:
            sev = "INFO"
        fix_type = str(raw_item.get("fix_action_type") or "").strip()
        fix_desc = str(raw_item.get("fix_description") or "").strip()
        fix_obj = (
            FixSuggestion(action_type=fix_type, target_designator=sem.primary_mcu or "", description=fix_desc)
            if fix_type and fix_desc
            else None
        )
        merged_findings.append(
            AuditFinding(
                rule_id=str(raw_item.get("rule_id") or "AI_REVIEW"),
                severity=sev,
                category=str(raw_item.get("category") or "AI 跨器件系统审查"),
                title=str(raw_item.get("title") or "AI 补充审查项"),
                detail=str(raw_item.get("detail") or ""),
                location=str(raw_item.get("location") or (sem.primary_mcu or "")),
                firmware_impact=str(raw_item.get("firmware_impact") or ""),
                fix_suggestion=fix_obj,
                source="llm_agent",
            )
        )

    merged_findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.rule_id))
    raw_score = llm_json.get("overall_health_score")
    final_score = int(raw_score) if isinstance(raw_score, int) and 0 <= raw_score <= 100 else _compute_heuristic_score(merged_findings)

    return AuditReport(
        project_name=sem.project_name,
        eprj3_path=sem.eprj3_path,
        mcu_designator=sem.primary_mcu,
        mcu_part_name=sem.mcu_part_name,
        mcu_family=family_name,
        loaded_datasheets=loaded_names,
        mode="hybrid_llm",
        llm_model=meta.model,
        llm_latency_ms=meta.latency_ms,
        llm_total_tokens=meta.total_tokens,
        llm_fallback_reason=None,
        overall_health_score=final_score,
        executive_summary=str(llm_json.get("executive_summary") or "已完成跨手册定量核算与多模型联合审查。"),
        thermal_margins=thermal_items,
        findings=merged_findings,
        power_and_bus_review=[str(x) for x in (llm_json.get("power_and_bus_review") or [])],
        bringup_checklist=[str(x) for x in (llm_json.get("bringup_checklist") or [])],
    )
