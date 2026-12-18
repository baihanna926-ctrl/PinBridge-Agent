"""模块 A7：手册驱动的跨平台固件生成/迁移、改版 Diff 同步与编译在环验证 (Compile-in-the-Loop)。"""

from pinbridge.codegen.compiler_loop import BuildVerifyResult, verify_firmware_build
from pinbridge.codegen.differ import ProjectDiffResult, diff_eprj3_revisions
from pinbridge.codegen.generator import (
    CodegenResult,
    generate_bringup_firmware,
    generate_firmware_from_migration_plan,
)

__all__ = [
    "BuildVerifyResult",
    "CodegenResult",
    "ProjectDiffResult",
    "diff_eprj3_revisions",
    "generate_bringup_firmware",
    "generate_firmware_from_migration_plan",
    "verify_firmware_build",
]
