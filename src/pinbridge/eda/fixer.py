"""模块 A6-1：基于嘉立创 EDA CLI (lceda-pro) 的原理图自动写回修复、事务快照回滚与 DRC 二次复检闭环。"""

from __future__ import annotations

import json
import re
import shutil
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pinbridge.datasheet import extract_board_specs_from_eprj3
from pinbridge.eda.bridge import LcedaBridge, LcedaCliError
from pinbridge.eda.eprj3_parser import _resolve_eprj3_paths, parse_eprj3_project
from pinbridge.eda.snapshot import create_project_snapshot, restore_project_snapshot
from pinbridge.rules.engine import FixSuggestion, run_cross_datasheet_rules

RESISTOR_PART_MAP = {
    "4.7k": "0402WGF4701TCE",
    "4.7kΩ": "0402WGF4701TCE",
    "5.1k": "0402WGF5101TCE",
    "5.1kΩ": "0402WGF5101TCE",
    "10k": "0402WGF1002TCE",
    "10kΩ": "0402WGF1002TCE",
    "22": "0402WGF220JTCE",
    "22Ω": "0402WGF220JTCE",
}


@dataclass
class FixExecutionResult:
    project_name: str
    eprj3_path: str
    dry_run: bool
    planned_actions: list[dict[str, Any]] = field(default_factory=list)
    applied_actions: list[dict[str, Any]] = field(default_factory=list)
    skipped_actions: list[dict[str, Any]] = field(default_factory=list)
    sch_drc_passed: bool | None = None
    sch_drc_violation_count: int | None = None
    before_issue_count: int = 0
    after_issue_count: int = 0
    rolled_back: bool = False
    error_message: str | None = None
    backup_dir: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _next_resistor_designator(existing_refs: set[str], count: int) -> list[str]:
    max_r = 0
    for ref in existing_refs:
        m = re.match(r"^R(\d+)$", ref, re.IGNORECASE)
        if m:
            max_r = max(max_r, int(m.group(1)))
    return [f"R{max_r + i + 1}" for i in range(count)]


def _build_lceda_fix_js(resistor_tasks: list[dict[str, Any]], mark_nc: bool) -> str:
    tasks_json = json.dumps(resistor_tasks, ensure_ascii=False)
    mark_nc_js = "true" if mark_nc else "false"
    return f"""
const pInfo = await eda.dmt_Project.getCurrentProjectInfo();
if (!pInfo || !pInfo.data || !pInfo.data.length) {{
  throw new Error('无法获取当前打开的工程结构信息');
}}
const projectId = pInfo.uuid;
const schInfo = pInfo.data[0].schematic;
const schName = schInfo.name;
const firstPage = schInfo.page[0];
await eda.dmt_EditorControl.openDocument(firstPage.uuid);
await new Promise((r) => setTimeout(r, 2000));

const applied = [];
const tasks = {tasks_json};

if (tasks.length > 0) {{
  const sysLib = await eda.lib_LibrariesList.getSystemLibraryUuid();
  for (const t of tasks) {{
    const items = await eda.lib_Device.search(t.mpn, sysLib, undefined, undefined, 5, 1);
    if (!items || !items.length) {{
      throw new Error('系统库未检索到基础电阻器件: ' + t.mpn);
    }}
    const hit = items[0];
    const libRef = {{ libraryType: '3', libraryUuid: hit.libraryUuid || sysLib, uuid: hit.uuid }};
    const comp = await eda.sch_PrimitiveComponent.create(libRef, t.x, t.y, undefined, 90, false, true, true);
    const cid = comp.getState_PrimitiveId();
    const got = await eda.sch_PrimitiveComponent.get(cid);
    const pre = got.getState_OtherProperty();
    await eda.sch_PrimitiveComponent.modify(cid, {{ designator: t.ref, otherProperty: pre }});

    const pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(cid);
    const pmap = {{}};
    for (const p of pins) {{
      const num = String(p.getState_PinNumber ? p.getState_PinNumber() : p.pinNumber);
      const px = Number(p.getState_X ? p.getState_X() : p.x);
      const py = Number(p.getState_Y ? p.getState_Y() : p.y);
      pmap[num] = [px, py];
    }}
    const p1 = pmap['1'];
    const p2 = pmap['2'];
    if (!p1 || !p2) {{
      throw new Error('无法获取新放置电阻引脚坐标: ' + t.ref);
    }}
    const snap5Up = (v) => Math.ceil(v / 5) * 5;
    const len1 = snap5Up(Math.max(35, t.rail_net.length * 7.2 + 18));
    const len2 = snap5Up(Math.max(35, t.signal_net.length * 7.2 + 18));
    const dir1 = p1[1] >= t.y ? len1 : -len1;
    const dir2 = p2[1] >= t.y ? len2 : -len2;
    const w1 = await eda.sch_PrimitiveWire.create([[p1[0], p1[1], p1[0], p1[1] + dir1]], t.rail_net);
    const w2 = await eda.sch_PrimitiveWire.create([[p2[0], p2[1], p2[0], p2[1] + dir2]], t.signal_net);

    // 同步调整新连线的网络标签锚点，确保向下引出标签完全位于器件下方，不与电阻本体重合
    const allAttrs = await eda.sch_PrimitiveAttribute.getAll();
    const placeStubLabel = async (wireObj, pinPt, dy, netStr) => {{
      if (!wireObj || !wireObj.getState_PrimitiveId) return;
      const wid = wireObj.getState_PrimitiveId();
      const nameAttr = allAttrs.find((a) => a.getState_ParentPrimitiveId && a.getState_ParentPrimitiveId() === wid && a.getState_Key && a.getState_Key() === 'Name');
      if (!nameAttr) return;
      const textW = Math.ceil(netStr.length * 7.2);
      const ay = dy > 0 ? Math.round(pinPt[1] + 13) : Math.round(Math.max(pinPt[1] + dy + 2, pinPt[1] - 13 - textW));
      await eda.sch_PrimitiveAttribute.modify(nameAttr.getState_PrimitiveId(), {{ x: pinPt[0], y: ay, rotation: 90 }});
    }};
    await placeStubLabel(w1, p1, dir1, t.rail_net);
    await placeStubLabel(w2, p2, dir2, t.signal_net);

    applied.push({{
      action: t.action_type,
      ref: t.ref,
      mpn: t.mpn,
      signal_net: t.signal_net,
      rail_net: t.rail_net,
      pos: [t.x, t.y]
    }});
  }}
}}

if ({mark_nc_js}) {{
  await eda.sch_Document.save();
  await new Promise((r) => setTimeout(r, 4000));
  const drcPre = await eda.sch_Drc.check(true, false, true);
  const floatRule = Array.isArray(drcPre) ? drcPre.find((x) => x.rule === 'CHECKFLOATPIN') : null;
  let ncCount = 0;
  for (const p of (floatRule ? floatRule.primitives : [])) {{
    const compId = String(p.primitiveId).split('-')[0];
    const r = await eda.sch_SourcePin.setNoConnect({{
      projectId,
      schematicName: schName,
      pageName: firstPage.name,
      primitiveId: compId,
      pinId: p.primitiveId,
      noConnect: true
    }});
    if (r && r.ok) ncCount++;
  }}
  applied.push({{ action: 'set_no_connect', marked_count: ncCount }});
}}

await eda.sch_Document.save();
await new Promise((r) => setTimeout(r, 6000));
const drcVerbose = await eda.sch_Drc.check(true, false, true);
const drcPassed = await eda.sch_Drc.check(true, false, false);

return {{
  applied,
  drcPassed: Boolean(drcPassed),
  drcViolationCount: Array.isArray(drcVerbose) ? drcVerbose.length : 0,
  drcSample: Array.isArray(drcVerbose) ? drcVerbose.slice(0, 5) : []
}};
"""


def run_auto_fix(
    target_path: str | Path,
    apply_changes: bool = False,
    extra_pullups: list[str] | None = None,
    headless: bool = True,
    mcu_designator: str | None = None,
) -> FixExecutionResult:
    """生成并（在 --apply 时）通过 lceda-pro CLI 真实执行原理图修复与二次 DRC 复检。"""
    proj_dir, eprj3_file = _resolve_eprj3_paths(target_path)
    sem_before = parse_eprj3_project(target_path=eprj3_file, mcu_designator=mcu_designator)
    specs_before = extract_board_specs_from_eprj3(eprj3_file, use_llm=False)
    _, findings_before, _ = run_cross_datasheet_rules(sem_before, specs_before)

    suggestions: list[FixSuggestion] = [f.fix_suggestion for f in findings_before if f.fix_suggestion is not None]

    for spec_str in extra_pullups or []:
        parts = [x.strip() for x in spec_str.split(":")]
        if len(parts) < 2:
            raise ValueError(f"--add-pullup 格式错误 '{spec_str}'，应为 <信号网络>:<电源轨>[:阻值]，例如 SPI1_CS:3V3:10k")
        sig_net, rail_net = parts[0], parts[1]
        val = parts[2] if len(parts) >= 3 and parts[2] else "10kΩ"
        act_type = "add_pulldown" if rail_net.upper() == "GND" else "add_pullup"
        suggestions.append(
            FixSuggestion(
                action_type=act_type,
                target_designator=sem_before.primary_mcu or "U1",
                target_net=sig_net,
                params={"value": val, "to_net": rail_net},
                description=f"在 {sig_net} 与 {rail_net} 之间自动放置 {val} 电阻并连线。",
            )
        )

    existing_refs = set(sem_before.components.keys())
    p1_comps = [c for c in sem_before.components.values() if c.sheet_name == sem_before.sheets[0]]
    base_x = int(max((c.x for c in p1_comps), default=800)) + 80
    base_y = 860

    resistor_suggestions = [s for s in suggestions if s.action_type in ("add_pullup", "add_pulldown")]
    new_r_refs = _next_resistor_designator(existing_refs, len(resistor_suggestions))

    resistor_tasks: list[dict[str, Any]] = []
    planned: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []

    r_idx = 0
    mark_nc = False
    seen_nets: set[str] = set()

    for s in suggestions:
        if s.action_type in ("add_pullup", "add_pulldown"):
            sig_net = s.target_net
            if not sig_net or sig_net in seen_nets:
                continue
            seen_nets.add(sig_net)
            val_str = str(s.params.get("value", "10kΩ"))
            rail_net = str(s.params.get("to_net", "GND" if s.action_type == "add_pulldown" else "3V3"))
            mpn = RESISTOR_PART_MAP.get(val_str.lower(), RESISTOR_PART_MAP.get(val_str, "0402WGF1002TCE"))
            assigned_ref = new_r_refs[r_idx]
            task_item = {
                "action_type": s.action_type,
                "ref": assigned_ref,
                "value": val_str,
                "mpn": mpn,
                "signal_net": sig_net,
                "rail_net": rail_net,
                "x": base_x + r_idx * 60,
                "y": base_y,
                "description": s.description,
            }
            r_idx += 1
            resistor_tasks.append(task_item)
            planned.append(task_item)
        elif s.action_type == "set_no_connect":
            mark_nc = True
            planned.append(
                {
                    "action_type": "set_no_connect",
                    "target_designator": s.target_designator,
                    "pins": s.params.get("pins", []),
                    "description": s.description,
                }
            )
        else:
            skipped.append(
                {
                    "action_type": s.action_type,
                    "target": f"{s.target_designator} ({s.target_net})",
                    "reason": "需人工确认选型或拓扑变更，已保留在审查建议清单中",
                    "description": s.description,
                }
            )

    before_cnt = sum(1 for f in findings_before if f.severity in ("CRITICAL", "ERROR", "WARNING"))
    result = FixExecutionResult(
        project_name=sem_before.project_name,
        eprj3_path=str(eprj3_file),
        dry_run=(not apply_changes),
        planned_actions=planned,
        skipped_actions=skipped,
        before_issue_count=before_cnt,
        after_issue_count=before_cnt,
    )

    if not apply_changes or not planned:
        return result

    snap_dir = create_project_snapshot(proj_dir, label="before_fix")
    result.backup_dir = str(snap_dir)

    bridge = LcedaBridge()
    bridge.doctor()
    bridge.query_mode()

    session_id: str | None = None
    try:
        session_id = bridge.open_project(eprj3_file, headless=headless)
        js_code = _build_lceda_fix_js(resistor_tasks=resistor_tasks, mark_nc=mark_nc)
        cli_ret = bridge.invoke_js(session_id=session_id, js_code=js_code, timeout_ms=120000)
        if isinstance(cli_ret, dict):
            result.applied_actions = list(cli_ret.get("applied") or [])
            result.sch_drc_passed = bool(cli_ret.get("drcPassed"))
            result.sch_drc_violation_count = int(cli_ret.get("drcViolationCount", 0))
    except Exception as exc:
        restore_project_snapshot(proj_dir, snap_dir)
        result.rolled_back = True
        result.error_message = f"执行修复时捕获异常，已从事务快照自动无损回滚工程: {exc}"
        return result
    finally:
        if session_id:
            try:
                bridge.close_session(session_id, destroy=True)
            except LcedaCliError:
                pass

    sem_after = parse_eprj3_project(target_path=eprj3_file, mcu_designator=mcu_designator)
    specs_after = extract_board_specs_from_eprj3(eprj3_file, use_llm=False)
    _, findings_after, _ = run_cross_datasheet_rules(sem_after, specs_after)
    result.after_issue_count = sum(1 for f in findings_after if f.severity in ("CRITICAL", "ERROR", "WARNING"))
    return result
