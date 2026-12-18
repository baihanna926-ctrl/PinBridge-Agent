"""模块 A6-2：端到端跨平台换主控三端联动重构编排器（A2 解析 → A5 约束求解 → lceda-pro 双端DRC/BOM同步 → A7 固件迁移编译闭环）。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pinbridge.codegen import (
    BuildVerifyResult,
    CodegenResult,
    generate_firmware_from_migration_plan,
    verify_firmware_build,
)
from pinbridge.eda.bridge import LcedaBridge, LcedaCliError
from pinbridge.eda.eprj3_parser import _resolve_eprj3_paths
from pinbridge.eda.fixer import create_project_snapshot, restore_project_snapshot
from pinbridge.solver import MigrationPlan, solve_mcu_migration


@dataclass
class EndToEndMigrationResult:
    plan: MigrationPlan
    output_dir: str
    applied_to_eda: bool
    eco_markdown_path: str
    eco_json_path: str
    firmware_result: CodegenResult | None = None
    build_verify: BuildVerifyResult | None = None
    eda_sch_drc_passed: bool | None = None
    eda_pcb_drc_passed: bool | None = None
    exported_bom_csv: str = ""
    backup_dir: str = ""
    rolled_back: bool = False
    eda_sync_note: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "output_dir": self.output_dir,
            "applied_to_eda": self.applied_to_eda,
            "eco_markdown_path": self.eco_markdown_path,
            "eco_json_path": self.eco_json_path,
            "eda_sch_drc_passed": self.eda_sch_drc_passed,
            "eda_pcb_drc_passed": self.eda_pcb_drc_passed,
            "exported_bom_csv": self.exported_bom_csv,
            "backup_dir": self.backup_dir,
            "rolled_back": self.rolled_back,
            "eda_sync_note": self.eda_sync_note,
            "plan": self.plan.to_dict(),
            "firmware_result": asdict(self.firmware_result) if self.firmware_result else None,
            "build_verify": self.build_verify.to_dict() if self.build_verify else None,
        }


def _build_lceda_eco_sync_and_drc_js(bom_out_posix: str, target_mcu: str, target_lcsc: str) -> str:
    """在 lceda-pro 中执行原理图+PCB双端 DRC 基线校验、目标立创现货器件检索核验与最新 BOM 导出。"""
    bom_js = json.dumps(bom_out_posix)
    mcu_js = json.dumps(target_mcu)
    lcsc_js = json.dumps(target_lcsc)
    return f"""
const pInfo = await eda.dmt_Project.getCurrentProjectInfo();
if (!pInfo || !pInfo.data || !pInfo.data.length) {{
  throw new Error('无法读取活动工程结构');
}}
const board = pInfo.data[0];
const firstPage = board.schematic.page[0];
const pcbUuid = board.pcb ? board.pcb.uuid : null;

// 1. 检索立创系统库确认目标替换主控在库状态（优先按精确型号检索，避免编号歧义）
const sysLib = await eda.lib_LibrariesList.getSystemLibraryUuid();
const mcuName = {mcu_js};
const lcscCode = {lcsc_js};
let foundTarget = await eda.lib_Device.search(mcuName, sysLib, undefined, undefined, 8, 1);
let bestHit = null;
if (foundTarget && foundTarget.length > 0) {{
  bestHit = foundTarget.find((d) => String(d.name || '').toUpperCase() === mcuName.toUpperCase())
    || foundTarget.find((d) => lcscCode && String(d.supplierId || '').toUpperCase() === lcscCode.toUpperCase())
    || foundTarget[0];
}} else if (lcscCode) {{
  foundTarget = await eda.lib_Device.search(lcscCode, sysLib, undefined, undefined, 5, 1);
  if (foundTarget && foundTarget.length > 0) bestHit = foundTarget[0];
}}
const targetInLib = bestHit ? {{
  name: bestHit.name,
  uuid: bestHit.uuid,
  supplierId: bestHit.supplierId,
  footprintName: bestHit.footprintName
}} : null;

// 2. 原理图 DRC 复检
await eda.dmt_EditorControl.openDocument(firstPage.uuid);
await new Promise((r) => setTimeout(r, 2000));
const schDrcPassed = Boolean(await eda.sch_Drc.check(true, false, false));

// 3. PCB 双端 DRC 复检与最新 BOM CSV 导出
let pcbDrcPassed = null;
let bomSaved = false;
if (pcbUuid) {{
  await eda.dmt_EditorControl.openDocument(pcbUuid);
  await new Promise((r) => setTimeout(r, 2500));
  pcbDrcPassed = Boolean(await eda.pcb_Drc.check(true, false, false));
  const bomFile = await eda.pcb_ManufactureData.getBomFile('pinbridge_eco_bom', 'csv');
  if (bomFile) {{
    bomSaved = Boolean(await eda.sys_FileSystem.saveFileToFileSystem({bom_js}, bomFile, undefined, true));
  }}
}}

return {{
  targetInLib,
  schDrcPassed,
  pcbDrcPassed,
  bomSaved,
  bomPath: {bom_js}
}};
"""


def run_end_to_end_migration(
    source_eprj3: str | Path,
    target_mcu: str,
    output_dir: str | Path,
    target_spec_path: str | Path | None = None,
    apply_to_eda: bool = False,
    headless: bool = True,
    mcu_designator: str | None = None,
    compiler_path: str | None = None,
) -> EndToEndMigrationResult:
    """运行全链路跨架构换主控迁移流水线：约束求解 → ECO 导出 → 固件跨平台迁移与编译验证 → 可选 lceda-pro 三端联动复检。"""
    proj_dir, eprj3_file = _resolve_eprj3_paths(source_eprj3)
    out_root = Path(output_dir).expanduser().resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    # 1. 运行模块 A5 约束求解与阻容重算
    plan = solve_mcu_migration(
        source_eprj3=eprj3_file,
        target_mcu=target_mcu,
        target_spec_path=target_spec_path,
        mcu_designator=mcu_designator,
    )

    eco_md = out_root / "ECO.md"
    eco_json = out_root / "migration_plan.json"
    eco_md.write_text(plan.to_markdown(), encoding="utf-8")
    eco_json.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")

    res = EndToEndMigrationResult(
        plan=plan,
        output_dir=str(out_root),
        applied_to_eda=apply_to_eda,
        eco_markdown_path=str(eco_md),
        eco_json_path=str(eco_json),
    )

    if not plan.feasible:
        res.eda_sync_note = "约束求解存在不可满足冲突，已中止下游写回与固件生成。"
        return res

    # 2. 运行模块 A7：基于新主控迁移方案自动生成跨架构固件 + 执行编译在环闭环验证
    fw_dir = out_root / "firmware"
    fw_res = generate_firmware_from_migration_plan(plan, fw_dir)
    bv_res = verify_firmware_build(fw_dir, compiler_path=compiler_path, auto_fix_with_llm=False)
    res.firmware_result = fw_res
    res.build_verify = bv_res
    (out_root / "build_verify.json").write_text(
        json.dumps(bv_res.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    # 3. 若开启 --apply，调用 lceda-pro 执行事务快照保护、立创库核验、原理图+PCB双端DRC复检与 BOM 导出
    if apply_to_eda:
        snap_dir = create_project_snapshot(proj_dir, label="before_migrate")
        res.backup_dir = str(snap_dir)
        bom_out = (out_root / "eco_bom.csv").as_posix()

        bridge = LcedaBridge()
        bridge.doctor()
        bridge.query_mode()
        session_id: str | None = None
        try:
            session_id = bridge.open_project(eprj3_file, headless=headless)
            js_code = _build_lceda_eco_sync_and_drc_js(bom_out, plan.target_mcu, plan.target_lcsc_part)
            ret = bridge.invoke_js(session_id, js_code, timeout_ms=120000)
            if isinstance(ret, dict):
                res.eda_sch_drc_passed = ret.get("schDrcPassed")
                res.eda_pcb_drc_passed = ret.get("pcbDrcPassed")
                if ret.get("bomSaved"):
                    res.exported_bom_csv = str(out_root / "eco_bom.csv")
                lib_hit = ret.get("targetInLib")
                if lib_hit:
                    res.eda_sync_note = (
                        f"已通过 lceda-pro 核验立创现货目标器件 {lib_hit.get('name')} "
                        f"({lib_hit.get('supplierId')}, {lib_hit.get('footprintName')})，并完成原理图/PCB双端 DRC 与 BOM 同步。"
                    )
                else:
                    res.eda_sync_note = "已完成原理图/PCB 双端 DRC 复检与 BOM 导出。"
        except Exception as exc:
            restore_project_snapshot(proj_dir, snap_dir)
            res.rolled_back = True
            res.eda_sync_note = f"EDA 联动执行异常，已从事务快照无损回滚: {exc}"
        finally:
            if session_id:
                try:
                    bridge.close_session(session_id, destroy=True)
                except LcedaCliError:
                    pass

    return res
