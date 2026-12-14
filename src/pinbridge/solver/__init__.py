"""模块 A5：非 Pin-to-Pin 跨平台换主控引脚约束求解器与外围阻容自动重算引擎。"""

from pinbridge.solver.passives_calc import (
    PassiveRecalcItem,
    recalc_crystal_load_caps,
    recalc_i2c_pullup,
    recalc_rc_lowpass,
    recalc_voltage_divider,
)
from pinbridge.solver.pinmux_solver import (
    MigrationPlan,
    PinAssignment,
    SignalRequirement,
    UnsatConflict,
    solve_mcu_migration,
)
from pinbridge.solver.target_catalog import get_builtin_target_spec, list_builtin_targets

__all__ = [
    "MigrationPlan",
    "PassiveRecalcItem",
    "PinAssignment",
    "SignalRequirement",
    "UnsatConflict",
    "get_builtin_target_spec",
    "list_builtin_targets",
    "recalc_crystal_load_caps",
    "recalc_i2c_pullup",
    "recalc_rc_lowpass",
    "recalc_voltage_divider",
    "solve_mcu_migration",
]
