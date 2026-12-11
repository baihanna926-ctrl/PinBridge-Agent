"""内置主流 MCU 族兜底知识库（当未提供完整 PDF 手册时提供精准的 FT/Strapping/复位约束兜底）。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class McuFamilySpec:
    family_id: str
    display_name: str
    io_voltage_v: float
    all_pins_5v_tolerant: bool = False
    no_5v_tolerant_at_all: bool = False
    ft_port_names: frozenset[str] = field(default_factory=frozenset)
    boot_or_strapping_pins: dict[str, tuple[str, str]] = field(default_factory=dict)
    reserved_flash_psram_pins: dict[str, str] = field(default_factory=dict)
    reset_pin_keywords: tuple[str, ...] = ("NRST", "RST", "EN", "CHIP_PU")
    requires_external_reset_pullup: bool = False
    debug_pin_keywords: tuple[str, ...] = ("SWDIO", "SWCLK")


_LQFP48_F1_CH32_FT_PORTS = frozenset(
    {
        "PA8", "PA9", "PA10", "PA11", "PA12", "PA13", "PA14", "PA15",
        "PB2", "PB3", "PB4", "PB6", "PB7", "PB8", "PB9", "PB10", "PB11", "PB12", "PB13", "PB14", "PB15",
    }
)

ESP32_S3_SPEC = McuFamilySpec(
    family_id="ESP32-S3",
    display_name="Espressif ESP32-S3 Series",
    io_voltage_v=3.3,
    no_5v_tolerant_at_all=True,
    boot_or_strapping_pins={
        "GPIO0": ("WARNING", "Strapping 启动模式脚（默认内部上拉=SPI Boot，上电低电平进下载模式）。"),
        "IO0": ("WARNING", "Strapping 启动模式脚（默认内部上拉=SPI Boot，上电低电平进下载模式）。"),
        "GPIO3": ("INFO", "Strapping JTAG 信号源选择脚（默认悬空）。"),
        "IO3": ("INFO", "Strapping JTAG 信号源选择脚（默认悬空）。"),
        "GPIO45": ("CRITICAL", "Strapping VDD_SPI 电压选择脚（默认下拉=3.3V），外部上拉会将内部 Flash 切至 1.8V 致无法启动！"),
        "IO45": ("CRITICAL", "Strapping VDD_SPI 电压选择脚（默认下拉=3.3V），外部上拉会将内部 Flash 切至 1.8V 致无法启动！"),
        "GPIO46": ("ERROR", "Strapping 启动模式与 ROM 日志脚（默认下拉），上电禁止外部强上拉。"),
        "IO46": ("ERROR", "Strapping 启动模式与 ROM 日志脚（默认下拉），上电禁止外部强上拉。"),
    },
    reserved_flash_psram_pins={
        **{f"GPIO{i}": "内部 SPI Flash/PSRAM 专用总线，禁止外部占用" for i in range(26, 33)},
        **{f"GPIO{i}": "Octal PSRAM/Flash (如 N8R8/N16R8) 内部独占数据线，选用 Octal 模组时禁止外部复用" for i in (35, 36, 37)},
        **{f"IO{i}": "Octal PSRAM/Flash (如 N8R8/N16R8) 内部独占数据线，选用 Octal 模组时禁止外部复用" for i in (35, 36, 37)},
    },
    reset_pin_keywords=("EN", "CHIP_PU"),
    requires_external_reset_pullup=True,
    debug_pin_keywords=("GPIO19", "GPIO20", "IO19", "IO20", "D-", "D+"),
)

STM32F1_SPEC = McuFamilySpec(
    family_id="STM32F1",
    display_name="STMicroelectronics STM32F1 / GD32F1 Series",
    io_voltage_v=3.3,
    ft_port_names=_LQFP48_F1_CH32_FT_PORTS,
    boot_or_strapping_pins={
        "BOOT0": ("ERROR", "启动模式选择脚：正常从主 Flash 启动须通过下拉电阻可靠接 GND，严禁悬空。"),
    },
    reset_pin_keywords=("NRST",),
    requires_external_reset_pullup=False,
    debug_pin_keywords=("SWDIO", "SWCLK", "PA13", "PA14"),
)

STM32F4_SPEC = McuFamilySpec(
    family_id="STM32F4",
    display_name="STMicroelectronics STM32F4 / G4 / H7 Series",
    io_voltage_v=3.3,
    ft_port_names=frozenset(
        f"P{port}{idx}"
        for port in ("A", "B", "C", "D", "E", "F", "G")
        for idx in range(16)
        if not (port == "A" and idx in (4, 5))
    ),
    boot_or_strapping_pins={
        "BOOT0": ("ERROR", "启动模式选择脚：正常从主 Flash 启动须通过下拉电阻接 GND，严禁悬空。"),
    },
    reset_pin_keywords=("NRST",),
    requires_external_reset_pullup=False,
    debug_pin_keywords=("SWDIO", "SWCLK", "PA13", "PA14"),
)

CH32V203_SPEC = McuFamilySpec(
    family_id="CH32V203",
    display_name="WCH CH32V203 RISC-V Series",
    io_voltage_v=3.3,
    ft_port_names=_LQFP48_F1_CH32_FT_PORTS,
    boot_or_strapping_pins={
        "BOOT0": ("ERROR", "启动模式选择脚：正常从用户 Flash 启动须通过 10kΩ 下拉至 GND，严禁悬空。"),
    },
    reset_pin_keywords=("NRST",),
    requires_external_reset_pullup=False,
    debug_pin_keywords=("SWDIO", "SWCLK", "PA13", "PA14"),
)


def match_mcu_spec(part_name: str) -> McuFamilySpec | None:
    upper = (part_name or "").upper()
    if "ESP32-S3" in upper or "ESP32S3" in upper:
        return ESP32_S3_SPEC
    if "STM32F1" in upper or "GD32F1" in upper:
        return STM32F1_SPEC
    if any(k in upper for k in ("STM32F4", "STM32G4", "STM32H7", "GD32F4", "AT32F4")):
        return STM32F4_SPEC
    if any(k in upper for k in ("CH32V1", "CH32V2", "CH32V3")):
        return CH32V203_SPEC
    if "STM32" in upper or "GD32" in upper:
        return STM32F1_SPEC
    return None
