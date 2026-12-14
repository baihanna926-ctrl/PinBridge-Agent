"""外围无源阻容自动重算引擎（晶振负载电容、I2C 上拉、DC-DC/ADC 分压、RC 滤波/复位延时）与立创 E24 基础库映射。"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from typing import Any

# 标准 E24 贴片电阻系列与常见立创商城 0402 基础库料号映射
E24_BASE = (
    1.0, 1.1, 1.2, 1.3, 1.5, 1.6, 1.8, 2.0, 2.2, 2.4, 2.7, 3.0,
    3.3, 3.6, 3.9, 4.3, 4.7, 5.1, 5.6, 6.2, 6.8, 7.5, 8.2, 9.1,
)

LCSC_BASIC_RESISTORS: dict[float, tuple[str, str]] = {
    22.0: ("22Ω", "C25092"),
    100.0: ("100Ω", "C25076"),
    1000.0: ("1kΩ", "C11702"),
    2200.0: ("2.2kΩ", "C25879"),
    4700.0: ("4.7kΩ", "C25900"),
    5100.0: ("5.1kΩ", "C25905"),
    10000.0: ("10kΩ", "C25744"),
    20000.0: ("20kΩ", "C25765"),
    22000.0: ("22kΩ", "C25768"),
    33000.0: ("33kΩ", "C25779"),
    47000.0: ("47kΩ", "C25792"),
    100000.0: ("100kΩ", "C25741"),
}

LCSC_BASIC_CAPS_PF: dict[float, tuple[str, str]] = {
    10.0: ("10pF", "C32949"),
    12.0: ("12pF", "C1547"),
    15.0: ("15pF", "C1548"),
    18.0: ("18pF", "C1552"),
    20.0: ("20pF", "C32950"),
    22.0: ("22pF", "C1555"),
    33.0: ("33pF", "C1562"),
    100000.0: ("100nF", "C1525"),
    1000000.0: ("1uF", "C52923"),
    10000000.0: ("10uF", "C19702"),
}


@dataclass
class PassiveRecalcItem:
    """单条外围无源器件重算或增删 ECO 项。"""

    category: str  # crystal_load_cap | i2c_pullup | voltage_divider | rc_filter | reset_rc | remove_obsolete | level_shifter
    action: str  # add | modify | remove | keep_verified
    target_nets: list[str]
    recommended_value: str
    lcsc_part: str = ""
    formula_note: str = ""
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _format_ohms(ohms: float) -> str:
    if ohms >= 1e6:
        return f"{ohms / 1e6:g}MΩ"
    if ohms >= 1e3:
        return f"{ohms / 1e3:g}kΩ"
    return f"{ohms:g}Ω"


def _nearest_e24_resistor(target_ohms: float) -> tuple[float, str, str]:
    if target_ohms <= 0:
        return 10000.0, "10kΩ", "C25744"
    exp = math.floor(math.log10(target_ohms))
    candidates: list[float] = []
    for e in (exp - 1, exp, exp + 1):
        scale = 10.0 ** e
        for base in E24_BASE:
            candidates.append(round(base * scale, 4))
    best = min(candidates, key=lambda x: abs(x - target_ohms))
    if best in LCSC_BASIC_RESISTORS:
        label, lcsc = LCSC_BASIC_RESISTORS[best]
        return best, label, lcsc
    return best, _format_ohms(best), ""


def _nearest_std_cap_pf(target_pf: float) -> tuple[float, str, str]:
    best_pf = min(LCSC_BASIC_CAPS_PF.keys(), key=lambda x: abs(x - target_pf))
    label, lcsc = LCSC_BASIC_CAPS_PF[best_pf]
    return best_pf, label, lcsc


def recalc_crystal_load_caps(
    crystal_cl_pf: float = 12.0,
    stray_cap_pf: float = 4.0,
    target_nets: list[str] | None = None,
) -> PassiveRecalcItem:
    """按 C_L1 = C_L2 = 2 * (C_L - C_stray) 重算无源晶振匹配电容并映射标准容值。"""
    ideal_pf = max(4.0, 2.0 * (crystal_cl_pf - stray_cap_pf))
    std_pf, label, lcsc = _nearest_std_cap_pf(ideal_pf)
    actual_cl = std_pf / 2.0 + stray_cap_pf
    return PassiveRecalcItem(
        category="crystal_load_cap",
        action="modify",
        target_nets=target_nets or ["OSC_IN", "OSC_OUT"],
        recommended_value=f"2x {label}",
        lcsc_part=lcsc,
        formula_note=f"C1=C2=2*(CL({crystal_cl_pf}pF)-Cstray({stray_cap_pf}pF))={ideal_pf:.1f}pF -> 选用标准 {label} (实得 CL={actual_cl:.1f}pF)",
        metrics={"ideal_pf": round(ideal_pf, 2), "selected_pf": std_pf, "effective_cl_pf": round(actual_cl, 2)},
    )


def recalc_i2c_pullup(
    vdd_v: float = 3.3,
    bus_cap_pf: float = 50.0,
    speed_khz: int = 400,
    target_nets: list[str] | None = None,
) -> PassiveRecalcItem:
    """依据 I2C 规范核算上拉电阻合法窗口 [Rp_min, Rp_max] 并优选立创基础库阻值。"""
    # Standard mode (100kHz): tr_max = 1000ns; Fast mode (400kHz): tr_max = 300ns
    tr_max_ns = 300.0 if speed_khz >= 400 else 1000.0
    rp_max_ohm = (tr_max_ns * 1e-9) / (0.8473 * bus_cap_pf * 1e-12)
    # 假设 VOL_max = 0.4V, IOL = 3mA
    rp_min_ohm = (vdd_v - 0.4) / 0.003
    # 兼顾功耗与抗干扰，取几何偏中位且优先靠近 4.7k / 2.2k
    ideal = min(rp_max_ohm * 0.72, max(rp_min_ohm * 2.2, 2200.0))
    if rp_min_ohm <= 4700.0 <= rp_max_ohm:
        chosen_ohm, label, lcsc = 4700.0, "4.7kΩ", "C25900"
    elif rp_min_ohm <= 2200.0 <= rp_max_ohm:
        chosen_ohm, label, lcsc = 2200.0, "2.2kΩ", "C25879"
    else:
        chosen_ohm, label, lcsc = _nearest_e24_resistor(ideal)

    est_tr_ns = round(0.8473 * chosen_ohm * bus_cap_pf * 1e-3, 1)
    return PassiveRecalcItem(
        category="i2c_pullup",
        action="modify",
        target_nets=target_nets or ["I2C_SCL", "I2C_SDA"],
        recommended_value=label,
        lcsc_part=lcsc,
        formula_note=(
            f"VDD={vdd_v}V, {speed_khz}kHz, Cb={bus_cap_pf:g}pF -> 合法窗口 [{rp_min_ohm:.0f}Ω, {rp_max_ohm:.0f}Ω], "
            f"选用 {label} (估算上升时间 tr={est_tr_ns}ns <= {tr_max_ns:g}ns)"
        ),
        metrics={
            "rp_min_ohm": round(rp_min_ohm, 1),
            "rp_max_ohm": round(rp_max_ohm, 1),
            "selected_ohm": chosen_ohm,
            "est_rise_time_ns": est_tr_ns,
        },
    )


def recalc_voltage_divider(
    vin_max_v: float,
    vout_target_v: float,
    max_quiescent_ua: float = 200.0,
    target_nets: list[str] | None = None,
) -> PassiveRecalcItem:
    """在标准 E24 电阻对中寻优最小误差分压网络 (适用于 DC-DC FB 反馈与 ADC 采样分压重算)。"""
    if vin_max_v <= vout_target_v or vout_target_v <= 0:
        raise ValueError(f"分压目标非法: vin_max_v={vin_max_v}, vout_target_v={vout_target_v}")

    min_total_ohm = vin_max_v / (max_quiescent_ua * 1e-6)
    e24_vals: list[float] = []
    for exp in (3, 4, 5):  # 1kΩ ~ 910kΩ
        for base in E24_BASE:
            e24_vals.append(round(base * (10.0 ** exp), 2))

    best_pair = (10000.0, 10000.0)
    best_err = float("inf")
    for r_bot in e24_vals:
        r_top_ideal = r_bot * (vin_max_v / vout_target_v - 1.0)
        if r_top_ideal + r_bot < min_total_ohm or r_top_ideal < 1000.0 or r_top_ideal > 1e6:
            continue
        r_top, _, _ = _nearest_e24_resistor(r_top_ideal)
        actual_v = vin_max_v * (r_bot / (r_top + r_bot))
        rel_err = abs(actual_v - vout_target_v) / vout_target_v
        if rel_err < best_err:
            best_err = rel_err
            best_pair = (r_top, r_bot)

    r_top, r_bot = best_pair
    actual_v = vin_max_v * (r_bot / (r_top + r_bot))
    err_pct = round(abs(actual_v - vout_target_v) / vout_target_v * 100.0, 3)
    iq_ua = round((vin_max_v / (r_top + r_bot)) * 1e6, 1)
    top_lbl = _format_ohms(r_top)
    bot_lbl = _format_ohms(r_bot)
    return PassiveRecalcItem(
        category="voltage_divider",
        action="modify",
        target_nets=target_nets or ["DIV_IN", "DIV_OUT"],
        recommended_value=f"Rtop={top_lbl}, Rbot={bot_lbl}",
        lcsc_part=",".join(
            x for x in (LCSC_BASIC_RESISTORS.get(r_top, ("", ""))[1], LCSC_BASIC_RESISTORS.get(r_bot, ("", ""))[1]) if x
        ),
        formula_note=(
            f"{vin_max_v}V -> {vout_target_v}V: 优选 E24 对 Rtop={top_lbl}, Rbot={bot_lbl}, "
            f"实得 {actual_v:.4f}V (误差 {err_pct}%, 静态电流 {iq_ua}uA)"
        ),
        metrics={
            "r_top_ohm": r_top,
            "r_bot_ohm": r_bot,
            "actual_vout_v": round(actual_v, 4),
            "error_percent": err_pct,
            "quiescent_ua": iq_ua,
        },
    )


def recalc_rc_lowpass(
    cutoff_hz: float,
    preferred_cap_nf: float = 100.0,
    target_nets: list[str] | None = None,
) -> PassiveRecalcItem:
    """按 fc = 1 / (2*pi*R*C) 重算采样/复位 RC 滤波电阻并映射标准值。"""
    cap_f = preferred_cap_nf * 1e-9
    ideal_r = 1.0 / (2.0 * math.pi * cutoff_hz * cap_f)
    chosen_r, r_lbl, r_lcsc = _nearest_e24_resistor(ideal_r)
    actual_fc = 1.0 / (2.0 * math.pi * chosen_r * cap_f)
    return PassiveRecalcItem(
        category="rc_filter",
        action="add",
        target_nets=target_nets or ["ADC_IN"],
        recommended_value=f"R={r_lbl}, C={preferred_cap_nf:g}nF",
        lcsc_part=r_lcsc,
        formula_note=f"目标 fc={cutoff_hz:g}Hz, C={preferred_cap_nf:g}nF -> 选用 R={r_lbl} (实得 fc={actual_fc:.1f}Hz)",
        metrics={"r_ohm": chosen_r, "cap_nf": preferred_cap_nf, "actual_cutoff_hz": round(actual_fc, 2)},
    )
