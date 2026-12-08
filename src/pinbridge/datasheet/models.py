"""通用芯片手册 (Datasheet) 结构化规格数据模型与封装热阻/四边方位推导。"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass, field
from typing import Any

# 常见贴片封装在 JEDEC 2s2p 标准板上的典型结到环境热阻 θ_JA (°C/W)，用于手册缺省时保守热降额核算
PACKAGE_THERMAL_RESISTANCE_DB: tuple[tuple[str, float], ...] = (
    ("SOT-23-5", 220.0),
    ("SOT-23-6", 210.0),
    ("SOT-23", 250.0),
    ("SC-70", 300.0),
    ("SOT-89", 110.0),
    ("SOT-223", 75.0),
    ("TO-252", 50.0),
    ("DPAK", 50.0),
    ("TO-263", 40.0),
    ("SOP-8", 120.0),
    ("SOIC-8", 120.0),
    ("ESOP-8", 55.0),
    ("TSSOP-20", 95.0),
    ("SSOP-28", 85.0),
    ("LQFP-32", 65.0),
    ("LQFP-48", 55.0),
    ("LQFP-64", 46.0),
    ("LQFP-100", 40.0),
    ("LQFP-144", 35.0),
    ("QFN-20", 48.0),
    ("QFN-32", 42.0),
    ("QFN-48", 35.0),
    ("QFN-56", 32.0),
    ("QFN-64", 30.0),
    ("LGA-14", 90.0),
)


def infer_package_theta_ja(package_name: str) -> float | None:
    """根据器件封装名估算保守的典型 θ_JA 热阻 (°C/W)。"""
    up = (package_name or "").upper().replace("_", "-")
    for key, theta in PACKAGE_THERMAL_RESISTANCE_DB:
        if key in up:
            return theta
    return None


def infer_quad_package_side(pin_number: str, total_pins: int, package_name: str) -> str:
    """针对标准四边封装 (LQFP/QFN/TQFP)，按逆时针标准引脚编号推导引脚位于芯片物理哪一侧 (W/S/E/N)。

    标准四边封装（Pin 1 位于左上角逆时针编号）：
    - [1 .. N/4]         -> W (左侧)
    - (N/4 .. N/2]       -> S (底侧)
    - (N/2 .. 3N/4]      -> E (右侧)
    - (3N/4 .. N]        -> N (顶侧)
    """
    if not pin_number.isdigit() or total_pins < 16 or total_pins % 4 != 0:
        return ""
    up_pkg = (package_name or "").upper()
    if not any(k in up_pkg for k in ("LQFP", "QFN", "TQFP", "QFP")):
        return ""
    num = int(pin_number)
    if num < 1 or num > total_pins:
        return ""
    quarter = total_pins // 4
    if num <= quarter:
        return "W"
    if num <= 2 * quarter:
        return "S"
    if num <= 3 * quarter:
        return "E"
    return "N"


@dataclass
class PinCapability:
    """单个引脚的复用功能矩阵、耐压特性与物理封装边位（直接输入 CP-SAT 约束求解器）。"""

    pin_number: str
    pin_name: str
    port: str = ""  # 如 PA4, PB6, GPIO12
    package_side: str = ""  # W | S | E | N（四边封装物理方向）
    is_power_or_gnd: bool = False
    five_volt_tolerant: bool | None = None  # True=FT, False=3.3V only, None=未知
    is_strapping: bool = False
    strapping_note: str = ""
    is_reserved_flash_psram: bool = False
    functions: list[str] = field(default_factory=list)  # 如 ["I2C1_SCL", "TIM4_CH1", "ADC_IN0"]


@dataclass
class ThermalElectricalSpec:
    """器件级供电、电平门限与热降额定量参数（直接输入跨手册电气安全裕量核算引擎）。"""

    vdd_min_v: float | None = None
    vdd_max_v: float | None = None
    vdd_nominal_v: float | None = None
    vout_v: float | None = None  # LDO/DC-DC 输出电压
    max_output_current_ma: float | None = None  # LDO/开关电源最大输出电流，或保险丝保持电流
    dropout_mv: float | None = None  # LDO 压差 (mV)
    abs_max_io_v: float | None = None  # IO 绝对最大耐压 (V)
    vih_min_v: float | None = None  # 最小输入高电平绝对值 (V)
    vih_vdd_ratio: float | None = None  # 如 0.7 表示 0.7 * VDD
    vil_max_v: float | None = None
    theta_ja_c_per_w: float | None = None  # 结到环境热阻 (°C/W)
    tj_max_c: float | None = 125.0  # 最大允许结温 (°C)
    operating_temp_min_c: float | None = None
    operating_temp_max_c: float | None = None


@dataclass
class DeviceDatasheetSpec:
    """任意 MCU、电源芯片或外设器件的统一结构化规格书。"""

    part_name: str
    role: str  # mcu | power_regulator | sensor | driver | protection | connector | crystal | other
    architecture: str = ""  # ARM-Cortex-M | RISC-V | Xtensa-ESP32 | Analog/Power | Peripheral
    package: str = ""
    pin_count: int = 0
    lcsc_part: str = ""
    manufacturer: str = ""
    datasheet_url: str = ""
    source: str = "deterministic"  # pdf_deterministic | pdf_llm_hybrid | eprj3_metadata | eprj3_llm_hybrid
    electrical: ThermalElectricalSpec = field(default_factory=ThermalElectricalSpec)
    pins: list[PinCapability] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)
    extraction_metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> DeviceDatasheetSpec:
        elec = ThermalElectricalSpec(**(data.get("electrical") or {}))
        pins = [PinCapability(**p) for p in (data.get("pins") or [])]
        return cls(
            part_name=str(data.get("part_name", "")),
            role=str(data.get("role", "other")),
            architecture=str(data.get("architecture", "")),
            package=str(data.get("package", "")),
            pin_count=int(data.get("pin_count", len(pins))),
            lcsc_part=str(data.get("lcsc_part", "")),
            manufacturer=str(data.get("manufacturer", "")),
            datasheet_url=str(data.get("datasheet_url", "")),
            source=str(data.get("source", "cached_json")),
            electrical=elec,
            pins=pins,
            notes=list(data.get("notes") or []),
            extraction_metrics=dict(data.get("extraction_metrics") or {}),
        )
