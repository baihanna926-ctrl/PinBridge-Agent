"""模块 A4：跨芯片手册电气与热安全裕量定量核算及嵌入式硬规则引擎。"""

from pinbridge.rules.engine import AuditFinding, FixSuggestion, ThermalMarginItem, run_cross_datasheet_rules

__all__ = [
    "AuditFinding",
    "FixSuggestion",
    "ThermalMarginItem",
    "run_cross_datasheet_rules",
]
