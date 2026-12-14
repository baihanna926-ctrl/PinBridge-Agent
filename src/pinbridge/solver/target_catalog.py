"""内置跨架构标杆目标 MCU 规格库（同时支持通过 --target-spec 加载任意 A3 抽取的新芯片手册 JSON）。"""

from __future__ import annotations

from pinbridge.datasheet.models import (
    DeviceDatasheetSpec,
    PinCapability,
    ThermalElectricalSpec,
    infer_quad_package_side,
)


def _mk_pins(
    total_pins: int,
    package: str,
    pin_defs: list[tuple[str, str, str, bool, list[str], bool, bool]],
) -> list[PinCapability]:
    """pin_defs 项: (pin_num, pin_name, port, five_v_ft, funcs, is_strapping, is_reserved)"""
    res: list[PinCapability] = []
    for pnum, pname, port, ft, funcs, is_strap, is_res in pin_defs:
        res.append(
            PinCapability(
                pin_number=pnum,
                pin_name=pname,
                port=port,
                package_side=infer_quad_package_side(pnum, total_pins, package),
                is_power_or_gnd=False,
                five_volt_tolerant=ft,
                is_strapping=is_strap,
                is_reserved_flash_psram=is_res,
                functions=list(funcs),
            )
        )
    return res


def _build_stm32f103c8t6() -> DeviceDatasheetSpec:
    # ARM Cortex-M3 LQFP-48 (与 CH32V203C8T6 高度近似但支持精确跨架构核验与非 Pin-to-Pin 挪脚)
    defs = [
        ("2", "PC13", "PC13", False, ["GPIO"], False, False),
        ("5", "PD0/OSC_IN", "PD0", False, ["OSC_IN"], False, False),
        ("6", "PD1/OSC_OUT", "PD1", False, ["OSC_OUT"], False, False),
        ("7", "NRST", "NRST", False, ["NRST"], False, False),
        ("10", "PA0", "PA0", False, ["GPIO", "ADC1_IN0", "USART2_CTS", "TIM2_CH1", "WKUP"], False, False),
        ("11", "PA1", "PA1", False, ["GPIO", "ADC1_IN1", "USART2_RTS", "TIM2_CH2"], False, False),
        ("12", "PA2", "PA2", False, ["GPIO", "ADC1_IN2", "USART2_TX", "TIM2_CH3"], False, False),
        ("13", "PA3", "PA3", False, ["GPIO", "ADC1_IN3", "USART2_RX", "TIM2_CH4"], False, False),
        ("14", "PA4", "PA4", False, ["GPIO", "ADC1_IN4", "SPI1_NSS"], False, False),
        ("15", "PA5", "PA5", False, ["GPIO", "ADC1_IN5", "SPI1_SCK"], False, False),
        ("16", "PA6", "PA6", False, ["GPIO", "ADC1_IN6", "SPI1_MISO", "TIM3_CH1"], False, False),
        ("17", "PA7", "PA7", False, ["GPIO", "ADC1_IN7", "SPI1_MOSI", "TIM3_CH2"], False, False),
        ("18", "PB0", "PB0", False, ["GPIO", "ADC1_IN8", "TIM3_CH3"], False, False),
        ("19", "PB1", "PB1", False, ["GPIO", "ADC1_IN9", "TIM3_CH4"], False, False),
        ("20", "PB2/BOOT1", "PB2", True, ["GPIO"], True, False),
        ("21", "PB10", "PB10", True, ["GPIO", "I2C2_SCL", "USART3_TX"], False, False),
        ("22", "PB11", "PB11", True, ["GPIO", "I2C2_SDA", "USART3_RX"], False, False),
        ("25", "PB12", "PB12", True, ["GPIO", "SPI2_NSS"], False, False),
        ("26", "PB13", "PB13", True, ["GPIO", "SPI2_SCK", "TIM1_CH1N"], False, False),
        ("27", "PB14", "PB14", True, ["GPIO", "SPI2_MISO", "TIM1_CH2N"], False, False),
        ("28", "PB15", "PB15", True, ["GPIO", "SPI2_MOSI", "TIM1_CH3N"], False, False),
        ("29", "PA8", "PA8", True, ["GPIO", "TIM1_CH1", "MCO"], False, False),
        ("30", "PA9", "PA9", True, ["GPIO", "USART1_TX", "TIM1_CH2"], False, False),
        ("31", "PA10", "PA10", True, ["GPIO", "USART1_RX", "TIM1_CH3"], False, False),
        ("32", "PA11", "PA11", True, ["GPIO", "USB_DM", "CAN_RX", "TIM1_CH4"], False, False),
        ("33", "PA12", "PA12", True, ["GPIO", "USB_DP", "CAN_TX"], False, False),
        ("34", "PA13/SWDIO", "PA13", True, ["SWDIO"], False, False),
        ("37", "PA14/SWCLK", "PA14", True, ["SWCLK"], False, False),
        ("38", "PA15", "PA15", True, ["GPIO", "TIM2_CH1"], False, False),
        ("39", "PB3", "PB3", True, ["GPIO", "SPI1_SCK", "TIM2_CH2"], False, False),
        ("40", "PB4", "PB4", True, ["GPIO", "SPI1_MISO", "TIM3_CH1"], False, False),
        ("41", "PB5", "PB5", True, ["GPIO", "SPI1_MOSI", "TIM3_CH2"], False, False),
        ("42", "PB6", "PB6", True, ["GPIO", "I2C1_SCL", "TIM4_CH1", "USART1_TX"], False, False),
        ("43", "PB7", "PB7", True, ["GPIO", "I2C1_SDA", "TIM4_CH2", "USART1_RX"], False, False),
        ("44", "BOOT0", "BOOT0", False, ["BOOT0"], True, False),
        ("45", "PB8", "PB8", True, ["GPIO", "I2C1_SCL", "TIM4_CH3", "CAN_RX"], False, False),
        ("46", "PB9", "PB9", True, ["GPIO", "I2C1_SDA", "TIM4_CH4", "CAN_TX"], False, False),
    ]
    return DeviceDatasheetSpec(
        part_name="STM32F103C8T6",
        role="mcu",
        architecture="ARM-Cortex-M",
        package="LQFP-48",
        pin_count=48,
        lcsc_part="C8734",
        manufacturer="ST",
        source="builtin_catalog",
        electrical=ThermalElectricalSpec(vdd_min_v=2.0, vdd_max_v=3.6, vdd_nominal_v=3.3, abs_max_io_v=3.6, theta_ja_c_per_w=55.0),
        pins=_mk_pins(48, "LQFP-48", defs),
        notes=["外部高速晶振推荐 8MHz (USB 48MHz PLL 兼容 8MHz/12MHz)，BOOT0 需 10kΩ 下拉至 GND。"],
    )


def _build_ch32v203c8t6() -> DeviceDatasheetSpec:
    spec = _build_stm32f103c8t6()
    spec.part_name = "CH32V203C8T6"
    spec.architecture = "RISC-V"
    spec.lcsc_part = "C3001172"
    spec.manufacturer = "WCH"
    spec.notes = ["国产 RISC-V 144MHz 主控，双路 USB，支持 8MHz/12MHz 晶振，成本显著低于传统 ARM MCU。"]
    return spec


def _build_stm32f407vet6() -> DeviceDatasheetSpec:
    # ARM Cortex-M4 LQFP-100（非 Pin-to-Pin 跨封装升级标杆！W:1..25, S:26..50, E:51..75, N:76..100）
    defs = [
        ("12", "PH0/OSC_IN", "PH0", False, ["OSC_IN"], False, False),
        ("13", "PH1/OSC_OUT", "PH1", False, ["OSC_OUT"], False, False),
        ("14", "NRST", "NRST", False, ["NRST"], False, False),
        ("23", "PA0", "PA0", False, ["GPIO", "ADC1_IN0", "USART2_CTS", "TIM2_CH1", "WKUP"], False, False),
        ("24", "PA1", "PA1", False, ["GPIO", "ADC1_IN1", "TIM2_CH2"], False, False),
        ("25", "PA2", "PA2", False, ["GPIO", "ADC1_IN2", "USART2_TX", "TIM2_CH3"], False, False),
        ("26", "PA3", "PA3", False, ["GPIO", "ADC1_IN3", "USART2_RX", "TIM2_CH4"], False, False),
        ("29", "PA4", "PA4", False, ["GPIO", "ADC1_IN4", "SPI1_NSS", "DAC_OUT1"], False, False),
        ("30", "PA5", "PA5", False, ["GPIO", "ADC1_IN5", "SPI1_SCK", "DAC_OUT2"], False, False),
        ("31", "PA6", "PA6", False, ["GPIO", "ADC1_IN6", "SPI1_MISO", "TIM3_CH1"], False, False),
        ("32", "PA7", "PA7", False, ["GPIO", "ADC1_IN7", "SPI1_MOSI", "TIM3_CH2"], False, False),
        ("35", "PB0", "PB0", True, ["GPIO", "ADC1_IN8", "TIM3_CH3"], False, False),
        ("36", "PB1", "PB1", True, ["GPIO", "ADC1_IN9", "TIM3_CH4"], False, False),
        ("47", "PB10", "PB10", True, ["GPIO", "I2C2_SCL", "SPI2_SCK", "USART3_TX"], False, False),
        ("48", "PB11", "PB11", True, ["GPIO", "I2C2_SDA", "USART3_RX"], False, False),
        ("51", "PB12", "PB12", True, ["GPIO", "SPI2_NSS", "CAN2_RX"], False, False),
        ("52", "PB13", "PB13", True, ["GPIO", "SPI2_SCK", "CAN2_TX", "TIM1_CH1N"], False, False),
        ("53", "PB14", "PB14", True, ["GPIO", "SPI2_MISO", "TIM1_CH2N"], False, False),
        ("54", "PB15", "PB15", True, ["GPIO", "SPI2_MOSI", "TIM1_CH3N"], False, False),
        ("67", "PA8", "PA8", True, ["GPIO", "I2C3_SCL", "TIM1_CH1"], False, False),
        ("68", "PA9", "PA9", True, ["GPIO", "USART1_TX", "TIM1_CH2"], False, False),
        ("69", "PA10", "PA10", True, ["GPIO", "USART1_RX", "TIM1_CH3"], False, False),
        ("70", "PA11", "PA11", True, ["GPIO", "USB_DM", "CAN1_RX", "TIM1_CH4"], False, False),
        ("71", "PA12", "PA12", True, ["GPIO", "USB_DP", "CAN1_TX"], False, False),
        ("72", "PA13/SWDIO", "PA13", True, ["SWDIO"], False, False),
        ("76", "PA14/SWCLK", "PA14", True, ["SWCLK"], False, False),
        ("89", "PB3", "PB3", True, ["GPIO", "SPI1_SCK", "SPI3_SCK"], False, False),
        ("90", "PB4", "PB4", True, ["GPIO", "SPI1_MISO", "SPI3_MISO"], False, False),
        ("91", "PB5", "PB5", True, ["GPIO", "SPI1_MOSI", "SPI3_MOSI"], False, False),
        ("92", "PB6", "PB6", True, ["GPIO", "I2C1_SCL", "USART1_TX", "TIM4_CH1"], False, False),
        ("93", "PB7", "PB7", True, ["GPIO", "I2C1_SDA", "USART1_RX", "TIM4_CH2"], False, False),
        ("94", "BOOT0", "BOOT0", False, ["BOOT0"], True, False),
        ("95", "PB8", "PB8", True, ["GPIO", "I2C1_SCL", "CAN1_RX", "TIM4_CH3"], False, False),
        ("96", "PB9", "PB9", True, ["GPIO", "I2C1_SDA", "CAN1_TX", "TIM4_CH4"], False, False),
        ("97", "PE0", "PE0", True, ["GPIO"], False, False),
        ("98", "PE1", "PE1", True, ["GPIO"], False, False),
    ]
    return DeviceDatasheetSpec(
        part_name="STM32F407VET6",
        role="mcu",
        architecture="ARM-Cortex-M",
        package="LQFP-100",
        pin_count=100,
        lcsc_part="C28730",
        manufacturer="ST",
        source="builtin_catalog",
        electrical=ThermalElectricalSpec(vdd_min_v=1.8, vdd_max_v=3.6, vdd_nominal_v=3.3, abs_max_io_v=3.6, theta_ja_c_per_w=40.0),
        pins=_mk_pins(100, "LQFP-100", defs),
        notes=["LQFP-100 跨封装升级目标，内置 FPU 与 3 路 I2C / 3 路 SPI，VCAP1/VCAP2 须各自外接 2.2uF 对地电容。"],
    )


def _build_esp32_s3_wroom() -> DeviceDatasheetSpec:
    # ESP32-S3-WROOM-1-N16R8 41-pin 模组：内置 40MHz 晶振，全 GPIO 矩阵自由映射 I2C/SPI/UART/PWM，但全脚不支持 5V 容忍！
    # 左侧(W): Pin 1..14, 底侧(S): Pin 15..26, 右侧(E): Pin 27..40
    free_matrix = [
        "GPIO", "I2C1_SCL", "I2C1_SDA", "I2C2_SCL", "I2C2_SDA",
        "SPI1_SCK", "SPI1_MISO", "SPI1_MOSI", "SPI1_NSS",
        "USART1_TX", "USART1_RX", "USART2_TX", "USART2_RX", "TIM1_CH1", "TIM2_CH1",
    ]
    raw_pins = [
        ("3", "EN", "EN", "W", ["NRST", "EN"], False, False),
        ("4", "GPIO4", "GPIO4", "W", free_matrix + ["ADC1_IN3"], False, False),
        ("5", "GPIO5", "GPIO5", "W", free_matrix + ["ADC1_IN4"], False, False),
        ("6", "GPIO6", "GPIO6", "W", free_matrix + ["ADC1_IN5"], False, False),
        ("7", "GPIO7", "GPIO7", "W", free_matrix + ["ADC1_IN6"], False, False),
        ("8", "GPIO15", "GPIO15", "W", free_matrix, False, False),
        ("9", "GPIO16", "GPIO16", "W", free_matrix, False, False),
        ("10", "GPIO17", "GPIO17", "W", free_matrix, False, False),
        ("11", "GPIO18", "GPIO18", "W", free_matrix, False, False),
        ("12", "GPIO8", "GPIO8", "W", free_matrix + ["ADC1_IN7"], False, False),
        ("13", "GPIO19", "GPIO19", "S", ["USB_DM", "SWDIO"], False, False),
        ("14", "GPIO20", "GPIO20", "S", ["USB_DP", "SWCLK"], False, False),
        ("15", "GPIO3", "GPIO3", "S", free_matrix, True, False),
        ("16", "GPIO46", "GPIO46", "S", ["GPIO"], True, False),
        ("17", "GPIO9", "GPIO9", "S", free_matrix + ["ADC1_IN8"], False, False),
        ("18", "GPIO10", "GPIO10", "S", free_matrix + ["ADC1_IN9"], False, False),
        ("19", "GPIO11", "GPIO11", "S", free_matrix, False, False),
        ("20", "GPIO12", "GPIO12", "S", free_matrix, False, False),
        ("21", "GPIO13", "GPIO13", "S", free_matrix, False, False),
        ("22", "GPIO14", "GPIO14", "S", free_matrix, False, False),
        ("23", "GPIO21", "GPIO21", "S", free_matrix, False, False),
        ("24", "GPIO47", "GPIO47", "S", free_matrix, False, False),
        ("25", "GPIO48", "GPIO48", "S", free_matrix, False, False),
        ("26", "GPIO45", "GPIO45", "S", ["GPIO"], True, False),
        ("27", "GPIO0", "GPIO0", "E", ["BOOT0", "GPIO"], True, False),
        ("28", "GPIO35", "GPIO35", "E", [], False, True),
        ("29", "GPIO36", "GPIO36", "E", [], False, True),
        ("30", "GPIO37", "GPIO37", "E", [], False, True),
        ("31", "GPIO38", "GPIO38", "E", free_matrix, False, False),
        ("32", "GPIO39", "GPIO39", "E", free_matrix, False, False),
        ("33", "GPIO40", "GPIO40", "E", free_matrix, False, False),
        ("34", "GPIO41", "GPIO41", "E", free_matrix, False, False),
        ("35", "GPIO42", "GPIO42", "E", free_matrix, False, False),
        ("36", "RXD0/GPIO44", "GPIO44", "E", ["USART1_RX", "GPIO"], False, False),
        ("37", "TXD0/GPIO43", "GPIO43", "E", ["USART1_TX", "GPIO"], False, False),
        ("38", "GPIO2", "GPIO2", "E", free_matrix + ["ADC1_IN1"], False, False),
        ("39", "GPIO1", "GPIO1", "E", free_matrix + ["ADC1_IN0"], False, False),
    ]
    pins = [
        PinCapability(
            pin_number=pnum,
            pin_name=pname,
            port=port,
            package_side=side,
            is_power_or_gnd=False,
            five_volt_tolerant=False,  # ESP32-S3 全脚严格禁止 5V 电平输入！
            is_strapping=is_strap,
            is_reserved_flash_psram=is_res,
            functions=list(funcs),
        )
        for pnum, pname, port, side, funcs, is_strap, is_res in raw_pins
    ]
    return DeviceDatasheetSpec(
        part_name="ESP32-S3-WROOM-1-N16R8",
        role="mcu",
        architecture="Xtensa-ESP32",
        package="WROOM-1-41P",
        pin_count=41,
        lcsc_part="C2913202",
        manufacturer="Espressif",
        source="builtin_catalog",
        electrical=ThermalElectricalSpec(vdd_min_v=3.0, vdd_max_v=3.6, vdd_nominal_v=3.3, abs_max_io_v=3.6, theta_ja_c_per_w=35.0),
        pins=pins,
        notes=[
            "模组内部已集成 40MHz 主晶振与 16MB Flash + 8MB Octal PSRAM (GPIO35~37 独占)。",
            "全 GPIO 严格 3.3V 耐压（非 5V 容忍），原 5V 上拉总线须改造或加电平转换芯片。",
            "EN 引脚无内部上拉，须配置 10kΩ 上拉 + 1uF 对地延时 RC 电路；3.3V 电源需满足 Wi-Fi 发射 >= 500mA 瞬态电流。",
        ],
    )


_CATALOG_BUILDERS = {
    "STM32F103C8T6": _build_stm32f103c8t6,
    "CH32V203C8T6": _build_ch32v203c8t6,
    "STM32F407VET6": _build_stm32f407vet6,
    "ESP32-S3-WROOM-1-N16R8": _build_esp32_s3_wroom,
    "ESP32-S3": _build_esp32_s3_wroom,
}


def list_builtin_targets() -> list[str]:
    return ["STM32F103C8T6", "CH32V203C8T6", "STM32F407VET6", "ESP32-S3-WROOM-1-N16R8"]


def get_builtin_target_spec(target_name: str) -> DeviceDatasheetSpec | None:
    key = (target_name or "").strip().upper()
    if key in _CATALOG_BUILDERS:
        return _CATALOG_BUILDERS[key]()
    for name, builder in _CATALOG_BUILDERS.items():
        if key in name or name in key:
            return builder()
    return None
