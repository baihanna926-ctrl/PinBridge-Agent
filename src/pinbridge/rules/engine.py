"""模块 A4 核心：跨芯片手册电气与热安全裕量定量核算 + 嵌入式硬件逻辑审查引擎。"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

from pinbridge.datasheet.models import DeviceDatasheetSpec, PinCapability
from pinbridge.eda.models import ComponentInfo, McuPinSummary, SemanticProject
from pinbridge.rules.mcu_db import McuFamilySpec, match_mcu_spec

PORT_TOKEN_RE = re.compile(r"\b(P[A-I]\d{1,2}|GPIO\d{1,2}|IO\d{1,2}|BOOT0|BOOT1|NRST|CHIP_PU|EN)\b", re.IGNORECASE)
I2C_SIGNAL_RE = re.compile(r"(I2C|IIC|[_\b]SCL\d*|[_\b]SDA\d*)", re.IGNORECASE)
UART_TX_RE = re.compile(r"(^|[/_-])(U?S?ART\d*_?TXD?|TXD?\d*)($|[/_-])", re.IGNORECASE)
UART_RX_RE = re.compile(r"(^|[/_-])(U?S?ART\d*_?RXD?|RXD?\d*)($|[/_-])", re.IGNORECASE)

SEVERITY_ORDER = {"CRITICAL": 0, "ERROR": 1, "WARNING": 2, "INFO": 3}


@dataclass
class FixSuggestion:
    """可供 EDA CLI 自动修复模块 (A6) 消费的结构化修复动作。"""

    action_type: str  # set_no_connect | add_pullup | add_pulldown | swap_nets | rewire_net | replace_part | manual_review
    target_designator: str
    target_pin: str = ""
    target_net: str = ""
    params: dict[str, Any] = field(default_factory=dict)
    description: str = ""


@dataclass
class AuditFinding:
    """单条跨手册电气/热裕量或逻辑审查发现项。"""

    rule_id: str
    severity: str  # CRITICAL | ERROR | WARNING | INFO
    category: str
    title: str
    detail: str
    location: str
    quantitative_metrics: dict[str, Any] = field(default_factory=dict)
    firmware_impact: str = ""
    fix_suggestion: FixSuggestion | None = None
    source: str = "cross_datasheet_engine"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class ThermalMarginItem:
    """单颗稳压器 (LDO/DC-DC) 的定量热降额核算明细。"""

    designator: str
    part_name: str
    package: str
    vin_net: str
    vin_v: float
    vout_net: str
    vout_v: float
    theta_ja_c_per_w: float
    tj_max_c: float
    rated_current_ma: float | None
    safe_current_25c_ma: float
    safe_current_55c_ma: float
    tj_at_rated_25c_c: float | None
    dropout_mv: float | None
    headroom_mv: float


def infer_rail_voltage(net_name: str) -> float | None:
    """从电源网络名精确解析标称电压值 (V)，如 3V3 -> 3.3, 5V/VBUS -> 5.0, 1V8 -> 1.8, +12V -> 12.0。"""
    if not net_name:
        return None
    up = net_name.strip().upper()
    if up in ("GND", "AGND", "DGND", "PGND", "VSS", "VSSA"):
        return 0.0
    if "VBUS" in up:
        return 5.0
    if "VBAT" in up:
        return 3.7
    # 匹配 3V3 / 1V8 / 2V5
    m_xv = re.search(r"(?:^|[+_\-])(\d+)V(\d+)(?:$|[_\-])", up)
    if m_xv:
        return float(f"{m_xv.group(1)}.{m_xv.group(2)}")
    # 匹配 3.3V / 5V / 12V / +24V
    m_fv = re.search(r"(?:^|[+_\-])(\d+(?:\.\d+)?)V(?:$|[_\-])", up)
    if m_fv:
        return float(m_fv.group(1))
    return None


def _extract_port_tokens(pin_name: str) -> list[str]:
    return [m.group(1).upper() for m in PORT_TOKEN_RE.finditer(pin_name or "")]


def _lookup_pin_ds_cap(
    mcu_ds: DeviceDatasheetSpec | None,
    pin: McuPinSummary,
) -> PinCapability | None:
    if not mcu_ds or not mcu_ds.pins:
        return None
    for cp in mcu_ds.pins:
        if cp.pin_number == pin.pin_number:
            return cp
    tokens = set(_extract_port_tokens(pin.pin_name))
    if tokens:
        for cp in mcu_ds.pins:
            if cp.port and cp.port.upper() in tokens:
                return cp
    return None


def _check_power_supply_and_thermal_margins(
    sem: SemanticProject,
    board_specs: dict[str, DeviceDatasheetSpec],
) -> tuple[list[AuditFinding], list[ThermalMarginItem]]:
    """跨手册定量核算：1) 每颗芯片供电电压越限检查；2) LDO 压差裕量与热降额结温定量计算。"""
    findings: list[AuditFinding] = []
    thermal_items: list[ThermalMarginItem] = []

    for ref, comp in sorted(sem.components.items()):
        ds = board_specs.get(comp.part_name)
        if not ds:
            continue
        elec = ds.electrical

        # 收集该器件实际接入的电源轨电压
        connected_rails: list[tuple[str, str, float]] = []  # (pin_name, net_name, voltage)
        for p in comp.pins.values():
            if not p.net or p.net in sem.ground_nets:
                continue
            v = infer_rail_voltage(p.net)
            if v is not None and v > 0:
                connected_rails.append((p.name, p.net, v))

        # 1. 稳压器 (LDO) 热降额与压差定量核算
        if ds.role == "power_regulator":
            vin_candidates = [
                (net, v)
                for pname, net, v in connected_rails
                if any(k in pname.upper() for k in ("IN", "VIN", "VDD"))
                and not any(k in pname.upper() for k in ("OUT", "VOUT", "EN", "CE"))
            ]
            vout_candidates = [
                (net, v)
                for pname, net, v in connected_rails
                if any(k in pname.upper() for k in ("OUT", "VOUT"))
            ]
            # 若符号引脚名为数字（如 1/5），则按最高电压为 Vin、最低非零电压为 Vout 推断
            if not vin_candidates or not vout_candidates:
                unique_rails = sorted({(net, v) for _, net, v in connected_rails}, key=lambda x: x[1])
                if len(unique_rails) >= 2:
                    vout_candidates = [unique_rails[0]]
                    vin_candidates = [unique_rails[-1]]

            if vin_candidates and vout_candidates:
                vin_net, vin_v = vin_candidates[0]
                vout_net, vout_v = vout_candidates[0]
                v_drop_actual_v = vin_v - vout_v
                headroom_mv = round(v_drop_actual_v * 1000.0, 1)

                # (a) 输入耐压越限检查
                if elec.vdd_max_v is not None and vin_v > elec.vdd_max_v:
                    findings.append(
                        AuditFinding(
                            rule_id="R012_REGULATOR_VIN_OVER_VOLTAGE",
                            severity="CRITICAL",
                            category="电源安全裕量",
                            title=f"稳压器 {ref} ({comp.part_name}) 输入电压 {vin_v}V 超过手册上限 {elec.vdd_max_v}V",
                            detail=(
                                f"{ref} 输入端连接至网络 '{vin_net}' ({vin_v}V)，已超出器件手册额定最大输入电压 "
                                f"{elec.vdd_max_v}V (+{round(vin_v - elec.vdd_max_v, 2)}V)，存在直接击穿烧毁风险！"
                            ),
                            location=f"{ref} ({vin_net} -> {vout_net})",
                            quantitative_metrics={"vin_v": vin_v, "vdd_max_v": elec.vdd_max_v},
                        )
                    )

                # (b) LDO 压差裕量核算
                if elec.dropout_mv is not None:
                    margin_mv = headroom_mv - elec.dropout_mv
                    if margin_mv < 150.0:
                        sev = "CRITICAL" if margin_mv < 0 else "WARNING"
                        findings.append(
                            AuditFinding(
                                rule_id="R010_LDO_DROPOUT_HEADROOM",
                                severity=sev,
                                category="电源压差裕量",
                                title=f"LDO {ref} ({comp.part_name}) 输入-输出压差裕量不足 ({margin_mv:+.0f}mV)",
                                detail=(
                                    f"{ref} 当前压差 Vin({vin_v}V) - Vout({vout_v}V) = {headroom_mv:.0f}mV，"
                                    f"手册标称压差 Vdrop = {elec.dropout_mv:.0f}mV，剩余裕量仅 {margin_mv:+.0f}mV（建议 ≥ 200mV）。"
                                ),
                                location=f"{ref} ({vin_net} -> {vout_net})",
                                quantitative_metrics={
                                    "headroom_mv": headroom_mv,
                                    "dropout_mv": elec.dropout_mv,
                                    "margin_mv": round(margin_mv, 1),
                                },
                            )
                        )

                # (c) LDO 封装热阻与热降额结温定量核算
                theta_ja = elec.theta_ja_c_per_w
                tj_max = elec.tj_max_c or 125.0
                if theta_ja and theta_ja > 0 and v_drop_actual_v > 0:
                    # 保留 25°C 结温安全裕量（保守工程降额标准 Tj_safe = Tj_max - 25°C）
                    tj_safe = max(85.0, tj_max - 25.0)
                    p_max_25c = (tj_safe - 25.0) / theta_ja
                    p_max_55c = max(0.0, (tj_safe - 55.0) / theta_ja)
                    i_safe_25_ma = round((p_max_25c / v_drop_actual_v) * 1000.0, 1)
                    i_safe_55_ma = round((p_max_55c / v_drop_actual_v) * 1000.0, 1)

                    tj_rated_25c: float | None = None
                    if elec.max_output_current_ma:
                        p_rated = v_drop_actual_v * (elec.max_output_current_ma / 1000.0)
                        tj_rated_25c = round(25.0 + p_rated * theta_ja, 1)

                    thermal_items.append(
                        ThermalMarginItem(
                            designator=ref,
                            part_name=comp.part_name,
                            package=comp.package,
                            vin_net=vin_net,
                            vin_v=vin_v,
                            vout_net=vout_net,
                            vout_v=vout_v,
                            theta_ja_c_per_w=theta_ja,
                            tj_max_c=tj_max,
                            rated_current_ma=elec.max_output_current_ma,
                            safe_current_25c_ma=i_safe_25_ma,
                            safe_current_55c_ma=i_safe_55_ma,
                            tj_at_rated_25c_c=tj_rated_25c,
                            dropout_mv=elec.dropout_mv,
                            headroom_mv=headroom_mv,
                        )
                    )

                    if tj_rated_25c is not None and tj_rated_25c > tj_max:
                        findings.append(
                            AuditFinding(
                                rule_id="R009_THERMAL_DERATING_MARGIN",
                                severity="WARNING",
                                category="热降额安全裕量",
                                title=(
                                    f"LDO {ref} ({comp.part_name}, {comp.package}) 存在显著热降额："
                                    f"满载结温 {tj_rated_25c}°C > {tj_max}°C"
                                ),
                                detail=(
                                    f"在 {vin_net}({vin_v}V) → {vout_net}({vout_v}V)（压差 {v_drop_actual_v:.2f}V）且封装热阻 "
                                    f"θJA={theta_ja:g}°C/W 条件下：若跑满标称电流 {elec.max_output_current_ma:g}mA，耗散功率 "
                                    f"{v_drop_actual_v * elec.max_output_current_ma / 1000.0:.2f}W 将使结温升至 {tj_rated_25c}°C（远超上限 {tj_max}°C）。"
                                    f"保留 25°C 安全裕量后，25°C 室温安全持续电流上限约 {i_safe_25_ma}mA，55°C 机壳温升环境下仅约 {i_safe_55_ma}mA。"
                                ),
                                location=f"{ref} ({comp.package}, {vin_net} -> {vout_net})",
                                quantitative_metrics={
                                    "vin_v": vin_v,
                                    "vout_v": vout_v,
                                    "theta_ja_c_per_w": theta_ja,
                                    "tj_max_c": tj_max,
                                    "tj_at_rated_25c_c": tj_rated_25c,
                                    "safe_current_25c_ma": i_safe_25_ma,
                                    "safe_current_55c_ma": i_safe_55_ma,
                                },
                                firmware_impact="若 3V3 负载峰值（如 Wi-Fi 发射或大电流外设）超过热降额上限，LDO 将触发热关断导致主控随机重启。",
                                fix_suggestion=FixSuggestion(
                                    action_type="replace_part",
                                    target_designator=ref,
                                    params={"suggested_packages": ["SOT-89", "SOT-223", "Buck DC-DC"]},
                                    description=f"确认 {vout_net} 峰值负载 ≤ {i_safe_55_ma}mA；若超出则更换 SOT-89/SOT-223 封装 LDO 或高效率 Buck DC-DC。",
                                ),
                            )
                        )
            continue

        # 2. 非稳压类主动芯片（MCU / 传感器 / 驱动 IC）供电轨电压范围定量检查
        if ds.role in ("mcu", "sensor", "driver") and (elec.vdd_min_v is not None or elec.vdd_max_v is not None):
            power_pin_voltages = []
            for pname, net, v in connected_rails:
                p_up = pname.upper()
                if not p_up or any(k in p_up for k in ("VCC", "VDD", "VIN", "VDDA", "VDDIO", "VBAT")):
                    power_pin_voltages.append((pname or "PWR", net, v))
            for pname, net, v in power_pin_voltages:
                if elec.vdd_max_v is not None and v > elec.vdd_max_v + 0.05:
                    findings.append(
                        AuditFinding(
                            rule_id="R012_IC_SUPPLY_OVER_VOLTAGE",
                            severity="CRITICAL",
                            category="电源域越限",
                            title=f"芯片 {ref} ({comp.part_name}) 供电脚 {pname} 接入 {net}({v}V) 超过上限 {elec.vdd_max_v}V",
                            detail=(
                                f"手册规定 {comp.part_name} 工作电压上限为 {elec.vdd_max_v}V，"
                                f"但原理图将其供电脚 {pname} 连接到了 {net} ({v}V)，超压 +{v - elec.vdd_max_v:.2f}V，上电即烧毁！"
                            ),
                            location=f"{ref}.{pname} -> {net}",
                            quantitative_metrics={"actual_v": v, "vdd_max_v": elec.vdd_max_v},
                            fix_suggestion=FixSuggestion(
                                action_type="rewire_net",
                                target_designator=ref,
                                target_net=net,
                                params={"from_rail": net, "to_rail": "3V3"},
                                description=f"立即将 {ref}.{pname} 从 {net} 改接至额定电压范围内的电源轨。",
                            ),
                        )
                    )
                elif elec.vdd_min_v is not None and v < elec.vdd_min_v - 0.05:
                    findings.append(
                        AuditFinding(
                            rule_id="R012_IC_SUPPLY_UNDER_VOLTAGE",
                            severity="ERROR",
                            category="电源域欠压",
                            title=f"芯片 {ref} ({comp.part_name}) 供电脚 {pname} 接入 {net}({v}V) 低于下限 {elec.vdd_min_v}V",
                            detail=f"手册要求最低供电电压 {elec.vdd_min_v}V，当前 {net} ({v}V) 欠压，芯片无法正常工作。",
                            location=f"{ref}.{pname} -> {net}",
                            quantitative_metrics={"actual_v": v, "vdd_min_v": elec.vdd_min_v},
                        )
                    )

    return findings, thermal_items


def _check_cross_voltage_domain_and_vih(
    sem: SemanticProject,
    mcu_family: McuFamilySpec | None,
    board_specs: dict[str, DeviceDatasheetSpec],
) -> list[AuditFinding]:
    """跨芯片手册双向电平核查：1) MCU 侧过压倒灌检查；2) 对端高电压外设 VIH 门限欠压检查！"""
    findings: list[AuditFinding] = []
    mcu_ref = sem.primary_mcu or "MCU"
    mcu_ds = board_specs.get(sem.mcu_part_name)
    mcu_vdd = (mcu_ds.electrical.vdd_nominal_v if mcu_ds and mcu_ds.electrical.vdd_nominal_v else None) or (
        mcu_family.io_voltage_v if mcu_family else 3.3
    )

    for pin in sem.mcu_pins:
        if pin.role != "connected_io":
            continue

        # 确定该引脚是否具备 5V 容忍 (优先取动态手册抽取结果，其次取内置芯片族表)
        pin_ds = _lookup_pin_ds_cap(mcu_ds, pin)
        tokens = _extract_port_tokens(pin.pin_name)
        is_ft: bool | None = pin_ds.five_volt_tolerant if pin_ds else None
        if is_ft is None and mcu_family:
            if mcu_family.all_pins_5v_tolerant:
                is_ft = True
            elif mcu_family.no_5v_tolerant_at_all:
                is_ft = False
            elif tokens:
                is_ft = any(tok in mcu_family.ft_port_names for tok in tokens)

        # 解析网络上拉电压与对端器件最高供电轨电压
        pullup_voltages: list[tuple[str, str, float]] = []
        for pe in pin.passives:
            if pe.kind == "pull_up":
                pv = infer_rail_voltage(pe.other_net)
                if pv is not None:
                    pullup_voltages.append((pe.designator, pe.other_net, pv))

        max_pullup_v = max((x[2] for x in pullup_voltages), default=0.0)

        high_v_peers: list[tuple[str, str, float, float | None]] = []  # (ref, part, peer_vdd, vih_min)
        seen_peer_refs: set[str] = set()
        net_upper = pin.net.upper()
        is_usb_diff_net = any(k in net_upper for k in ("USB_DP", "USB_DM", "USB_D+", "USB_D-", "USBDM", "USBDP"))
        for pr in pin.peers:
            if pr.designator in seen_peer_refs:
                continue
            # 跳过无源接插件（如 USB Type-C 座/排针）与 USB 3.3V 差分信号，避免把 VBUS 5V 误判为 CMOS 逻辑 VIH 门限
            ref_up = pr.designator.upper()
            part_up = pr.part_name.upper()
            if is_usb_diff_net or re.match(r"^(USB|J|CN|CON|H|P|SW|K)\d*$", ref_up) or "TYPE-C" in part_up:
                continue
            peer_vs = [v for r in pr.supply_rails if (v := infer_rail_voltage(r)) is not None]
            if not peer_vs:
                continue
            peer_v = max(peer_vs)
            if peer_v > mcu_vdd + 0.5:
                seen_peer_refs.add(pr.designator)
                peer_ds = board_specs.get(pr.part_name)
                vih_min: float | None = None
                if peer_ds and peer_ds.electrical.vih_min_v is not None:
                    vih_min = peer_ds.electrical.vih_min_v
                elif peer_ds and peer_ds.electrical.vih_vdd_ratio is not None:
                    vih_min = round(peer_v * peer_ds.electrical.vih_vdd_ratio, 2)
                else:
                    # 典型 5V CMOS 芯片（如 HT16K33A/74HC）标准门限 0.7 * VDD
                    vih_min = round(peer_v * 0.7, 2)
                high_v_peers.append((pr.designator, pr.part_name, peer_v, vih_min))

        # 情况 A：网络存在高于 MCU 供电域的上拉（如 5V 上拉接到 3.3V MCU）
        if max_pullup_v > mcu_vdd + 0.5:
            pu_desc = ", ".join(f"{d}->{n}({v}V)" for d, n, v in pullup_voltages if v > mcu_vdd + 0.5)
            abs_max = (mcu_ds.electrical.abs_max_io_v if mcu_ds and mcu_ds.electrical.abs_max_io_v else round(mcu_vdd + 0.3, 2))
            if is_ft is False:
                findings.append(
                    AuditFinding(
                        rule_id="R005_5V_OVER_VOLTAGE_HAZARD",
                        severity="CRITICAL",
                        category="跨电压域过压风险",
                        title=f"非 5V 容忍引脚 {pin.pin_name} 暴露于 {max_pullup_v}V 电平 ({pin.net})",
                        detail=(
                            f"主控 {mcu_ref} ({sem.mcu_part_name}) 引脚 {pin.pin_name} 不支持 5V 容忍（绝对最大耐压约 {abs_max}V），"
                            f"但网络 '{pin.net}' 上拉至高电压轨 ({pu_desc})，超压 +{max_pullup_v - abs_max:.2f}V，将经 ESD 二极管倒灌烧毁 IO！"
                        ),
                        location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name}) -> {pin.net}",
                        quantitative_metrics={
                            "bus_voltage_v": max_pullup_v,
                            "mcu_io_max_v": abs_max,
                            "overvoltage_v": round(max_pullup_v - abs_max, 2),
                        },
                        firmware_impact="硬件级过压损坏风险，必须更改上拉电压或插入双向电平转换电路（如 BSS138/TXS0102）。",
                        fix_suggestion=FixSuggestion(
                            action_type="rewire_net",
                            target_designator=pullup_voltages[0][0],
                            target_net=pin.net,
                            params={"from_rail": pullup_voltages[0][1], "to_rail": "3V3"},
                            description="改接 3V3 上拉或增加电平转换芯片。",
                        ),
                    )
                )
            elif is_ft is True:
                vih_info = ""
                if high_v_peers and high_v_peers[0][3]:
                    vih_req = high_v_peers[0][3]
                    vih_info = f"且满足对端 {high_v_peers[0][0]}({high_v_peers[0][2]}V) 的 VIH_min={vih_req}V 门限（裕量 +{max_pullup_v - vih_req:.2f}V）。"
                findings.append(
                    AuditFinding(
                        rule_id="R005_FT_5V_OPEN_DRAIN_CONSTRAINT",
                        severity="INFO",
                        category="跨电压域协同约束",
                        title=f"FT (5V 容忍) 引脚 {pin.pin_name} 跨压上拉至 {max_pullup_v}V ({pin.net})",
                        detail=(
                            f"经芯片规格核验 {mcu_ref}.{pin.pin_name} 具备 5V 容忍 (FT) 能力，网络 '{pin.net}' ({pu_desc}) 硬件合法；{vih_info}"
                        ),
                        location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name}) -> {pin.net}",
                        quantitative_metrics={"bus_voltage_v": max_pullup_v, "five_volt_tolerant": True},
                        firmware_impact="【固件强约束】该脚必须配置为开漏输出 (AF_OD/OUTPUT_OD) 且禁用内部上拉，严禁推挽输出高电平。",
                    )
                )

        # 情况 B：3.3V MCU 直连 5V 供电外设，但总线实际高电平仅为 3.3V -> 定量核查 VIH 高电平识别裕量！
        elif high_v_peers:
            effective_high_v = max(mcu_vdd, max_pullup_v)
            for peer_ref, peer_part, peer_vdd, vih_min in high_v_peers:
                if vih_min is not None and effective_high_v < vih_min:
                    deficit = round(vih_min - effective_high_v, 2)
                    findings.append(
                        AuditFinding(
                            rule_id="R011_CROSS_DOMAIN_VIH_DEFICIT",
                            severity="ERROR",
                            category="跨电压域电平裕量不足",
                            title=(
                                f"跨压逻辑高电平欠压：{mcu_vdd}V 信号 {pin.net} 低于 {peer_ref}({peer_vdd}V) 的 VIH 门限 {vih_min}V"
                            ),
                            detail=(
                                f"{mcu_ref}({mcu_vdd}V) 通过网络 '{pin.net}'（最高高电平 {effective_high_v}V）直接驱动 "
                                f"{peer_vdd}V 供电芯片 {peer_ref} ({peer_part})，低于其典型高电平识别门限 VIH_min={vih_min}V"
                                f"（差值 -{deficit}V），常温或电压跌落时极易出现通信丢包、误识别或无 ACK！"
                            ),
                            location=f"{mcu_ref}.Pin{pin.pin_number} -> {pin.net} -> {peer_ref}({peer_part})",
                            quantitative_metrics={
                                "driver_voh_v": effective_high_v,
                                "receiver_vdd_v": peer_vdd,
                                "receiver_vih_min_v": vih_min,
                                "margin_v": round(-deficit, 2),
                            },
                            firmware_impact="总线通信不稳定或概率性失败，软件无法通过调速完全规避。",
                            fix_suggestion=FixSuggestion(
                                action_type="manual_review",
                                target_designator=mcu_ref,
                                target_net=pin.net,
                                description="若 MCU 引脚支持 FT 开漏且为 I2C 可上拉至 5V，否则必须插入电平转换芯片 (如 74HCT/TXS0102/BSS138)。",
                            ),
                        )
                    )

    return findings


def _check_mcu_logic_and_buses(
    sem: SemanticProject,
    spec: McuFamilySpec | None,
    board_specs: dict[str, DeviceDatasheetSpec],
) -> list[AuditFinding]:
    """保留并融合全套嵌入式逻辑检查：悬空 NC、Strapping/BOOT/PSRAM、复位 RC、I2C 上拉、UART 交叉、Type-C CC。"""
    findings: list[AuditFinding] = []
    mcu_ref = sem.primary_mcu or "MCU"
    mcu_ds = board_specs.get(sem.mcu_part_name)
    has_debug_port = False
    floating_gpios: list[McuPinSummary] = []

    for pin in sem.mcu_pins:
        tokens = _extract_port_tokens(pin.pin_name)
        pname_upper = pin.pin_name.upper()
        pin_ds = _lookup_pin_ds_cap(mcu_ds, pin)

        if spec and any(k in pname_upper or k in (pin.net or "").upper() for k in spec.debug_pin_keywords):
            if pin.role == "connected_io":
                has_debug_port = True

        if pin.role == "floating":
            if any(k in pname_upper for k in ("BOOT0", "NRST", "CHIP_PU", "EN", "VDD", "VSS", "VBAT")):
                findings.append(
                    AuditFinding(
                        rule_id="R001_CRITICAL_FLOATING_PIN",
                        severity="CRITICAL",
                        category="电源/启动/复位",
                        title=f"关键控制/供电引脚 {pin.pin_name} (Pin {pin.pin_number}) 悬空",
                        detail=f"{mcu_ref} 的关键引脚 {pin.pin_name} 未连接任何网络，会导致无法启动、复位异常或供电缺失。",
                        location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name})",
                        firmware_impact="芯片上电无法正常进入复位释放或用户 Flash 启动流程。",
                    )
                )
            else:
                floating_gpios.append(pin)
            continue

        if pin.role != "connected_io":
            continue

        # 1. Flash/PSRAM 保留脚冲突（结合动态手册与内置库）
        if (pin_ds and pin_ds.is_reserved_flash_psram) or (
            spec and any(tok in spec.reserved_flash_psram_pins for tok in tokens)
        ):
            tok_hit = next((t for t in tokens if spec and t in spec.reserved_flash_psram_pins), pin.pin_name)
            reason = (
                spec.reserved_flash_psram_pins.get(tok_hit, "内部 Flash/PSRAM 保留总线占用")
                if spec
                else "内部 Flash/PSRAM 保留总线占用"
            )
            findings.append(
                AuditFinding(
                    rule_id="R003_FLASH_PSRAM_PIN_CLASH",
                    severity="ERROR",
                    category="存储总线冲突",
                    title=f"占用受限 Flash/PSRAM 引脚 {tok_hit} (网络 {pin.net})",
                    detail=f"{mcu_ref} 引脚 {pin.pin_name} 已连接外部网络 '{pin.net}'：{reason}。",
                    location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name}) -> {pin.net}",
                    firmware_impact="访问 Flash 或启用 PSRAM 时将触发 Cache Error / 硬件异常崩溃。",
                    fix_suggestion=FixSuggestion(
                        action_type="rewire_net",
                        target_designator=mcu_ref,
                        target_pin=pin.pin_number,
                        target_net=pin.net,
                        description=f"通过引脚重映射求解器将 {pin.net} 迁移至无冲突普通 GPIO。",
                    ),
                )
            )

        # 2. Strapping / BOOT 检查
        has_pu = any(pe.kind == "pull_up" for pe in pin.passives)
        has_pd = any(pe.kind == "pull_down" for pe in pin.passives)
        for tok in tokens:
            if tok == "BOOT0" and not has_pd and pin.net not in sem.ground_nets:
                findings.append(
                    AuditFinding(
                        rule_id="R002_BOOT0_MISSING_PULLDOWN",
                        severity="ERROR",
                        category="启动配置",
                        title=f"BOOT0 引脚缺少可靠下拉电阻 (网络 {pin.net})",
                        detail=f"网络 '{pin.net}' 未检测到对地(GND)下拉电阻，按键松开时将处于高阻悬空态导致启动随机跑飞。",
                        location=f"{mcu_ref}.Pin{pin.pin_number} (BOOT0) -> {pin.net}",
                        firmware_impact="上电采样 BOOT0 电平不确定，极易卡死在内置 Bootloader。",
                        fix_suggestion=FixSuggestion(
                            action_type="add_pulldown",
                            target_designator=mcu_ref,
                            target_pin=pin.pin_number,
                            target_net=pin.net,
                            params={"value": "10kΩ", "to_net": "GND"},
                            description=f"在 {pin.net} 与 GND 之间自动补充 10kΩ 下拉电阻。",
                        ),
                    )
                )
            elif tok in ("GPIO45", "IO45", "GPIO46", "IO46") and has_pu:
                findings.append(
                    AuditFinding(
                        rule_id="R002_STRAPPING_PULLUP_TRAP",
                        severity="CRITICAL",
                        category="Strapping 启动陷阱",
                        title=f"Strapping 引脚 {tok} 检测到高危外部上拉电阻",
                        detail=f"网络 '{pin.net}' 存在外部上拉，将改变芯片上电 Strapping 锁存状态（如 VDD_SPI 切为 1.8V 致无法启动）！",
                        location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name}) -> {pin.net}",
                        firmware_impact="模组上电变砖或无法从内部 Flash 正常引导。",
                    )
                )
            elif tok in ("GPIO0", "IO0") and has_pd:
                findings.append(
                    AuditFinding(
                        rule_id="R002_GPIO0_PULLDOWN_TRAP",
                        severity="ERROR",
                        category="Strapping 启动陷阱",
                        title="ESP32-S3 GPIO0 检测到外部固定下拉电阻",
                        detail="外部固定下拉将导致每次上电强制进入 Download Boot 下载模式，无法运行用户固件。",
                        location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name}) -> {pin.net}",
                    )
                )

        # 3. 复位引脚 RC 检查
        if spec and any(rk == pname_upper or pname_upper.startswith(rk + "/") for rk in spec.reset_pin_keywords):
            has_cap = any(pe.kind == "decoupling_or_filter_cap" for pe in pin.passives)
            if spec.requires_external_reset_pullup and not has_pu:
                findings.append(
                    AuditFinding(
                        rule_id="R004_RESET_MISSING_RC",
                        severity="CRITICAL",
                        category="复位可靠性",
                        title=f"{spec.family_id} 复位使能脚 ({pin.pin_name}) 缺失外部上拉电阻",
                        detail=f"{spec.family_id} 的 EN/CHIP_PU 无内部上拉，必须在 '{pin.net}' 外接 10kΩ 上拉至 3.3V 及延时电容。",
                        location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name}) -> {pin.net}",
                        fix_suggestion=FixSuggestion(
                            action_type="add_pullup",
                            target_designator=mcu_ref,
                            target_pin=pin.pin_number,
                            target_net=pin.net,
                            params={"value": "10kΩ", "to_net": "3V3"},
                            description=f"在复位网络 {pin.net} 补充 10kΩ 上拉至 3V3。",
                        ),
                    )
                )
            elif not has_cap:
                findings.append(
                    AuditFinding(
                        rule_id="R004_RESET_MISSING_CAP",
                        severity="WARNING",
                        category="复位抗干扰",
                        title=f"复位网络 {pin.net} 未检测到对地滤波/延时电容",
                        detail=f"建议在 {mcu_ref} 复位脚 '{pin.net}' 就近放置 100nF 对地电容以提升 ESD 抗扰度。",
                        location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name}) -> {pin.net}",
                    )
                )

    if floating_gpios:
        sample = ", ".join(f"Pin{p.pin_number}({p.pin_name})" for p in floating_gpios[:6])
        findings.append(
            AuditFinding(
                rule_id="R001_UNMARKED_UNUSED_PINS",
                severity="WARNING",
                category="工程规范/DRC",
                title=f"存在未标记 No-Connect (NC) 的悬空 MCU 引脚 ({len(floating_gpios)} 处)",
                detail=f"{sample} 等共 {len(floating_gpios)} 个引脚未连网络且未标 NC，将触发原理图 CHECKFLOATPIN 报错。",
                location=mcu_ref,
                fix_suggestion=FixSuggestion(
                    action_type="set_no_connect",
                    target_designator=mcu_ref,
                    params={"pins": [p.pin_number for p in floating_gpios]},
                    description="调用 lceda-pro CLI 批量标记未使用引脚为 No-Connect。",
                ),
            )
        )

    if spec and not has_debug_port:
        findings.append(
            AuditFinding(
                rule_id="R004_DEBUG_PORT_NOT_EXPOSED",
                severity="WARNING",
                category="可调试性",
                title=f"未检测到引出的 {spec.family_id} 调试/烧录接口",
                detail="主控调试口未连接至排针或 USB 接口，首版 Bring-up 可能面临无法烧录风险。",
                location=mcu_ref,
            )
        )

    # 4. I2C 上拉 & UART 交叉 & Type-C CC 5.1kΩ
    checked_i2c: set[str] = set()
    for pin in sem.mcu_pins:
        if pin.role != "connected_io" or not pin.net:
            continue
        peer_is_i2c = any(I2C_SIGNAL_RE.search(pr.pin_name) for pr in pin.peers)
        if (I2C_SIGNAL_RE.search(pin.net) or peer_is_i2c) and pin.net not in checked_i2c:
            checked_i2c.add(pin.net)
            if not any(pe.kind == "pull_up" for pe in pin.passives):
                findings.append(
                    AuditFinding(
                        rule_id="R006_I2C_MISSING_PULLUP",
                        severity="ERROR",
                        category="总线完整性",
                        title=f"I2C 总线信号 {pin.net} 缺失外部上拉电阻",
                        detail=f"I2C 为开漏总线，网络 '{pin.net}' 未检测到外部上拉电阻，将导致通信超时或总线锁死。",
                        location=f"{mcu_ref}.Pin{pin.pin_number} ({pin.pin_name}) -> {pin.net}",
                        fix_suggestion=FixSuggestion(
                            action_type="add_pullup",
                            target_designator=mcu_ref,
                            target_pin=pin.pin_number,
                            target_net=pin.net,
                            params={"value": "4.7kΩ", "to_net": "3V3"},
                            description=f"在 {pin.net} 与 3V3 之间自动补充 4.7kΩ 上拉电阻。",
                        ),
                    )
                )

        mcu_tx = bool(UART_TX_RE.search(pin.pin_name) or UART_TX_RE.search(pin.net))
        mcu_rx = bool(UART_RX_RE.search(pin.pin_name) or UART_RX_RE.search(pin.net))
        if mcu_tx or mcu_rx:
            for pr in pin.peers:
                if pr.designator.startswith(("H", "J", "P", "CN")):
                    continue
                peer_tx = bool(UART_TX_RE.search(pr.pin_name))
                peer_rx = bool(UART_RX_RE.search(pr.pin_name))
                if (mcu_tx and peer_tx) or (mcu_rx and peer_rx):
                    findings.append(
                        AuditFinding(
                            rule_id="R007_UART_TX_RX_NOT_CROSSED",
                            severity="ERROR",
                            category="串口连接极性",
                            title=f"UART 未交叉连接 ({'TX->TX' if mcu_tx else 'RX->RX'} 直连于 {pin.net})",
                            detail=f"{mcu_ref}.{pin.pin_name} 与 {pr.designator}.{pr.pin_name} 同向直连，无法正常通信且存在驱动冲突。",
                            location=f"{mcu_ref}.Pin{pin.pin_number} <-> {pr.designator}.Pin{pr.pin_number}",
                            fix_suggestion=FixSuggestion(
                                action_type="swap_nets",
                                target_designator=mcu_ref,
                                target_pin=pin.pin_number,
                                target_net=pin.net,
                                description=f"交换 {mcu_ref} 与 {pr.designator} 之间的 UART TX/RX 网络标号。",
                            ),
                        )
                    )

    for ref, comp in sem.components.items():
        if "TYPE-C" not in comp.part_name.upper() and not ref.upper().startswith("USB"):
            continue
        cc_pins = [p for p in comp.pins.values() if p.name.upper() in ("CC1", "CC2", "A5", "B5") or "CC" in p.name.upper()]
        if not cc_pins:
            continue
        cc_nets = {p.net for p in cc_pins if p.net}
        if len(cc_pins) >= 2 and len(cc_nets) == 1:
            findings.append(
                AuditFinding(
                    rule_id="R008_USB_TYPEC_CC_SHORTED",
                    severity="ERROR",
                    category="USB Type-C 供电合规",
                    title=f"{ref} 的 CC1 与 CC2 短接共用网络 ({next(iter(cc_nets))})",
                    detail="Type-C Sink 受电端 CC1/CC2 必须各自独立接 5.1kΩ 下拉至 GND。",
                    location=f"{ref} (Type-C)",
                )
            )
        for cp in cc_pins:
            if not cp.net:
                findings.append(
                    AuditFinding(
                        rule_id="R008_USB_TYPEC_CC_FLOATING",
                        severity="ERROR",
                        category="USB Type-C 供电合规",
                        title=f"{ref} 的 {cp.name or cp.number} 引脚悬空（C-to-C 线将无 5V 输出）",
                        detail=f"{ref} 引脚 {cp.number} 未接 5.1kΩ 对地电阻。",
                        location=f"{ref}.Pin{cp.number}",
                        fix_suggestion=FixSuggestion(
                            action_type="add_pulldown",
                            target_designator=ref,
                            target_pin=cp.number,
                            params={"value": "5.1kΩ", "to_net": "GND"},
                            description=f"为 {ref} 补充独立 5.1kΩ 下拉电阻至 GND。",
                        ),
                    )
                )

    return findings


def run_cross_datasheet_rules(
    sem: SemanticProject,
    board_specs: dict[str, DeviceDatasheetSpec],
) -> tuple[McuFamilySpec | None, list[AuditFinding], list[ThermalMarginItem]]:
    """执行全套跨芯片手册定量安全裕量核算 + 嵌入式硬件逻辑审查。"""
    mcu_family = match_mcu_spec(sem.mcu_part_name)
    findings: list[AuditFinding] = []

    pwr_findings, thermal_items = _check_power_supply_and_thermal_margins(sem, board_specs)
    findings.extend(pwr_findings)
    findings.extend(_check_cross_voltage_domain_and_vih(sem, mcu_family, board_specs))
    findings.extend(_check_mcu_logic_and_buses(sem, mcu_family, board_specs))

    findings.sort(key=lambda f: (SEVERITY_ORDER.get(f.severity, 9), f.rule_id))
    return mcu_family, findings, thermal_items
