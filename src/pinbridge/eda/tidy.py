"""原理图防重叠自动整理模块：自动拉长过短引脚短线、消除网络标签/引脚编号/元件体文字重叠，并在事务快照保护下校验电气零变更与 DRC。"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from pinbridge.eda.bridge import LcedaBridge, LcedaCliError
from pinbridge.eda.eprj3_parser import _resolve_eprj3_paths, parse_eprj3_project
from pinbridge.eda.snapshot import create_project_snapshot, restore_project_snapshot


@dataclass
class TidyPageReport:
    page_name: str
    wires_scanned: int = 0
    stubs_tidied: int = 0
    labels_repositioned: int = 0
    labels_font_scaled: int = 0
    comp_attrs_adjusted: int = 0


@dataclass
class TidyExecutionResult:
    project_name: str
    eprj3_path: str
    dry_run: bool
    pages: list[TidyPageReport] = field(default_factory=list)
    total_stubs_tidied: int = 0
    total_labels_repositioned: int = 0
    total_comp_attrs_adjusted: int = 0
    sch_drc_passed: bool | None = None
    sch_drc_violation_count: int | None = None
    netlist_preserved: bool | None = None
    rolled_back: bool = False
    error_message: str | None = None
    backup_dir: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _build_lceda_tidy_js(
    apply_changes: bool,
    page_filter: str | None = None,
    focus_ref: str | None = None,
) -> str:
    """生成在嘉立创 EDA 客户端中执行的碰撞感知原理图防重叠整理脚本。"""
    apply_js = "true" if apply_changes else "false"
    page_filter_js = json.dumps(page_filter) if page_filter else "null"
    focus_ref_js = json.dumps(focus_ref) if focus_ref else "null"

    return f"""
const APPLY = {apply_js};
const PAGE_FILTER = {page_filter_js};
const FOCUS_REF = {focus_ref_js};

const pInfo = await eda.dmt_Project.getCurrentProjectInfo();
if (!pInfo || !pInfo.data || !pInfo.data.length) {{
  throw new Error('无法读取活动工程结构信息');
}}
const pages = pInfo.data[0].schematic.page || [];
const pageReports = [];

const snap5Up = (v) => Math.ceil(v / 5) * 5;
const snap5Down = (v) => Math.floor(v / 5) * 5;
const ptKey = (x, y) => Math.round(x) + ',' + Math.round(y);

for (const pg of pages) {{
  if (PAGE_FILTER && pg.name !== PAGE_FILTER) continue;
  let comps = null;
  for (let attempt = 0; attempt < 8; attempt++) {{
    await eda.dmt_EditorControl.openDocument(pg.uuid);
    await new Promise((r) => setTimeout(r, 1200));
    try {{
      comps = await eda.sch_PrimitiveComponent.getAll();
      if (Array.isArray(comps)) break;
    }} catch (e) {{
      if (attempt === 7) throw e;
    }}
  }}
  const wires = await eda.sch_PrimitiveWire.getAll();
  const attrs = await eda.sch_PrimitiveAttribute.getAll();

  // 1. 收集所有器件包围盒与引脚坐标（含引脚编号溢出宽度计算）
  const pinMap = new Map();
  const compBoxes = [];
  for (const c of comps) {{
    const cid = c.getState_PrimitiveId();
    const ref = c.getState_Designator ? String(c.getState_Designator() || '') : '';
    const cx = Number(c.getState_X());
    const cy = Number(c.getState_Y());
    const pins = await eda.sch_PrimitiveComponent.getAllPinsByPrimitiveId(cid) || [];
    let minX = cx - 8, maxX = cx + 8, minY = cy - 8, maxY = cy + 8;
    const compPins = [];
    for (const p of pins) {{
      const px = Number(p.getState_X());
      const py = Number(p.getState_Y());
      const plen = Number(p.getState_PinLength ? p.getState_PinLength() : 10) || 10;
      const pnum = String(p.getState_PinNumber ? (p.getState_PinNumber() || '') : '');
      const prot = Number(p.getState_Rotation ? p.getState_Rotation() : 0) || 0;
      minX = Math.min(minX, px); maxX = Math.max(maxX, px);
      minY = Math.min(minY, py); maxY = Math.max(maxY, py);
      const info = {{ cid, ref, px, py, plen, pnum, prot }};
      pinMap.set(ptKey(px, py), info);
      compPins.push(info);
    }}
    compBoxes.push({{ cid, ref, cx, cy, minX, maxX, minY, maxY, pins: compPins }});
  }}

  // 2. 统计导线端点度数，精准识别单引脚悬空短线 (stub)
  const deg = new Map();
  for (const w of wires) {{
    const l = w.getState_Line ? w.getState_Line() : null;
    if (!l || l.length < 4) continue;
    const k1 = ptKey(l[0], l[1]);
    const k2 = ptKey(l[l.length - 2], l[l.length - 1]);
    deg.set(k1, (deg.get(k1) || 0) + 1);
    deg.set(k2, (deg.get(k2) || 0) + 1);
  }}

  const attrByParent = new Map();
  for (const a of attrs) {{
    const pid = a.getState_ParentPrimitiveId ? a.getState_ParentPrimitiveId() : null;
    if (!pid) continue;
    if (!attrByParent.has(pid)) attrByParent.set(pid, []);
    attrByParent.get(pid).push(a);
  }}

  // 预先整理所有候选 stub 及其方向，便于双向对向短线中点限位防短路
  const stubs = [];
  for (const w of wires) {{
    const wid = w.getState_PrimitiveId();
    const net = w.getState_Net ? String(w.getState_Net() || '').trim() : '';
    const l = w.getState_Line ? w.getState_Line() : null;
    if (!net || !l || l.length !== 4) continue;
    const [x1, y1, x2, y2] = l.map(Number);
    const k1 = ptKey(x1, y1), k2 = ptKey(x2, y2);
    const p1 = pinMap.get(k1), p2 = pinMap.get(k2);
    let px, py, fx, fy, pinInfo;
    if (p1 && !p2 && deg.get(k1) === 1 && deg.get(k2) === 1) {{
      px = x1; py = y1; fx = x2; fy = y2; pinInfo = p1;
    }} else if (p2 && !p1 && deg.get(k2) === 1 && deg.get(k1) === 1) {{
      px = x2; py = y2; fx = x1; fy = y1; pinInfo = p2;
    }} else {{
      continue;
    }}
    const dx = fx - px, dy = fy - py;
    const origLen = Math.hypot(dx, dy);
    if (origLen < 1) continue;
    let ux = 0, uy = 0;
    if (Math.abs(dy) < 0.5) {{ ux = dx > 0 ? 1 : -1; }}
    else if (Math.abs(dx) < 0.5) {{ uy = dy > 0 ? 1 : -1; }}
    else continue;

    stubs.push({{ wid, net, px, py, fx, fy, ux, uy, origLen, pinInfo }});
  }}

  // 射线碰撞安全距离计算：绝不触碰任何其他元件包围盒、对向引脚或其他导线
  function computeMaxSafeLen(st) {{
    let maxDist = 140;
    const {{ px, py, ux, uy, wid, pinInfo }} = st;
    const AIR_GAP = 12;

    // 2a. 检查其他器件包围盒
    for (const box of compBoxes) {{
      if (box.cid === pinInfo.cid) continue;
      const bMinX = box.minX - 8, bMaxX = box.maxX + 8;
      const bMinY = box.minY - 8, bMaxY = box.maxY + 8;
      if (ux !== 0) {{
        if (py >= bMinY && py <= bMaxY) {{
          const edge = ux > 0 ? bMinX : bMaxX;
          const d = (edge - px) * ux;
          if (d > 0) maxDist = Math.min(maxDist, d - AIR_GAP);
        }}
      }} else {{
        if (px >= bMinX && px <= bMaxX) {{
          const edge = uy > 0 ? bMinY : bMaxY;
          const d = (edge - py) * uy;
          if (d > 0) maxDist = Math.min(maxDist, d - AIR_GAP);
        }}
      }}
    }}

    // 2b. 检查同走廊内对向或前方其他 stub，留出至少 10 mil 空气间隙（对向均分）
    for (const other of stubs) {{
      if (other.wid === wid) continue;
      if (ux !== 0) {{
        if (Math.abs(other.py - py) <= 12) {{
          const d = (other.px - px) * ux;
          if (d > 0) {{
            if (other.ux === -ux) {{
              maxDist = Math.min(maxDist, (d - 10) / 2);
            }} else {{
              maxDist = Math.min(maxDist, d - AIR_GAP);
            }}
          }}
        }}
      }} else {{
        if (Math.abs(other.px - px) <= 12) {{
          const d = (other.py - py) * uy;
          if (d > 0) {{
            if (other.uy === -uy) {{
              maxDist = Math.min(maxDist, (d - 10) / 2);
            }} else {{
              maxDist = Math.min(maxDist, d - AIR_GAP);
            }}
          }}
        }}
      }}
    }}

    // 2c. 检查非自身普通导线
    for (const w of wires) {{
      if (w.getState_PrimitiveId() === wid) continue;
      const l = w.getState_Line ? w.getState_Line() : null;
      if (!l || l.length < 4) continue;
      const wx1 = Math.min(l[0], l[2]), wx2 = Math.max(l[0], l[2]);
      const wy1 = Math.min(l[1], l[3]), wy2 = Math.max(l[1], l[3]);
      if (ux !== 0) {{
        if (py >= wy1 - 5 && py <= wy2 + 5) {{
          const nearX = ux > 0 ? wx1 : wx2;
          const d = (nearX - px) * ux;
          if (d > 1) maxDist = Math.min(maxDist, d - 10);
        }}
      }} else {{
        if (px >= wx1 - 5 && px <= wx2 + 5) {{
          const nearY = uy > 0 ? wy1 : wy2;
          const d = (nearY - py) * uy;
          if (d > 1) maxDist = Math.min(maxDist, d - 10);
        }}
      }}
    }}

    return Math.max(st.origLen, snap5Down(Math.max(st.origLen, maxDist)));
  }}

  let stubsTidied = 0;
  let labelsRepositioned = 0;
  let labelsFontScaled = 0;
  let compAttrsAdjusted = 0;

  const estimateTextWidth = (text, fontSize) => {{
    let w = 0;
    for (const ch of String(text || '')) {{
      if ('MWGOQD_'.includes(ch)) w += 7.8;
      else if ('IL1|:!'.includes(ch)) w += 4.2;
      else w += 6.9;
    }}
    return Math.ceil(w * ((fontSize || 10) / 10));
  }};

  // 第一阶段：计算每个短线的目标几何与标签位置，先统一完成所有导线长度修改（避免与子属性修改竞态）
  const labelPlanByWire = new Map();
  for (const st of stubs) {{
    const pinNumOverhang = Math.max(0, st.pinInfo.pnum.length * 6.0 - st.pinInfo.plen);
    const clearance = Math.ceil(13 + pinNumOverhang);
    const fullTextW = estimateTextWidth(st.net, 10);
    const wantLen = snap5Up(Math.max(35, clearance + fullTextW + 8));
    const maxSafe = computeMaxSafeLen(st);
    const targetLen = Math.max(st.origLen, Math.min(wantLen, maxSafe));

    // 若空间紧凑（如 256 颗高密度 LED 阵列），自适应轻微缩小网络标签字号避免与器件碰撞
    let targetFontSize = 10;
    const availForText = targetLen - clearance - 2;
    if (availForText < fullTextW && fullTextW > 0) {{
      targetFontSize = Math.max(5, Math.min(10, Math.floor(10 * availForText / fullTextW)));
    }}
    const actualTextW = estimateTextWidth(st.net, targetFontSize);

    const newFx = st.px + st.ux * targetLen;
    const newFy = st.py + st.uy * targetLen;
    const wireChanged = Math.abs(newFx - st.fx) > 0.5 || Math.abs(newFy - st.fy) > 0.5;

    // 计算零重叠网络标签精确锚点（JLCEDA 线名默认左下角对齐，rot=0 向右、rot=90 向上）
    let ax, ay, arot;
    if (st.ux < 0) {{
      ax = Math.round(Math.max(newFx + 2, st.px - clearance - actualTextW));
      ay = st.py;
      arot = 0;
    }} else if (st.ux > 0) {{
      ax = Math.round(st.px + clearance);
      ay = st.py;
      arot = 0;
    }} else if (st.uy > 0) {{
      ax = st.px;
      ay = Math.round(st.py + clearance);
      arot = 90;
    }} else {{
      ax = st.px;
      ay = Math.round(Math.max(newFy + 2, st.py - clearance - actualTextW));
      arot = 90;
    }}

    labelPlanByWire.set(st.wid, {{ ax, ay, arot, targetFontSize }});

    if (wireChanged) {{
      stubsTidied++;
      if (APPLY) {{
        await eda.sch_PrimitiveWire.modify(st.wid, {{
          line: [st.px, st.py, newFx, newFy],
          net: st.net
        }});
        // 核验极少数情况下客户端并发写丢包，如未更新则自动重试一次
        const checkW = await eda.sch_PrimitiveWire.get(st.wid);
        const curL = checkW && checkW.getState_Line ? checkW.getState_Line() : null;
        if (curL && Math.hypot(curL[2] - curL[0], curL[3] - curL[1]) < targetLen - 2) {{
          await new Promise((r) => setTimeout(r, 30));
          await eda.sch_PrimitiveWire.modify(st.wid, {{
            line: [st.px, st.py, newFx, newFy],
            net: st.net
          }});
        }}
      }}
    }}
  }}

  // 等待客户端提交所有导线几何变更后，再重新读取最新属性列表并统一精确定位网络标签
  let freshAttrs = attrs;
  if (APPLY && stubsTidied > 0) {{
    await new Promise((r) => setTimeout(r, 400));
    freshAttrs = await eda.sch_PrimitiveAttribute.getAll();
  }}
  const freshAttrByParent = new Map();
  for (const a of freshAttrs) {{
    const pid = a.getState_ParentPrimitiveId ? a.getState_ParentPrimitiveId() : null;
    if (!pid) continue;
    if (!freshAttrByParent.has(pid)) freshAttrByParent.set(pid, []);
    freshAttrByParent.get(pid).push(a);
  }}

  for (const [wid, plan] of labelPlanByWire.entries()) {{
    const wAttrs = (freshAttrByParent.get(wid) || []).filter(
      (a) => a.getState_Key && a.getState_Key() === 'Name'
    );
    for (const a of wAttrs) {{
      const curX = Number(a.getState_X());
      const curY = Number(a.getState_Y());
      const curRot = a.getState_Rotation ? Number(a.getState_Rotation() || 0) : 0;
      const curFs = a.getState_FontSize ? Number(a.getState_FontSize() || 10) : 10;
      const needMove = Math.abs(curX - plan.ax) > 1 || Math.abs(curY - plan.ay) > 1 || curRot !== plan.arot || plan.targetFontSize !== curFs;
      if (needMove) {{
        labelsRepositioned++;
        if (plan.targetFontSize < 10) labelsFontScaled++;
        if (APPLY) {{
          const patch = {{ x: plan.ax, y: plan.ay, rotation: plan.arot }};
          if (plan.targetFontSize < 10) patch.fontSize = plan.targetFontSize;
          await eda.sch_PrimitiveAttribute.modify(a.getState_PrimitiveId(), patch);
        }}
      }}
    }}
  }}

  // 3. 检查元件 Designator/Name 可见文字是否落入自身包围盒内，若有碰撞则自动外移至干净边缘
  for (const box of compBoxes) {{
    const cAttrs = (attrByParent.get(box.cid) || []).filter(
      (a) => a.getState_ValueVisible && a.getState_ValueVisible() &&
             (a.getState_Key() === 'Designator' || a.getState_Key() === 'Name')
    );
    const bodyW = box.maxX - box.minX;
    const bodyH = box.maxY - box.minY;
    for (const a of cAttrs) {{
      const ax = a.getState_X(), ay = a.getState_Y();
      if (ax == null || ay == null) continue;
      const insideBody = (bodyW >= 20 && bodyH >= 20) &&
                         (ax > box.minX + 3 && ax < box.maxX - 3 && ay > box.minY + 3 && ay < box.maxY - 3);
      if (insideBody) {{
        compAttrsAdjusted++;
        const newAx = box.minX + 10;
        const newAy = a.getState_Key() === 'Designator' ? (box.maxY + 10) : (box.minY - 12);
        if (APPLY) {{
          await eda.sch_PrimitiveAttribute.modify(a.getState_PrimitiveId(), {{ x: newAx, y: newAy, rotation: 0 }});
        }}
      }}
    }}
  }}

  pageReports.push({{
    page_name: pg.name,
    wires_scanned: wires.length,
    stubs_tidied: stubsTidied,
    labels_repositioned: labelsRepositioned,
    labels_font_scaled: labelsFontScaled,
    comp_attrs_adjusted: compAttrsAdjusted,
  }});

  if (APPLY) {{
    await eda.sch_Document.save();
  }}
}}

// 切回第 1 页并可选缩放聚焦到指定器件（如 USB1）方便用户即时对比
if (pages.length > 0) {{
  await eda.dmt_EditorControl.openDocument(pages[0].uuid);
  await new Promise((r) => setTimeout(r, 800));
  if (FOCUS_REF) {{
    const comps = await eda.sch_PrimitiveComponent.getAll();
    const hit = comps.find((c) => c.getState_Designator && c.getState_Designator() === FOCUS_REF);
    if (hit) {{
      try {{
        await eda.sch_SelectControl.doSelectPrimitives([hit.getState_PrimitiveId()]);
        await eda.dmt_EditorControl.zoomToSelectedPrimitives();
      }} catch (e) {{}}
    }}
  }}
}}

let drcPassed = null;
let drcViolationCount = null;
if (APPLY) {{
  await new Promise((r) => setTimeout(r, 3000));
  const drcVerbose = await eda.sch_Drc.check(true, false, true);
  const drcOk = await eda.sch_Drc.check(true, false, false);
  drcPassed = Boolean(drcOk);
  drcViolationCount = Array.isArray(drcVerbose) ? drcVerbose.length : 0;
}}

return {{
  pages: pageReports,
  drcPassed,
  drcViolationCount,
}};
"""


def _pin_net_signature(sem) -> dict[tuple[str, str], str]:
    """提取全板 (元件位号, 引脚编号) -> 标准化网络名 签名，用于校验整理前后电气连通性 100% 零变动。"""
    sig: dict[tuple[str, str], str] = {}
    for ref, comp in sem.components.items():
        for pin_num, pin in comp.pins.items():
            if pin.net:
                sig[(ref, str(pin_num))] = pin.net
    return sig


def run_schematic_tidy(
    target_path: str | Path,
    apply_changes: bool = False,
    page_name: str | None = None,
    headless: bool = True,
    keep_open: bool = False,
    focus_ref: str | None = None,
    existing_session: str | None = None,
) -> TidyExecutionResult:
    """运行原理图防重叠自动整理（支持事务快照回滚、DRC 复检与全网表零变更校验）。"""
    proj_dir, eprj3_file = _resolve_eprj3_paths(target_path)
    sem_before = parse_eprj3_project(target_path=eprj3_file)
    sig_before = _pin_net_signature(sem_before)

    result = TidyExecutionResult(
        project_name=sem_before.project_name,
        eprj3_path=str(eprj3_file),
        dry_run=(not apply_changes),
    )

    snap_dir: Path | None = None
    if apply_changes:
        snap_dir = create_project_snapshot(proj_dir, label="before_tidy")
        result.backup_dir = str(snap_dir)

    bridge = LcedaBridge()
    bridge.doctor()
    bridge.query_mode()

    session_id: str | None = existing_session
    opened_here = False
    try:
        if not session_id:
            session_id = bridge.open_project(eprj3_file, headless=headless)
            opened_here = True

        js_code = _build_lceda_tidy_js(
            apply_changes=apply_changes,
            page_filter=page_name,
            focus_ref=focus_ref,
        )
        ret = bridge.invoke_js(session_id, js_code, timeout_ms=180000)
        if isinstance(ret, dict):
            for p in ret.get("pages") or []:
                rep = TidyPageReport(
                    page_name=str(p.get("page_name", "")),
                    wires_scanned=int(p.get("wires_scanned", 0)),
                    stubs_tidied=int(p.get("stubs_tidied", 0)),
                    labels_repositioned=int(p.get("labels_repositioned", 0)),
                    labels_font_scaled=int(p.get("labels_font_scaled", 0)),
                    comp_attrs_adjusted=int(p.get("comp_attrs_adjusted", 0)),
                )
                result.pages.append(rep)
                result.total_stubs_tidied += rep.stubs_tidied
                result.total_labels_repositioned += rep.labels_repositioned
                result.total_comp_attrs_adjusted += rep.comp_attrs_adjusted
            if apply_changes:
                result.sch_drc_passed = ret.get("drcPassed")
                result.sch_drc_violation_count = ret.get("drcViolationCount")
    except Exception as exc:
        if apply_changes and snap_dir is not None:
            restore_project_snapshot(proj_dir, snap_dir)
            result.rolled_back = True
        result.error_message = f"原理图防重叠整理执行异常: {exc}"
        return result
    finally:
        if opened_here and session_id and not keep_open:
            try:
                bridge.close_session(session_id, destroy=True)
            except LcedaCliError:
                pass

    if apply_changes:
        sem_after = parse_eprj3_project(target_path=eprj3_file)
        sig_after = _pin_net_signature(sem_after)
        result.netlist_preserved = (sig_before == sig_after)
        if not result.netlist_preserved and snap_dir is not None:
            restore_project_snapshot(proj_dir, snap_dir)
            result.rolled_back = True
            diff_keys = set(sig_before.keys()) ^ set(sig_after.keys())
            changed_nets = [k for k in (set(sig_before.keys()) & set(sig_after.keys())) if sig_before[k] != sig_after[k]]
            result.error_message = (
                f"安全拦截：整理后检测到网络连通性变化 (新增/缺失引脚={len(diff_keys)}, 变网引脚={len(changed_nets)})，"
                "已自动从事务快照无损回滚！"
            )

    return result
