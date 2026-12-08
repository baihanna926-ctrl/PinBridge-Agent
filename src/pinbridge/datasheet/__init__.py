"""模块 A3：芯片手册 (Datasheet) 动态规格抽取引擎（支持 PDF / 文本 / .eprj3 立创元数据）。"""

from pinbridge.datasheet.extractor import (
    DatasheetExtractError,
    extract_board_specs_from_eprj3,
    extract_from_datasheet_file,
)
from pinbridge.datasheet.models import (
    DeviceDatasheetSpec,
    PinCapability,
    ThermalElectricalSpec,
    infer_package_theta_ja,
    infer_quad_package_side,
)

__all__ = [
    "DatasheetExtractError",
    "DeviceDatasheetSpec",
    "PinCapability",
    "ThermalElectricalSpec",
    "extract_board_specs_from_eprj3",
    "extract_from_datasheet_file",
    "infer_package_theta_ja",
    "infer_quad_package_side",
]
