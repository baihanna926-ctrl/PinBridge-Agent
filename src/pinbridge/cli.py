"""PinBridge-Agent 命令行入口。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from pinbridge import __version__
from pinbridge.agent import run_full_audit
from pinbridge.codegen import diff_eprj3_revisions, generate_bringup_firmware, verify_firmware_build
from pinbridge.datasheet import (
    DatasheetExtractError,
    extract_board_specs_from_eprj3,
    extract_from_datasheet_file,
)
from pinbridge.eda.bridge import LcedaCliError
from pinbridge.eda.eprj3_parser import Eprj3ParseError, parse_eprj3_project
from pinbridge.eda.fixer import run_auto_fix
from pinbridge.eda.migrator import run_end_to_end_migration
from pinbridge.eda.pcb_router import run_pcb_auto_route
from pinbridge.eda.tidy import run_schematic_tidy
from pinbridge.solver import list_builtin_targets, solve_mcu_migration

DEFAULT_WIN_LCEDA_PATHS = (
    Path("C:/Program Files/lceda-pro/lceda-pro.exe"),
    Path("D:/Program Files/lceda-pro/lceda-pro.exe"),
)


def _load_dotenv_if_exists(env_path: Path) -> dict[str, str]:
    """轻量读取本地 .env 文件（不依赖第三方库）。"""
    values: dict[str, str] = {}
    if not env_path.is_file():
        return values
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        values[key.strip()] = val.strip().strip('"').strip("'")
    return values


def _get_config(key: str, dotenv_values: dict[str, str]) -> str:
    return os.environ.get(key) or dotenv_values.get(key, "")


def cmd_doctor(_args: argparse.Namespace) -> int:
    """检查本地 Python、环境变量与嘉立创 EDA CLI (lceda-pro) 就绪状态。"""
    print(f"PinBridge-Agent v{__version__} 环境自检\n" + "=" * 40)

    py_ver = sys.version_info
    py_ok = py_ver >= (3, 10)
    status_py = "[OK]" if py_ok else "[FAIL]"
    print(f"{status_py} Python 版本: {py_ver.major}.{py_ver.minor}.{py_ver.micro} (要求 >= 3.10)")

    env_file = Path.cwd() / ".env"
    dotenv_values = _load_dotenv_if_exists(env_file)
    if env_file.is_file():
        print(f"[OK] 配置文件: 已找到 {env_file}")
    else:
        print("[WARN] 配置文件: 未找到 .env（可复制 .env.example 为 .env 后填写）")

    cli_path = _get_config("LCEDA_CLI_PATH", dotenv_values)
    detected_cli: str | None = None
    if cli_path and Path(cli_path).exists():
        detected_cli = cli_path
    else:
        for candidate in ("lceda-pro", "easyeda-pro"):
            found = shutil.which(candidate)
            if found:
                detected_cli = found
                break
        if not detected_cli:
            for win_path in DEFAULT_WIN_LCEDA_PATHS:
                if win_path.exists():
                    detected_cli = str(win_path)
                    break

    if detected_cli:
        print(f"[OK] 嘉立创 EDA CLI 路径: {detected_cli}")
        try:
            proc = subprocess.run(
                [detected_cli, "doctor"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
            )
            raw = (proc.stdout or proc.stderr or "").strip()
            doc = json.loads(raw) if raw else {}
            if doc.get("ok"):
                val = doc.get("value") or {}
                ver = val.get("bridgeVersion", "unknown")
                ep = val.get("endpoint", "unknown")
                conn = val.get("connected", False)
                conn_tag = "已连接运行中客户端" if conn else "未连接窗口（执行任务时可通过 lceda-pro open 启动会话）"
                print(f"[OK] lceda-pro doctor: 版本={ver}, endpoint={ep}, 状态={conn_tag}")
            else:
                print(f"[WARN] lceda-pro doctor 返回异常: {raw[:200]}")
        except Exception as exc:
            print(f"[WARN] 调用 lceda-pro doctor 失败: {exc}")
    else:
        print("[WARN] 嘉立创 EDA CLI: 未检测到 lceda-pro，请安装 v4.1.60+ 客户端并在 .env 配置 LCEDA_CLI_PATH")

    api_key = _get_config("LLM_API_KEY", dotenv_values)
    model_name = _get_config("LLM_MODEL", dotenv_values) or "(未设置)"
    if api_key and api_key != "your_api_key_here":
        print(f"[OK] LLM 配置: 已配置 API Key，当前模型 = {model_name}")
    else:
        print(f"[WARN] LLM 配置: 尚未填写有效的 LLM_API_KEY（当前模型 = {model_name}）")

    print("=" * 40)
    return 0 if py_ok else 1


def cmd_parse(args: argparse.Namespace) -> int:
    """解析真实 .eprj3 工程（.esch2 原理图 + .epcb2 版图 + 可选网表），输出全板拓扑与空间扇出图谱。"""
    try:
        sem = parse_eprj3_project(
            target_path=args.project,
            mcu_designator=args.mcu,
            netlist_path=args.netlist,
        )
    except Eprj3ParseError as exc:
        print(f"[ERROR] 工程解析失败: {exc}", file=sys.stderr)
        return 2

    payload = sem.to_compact_dict(include_all_components=args.all_components)

    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 全板语义与空间图谱 JSON 已写入: {out_path}")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"工程名称: {sem.project_name}  ({sem.eprj3_path})")
    print(f"原理图页: {', '.join(sem.sheets)} | 元件总数: {sem.total_components} | 网络总数: {sem.total_nets}")
    print(f"电源轨  : {', '.join(sem.power_rails) or '(无)'} | 地网络: {', '.join(sem.ground_nets) or '(无)'}")

    if sem.pcb_summary:
        ps = sem.pcb_summary
        pad_pct = ps.pad_net_match_rate * 100
        print(
            f"PCB 版图: {', '.join(ps.pcb_files)} | {ps.copper_layer_count} 层 ({', '.join(ps.copper_layers)}) | "
            f"已布局元件={ps.placed_component_count} | 焊盘网络同步率={ps.pad_net_matched}/{ps.pad_net_checked} ({pad_pct:.2f}%)"
        )

    if sem.netlist_cross_check:
        cc = sem.netlist_cross_check
        rate_pct = cc["match_rate"] * 100
        print(
            f"网表互验: 对比 {cc['checked_pins']} 个引脚, 匹配 {cc['matched_pins']} 个 ({rate_pct:.2f}%)"
        )

    if not sem.primary_mcu:
        print("[WARN] 未自动识别到 MCU 主控器件，可通过 --mcu <位号> 指定。")
        return 0

    print("-" * 86)
    pcb_loc_str = ""
    if sem.mcu_pcb_placement:
        mp = sem.mcu_pcb_placement
        pcb_loc_str = f" | PCB={mp.side}@({mp.x_mm}mm, {mp.y_mm}mm)"
    print(
        f"主控 MCU: {sem.primary_mcu} | {sem.mcu_part_name} ({sem.mcu_package}, LCSC: {sem.mcu_lcsc_part}){pcb_loc_str}"
    )
    io_cnt = sum(1 for p in sem.mcu_pins if p.role == "connected_io")
    pwr_cnt = sum(1 for p in sem.mcu_pins if p.role in ("power", "gnd"))
    nc_cnt = sum(1 for p in sem.mcu_pins if p.role == "explicit_nc")
    flt_cnt = sum(1 for p in sem.mcu_pins if p.role == "floating")
    print(
        f"引脚统计: 共 {len(sem.mcu_pins)} 脚 (信号={io_cnt}, 电源/地={pwr_cnt}, 显式NC={nc_cnt}, 悬空未标NC={flt_cnt})"
    )
    print("-" * 86)
    for p in sem.mcu_pins:
        if p.role not in ("connected_io", "floating"):
            continue
        peer_desc = ", ".join(
            f"{pr.designator}.{pr.pin_number}({pr.part_name}"
            + (f"@{','.join(pr.supply_rails)}" if pr.supply_rails else "")
            + (f",{pr.pcb_sector}:{pr.pcb_distance_mm}mm" if pr.pcb_sector and pr.pcb_distance_mm is not None else "")
            + ")"
            for pr in p.peers
        )
        pas_desc = ", ".join(
            f"{pe.designator}[{pe.kind}:{pe.value}->{pe.other_net}]" for pe in p.passives
        )
        details = " | ".join(x for x in (peer_desc, pas_desc) if x)
        net_tag = p.net if p.net else "<FLOATING!>"
        sec_tag = f"[{p.dominant_pcb_sector:<2}]" if p.dominant_pcb_sector else "    "
        print(f"  Pin {p.pin_number:>2} ({p.pin_name:<18}) -> {net_tag:<14} {sec_tag} {details}")
    print("-" * 86)
    return 0


def cmd_extract_ds(args: argparse.Namespace) -> int:
    """从芯片手册 (.pdf/.txt/.md) 或真实 .eprj3 工程动态抽取结构化规格书 JSON。"""
    target = Path(args.source).expanduser().resolve()
    is_eprj3 = target.is_dir() or target.suffix.lower() == ".eprj3"

    try:
        if is_eprj3:
            specs = extract_board_specs_from_eprj3(
                eprj3_path=target,
                use_llm=args.use_llm,
                model_override=args.model,
            )
            payload = {name: sp.to_dict() for name, sp in specs.items()}
        else:
            spec = extract_from_datasheet_file(
                file_path=target,
                part_name=args.part,
                use_llm=args.use_llm,
                model_override=args.model,
            )
            specs = {spec.part_name: spec}
            payload = spec.to_dict()
    except (DatasheetExtractError, Eprj3ParseError) as exc:
        print(f"[ERROR] 手册规格抽取失败: {exc}", file=sys.stderr)
        return 2

    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[OK] 结构化芯片规格 JSON 已写入: {out_path}")

    if args.json:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0

    print(f"芯片手册动态规格抽取结果 (共 {len(specs)} 颗器件)")
    print("=" * 86)
    for part_name, sp in specs.items():
        e = sp.electrical
        vdd_txt = (
            f"{e.vdd_min_v}~{e.vdd_max_v}V"
            if (e.vdd_min_v is not None and e.vdd_max_v is not None)
            else (f"{e.vdd_nominal_v}V" if e.vdd_nominal_v is not None else "N/A")
        )
        extras = []
        if e.vout_v is not None:
            extras.append(f"Vout={e.vout_v}V")
        if e.max_output_current_ma is not None:
            extras.append(f"Imax={e.max_output_current_ma:g}mA")
        if e.dropout_mv is not None:
            extras.append(f"Vdrop={e.dropout_mv:g}mV")
        if e.theta_ja_c_per_w is not None:
            extras.append(f"θJA={e.theta_ja_c_per_w:g}°C/W")
        if e.vih_vdd_ratio is not None:
            extras.append(f"VIH>={e.vih_vdd_ratio}*VDD")
        ft_cnt = sum(1 for p in sp.pins if p.five_volt_tolerant is True)
        if ft_cnt:
            extras.append(f"5V-FT脚={ft_cnt}")

        print(f"- {part_name} [{sp.role} | {sp.architecture}] 封装={sp.package or 'N/A'} | 引脚={sp.pin_count} | 来源={sp.source}")
        print(f"    供电={vdd_txt}" + (f" | {' | '.join(extras)}" if extras else ""))
        if sp.datasheet_url:
            print(f"    Datasheet: {sp.datasheet_url}")
    print("=" * 86)
    return 0


def cmd_audit(args: argparse.Namespace) -> int:
    """运行跨芯片手册电气与热安全裕量定量审查（定量规则引擎 + 多模型 LLM 联合审计）。"""
    try:
        report = run_full_audit(
            target_path=args.project,
            mcu_designator=args.mcu,
            datasheets_path=args.datasheets,
            offline=args.offline,
            model_override=args.model,
            base_url_override=args.base_url,
        )
    except Eprj3ParseError as exc:
        print(f"[ERROR] 工程解析失败: {exc}", file=sys.stderr)
        return 2

    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.suffix.lower() == ".json":
            out_path.write_text(json.dumps(report.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            out_path.write_text(report.to_markdown(), encoding="utf-8")
        print(f"[OK] 跨手册安全裕量审计报告已写入: {out_path}")

    if args.json:
        print(json.dumps(report.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(report.to_markdown())

    counts = report.counts_by_severity()
    if args.fail_on_error and (counts["CRITICAL"] > 0 or counts["ERROR"] > 0):
        return 1
    return 0


def cmd_solve_migrate(args: argparse.Namespace) -> int:
    """运行非 Pin-to-Pin 跨平台换主控引脚约束求解与外围阻容重算，输出工程变更单 (ECO)。"""
    try:
        plan = solve_mcu_migration(
            source_eprj3=args.project,
            target_mcu=args.to_mcu,
            target_spec_path=args.target_spec,
            mcu_designator=args.mcu,
        )
    except (Eprj3ParseError, DatasheetExtractError, ValueError) as exc:
        print(f"[ERROR] 主控迁移求解失败: {exc}", file=sys.stderr)
        return 2

    if args.output:
        out_path = Path(args.output).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        if out_path.suffix.lower() == ".json":
            out_path.write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")
        else:
            out_path.write_text(plan.to_markdown(), encoding="utf-8")
        print(f"[OK] 主控迁移 ECO 草案已写入: {out_path}")

    if args.json:
        print(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(plan.to_markdown())

    return 0 if plan.feasible else 1


def cmd_migrate(args: argparse.Namespace) -> int:
    """运行端到端跨平台换主控三端联动流水线 (约束求解 -> ECO -> 固件迁移编译闭环 -> 可选 lceda-pro 复检/BOM)。"""
    try:
        res = run_end_to_end_migration(
            source_eprj3=args.project,
            target_mcu=args.to_mcu,
            output_dir=args.output,
            target_spec_path=args.target_spec,
            apply_to_eda=args.apply,
            headless=(not args.gui),
            mcu_designator=args.mcu,
            compiler_path=args.cc,
        )
    except (Eprj3ParseError, DatasheetExtractError, LcedaCliError, ValueError) as exc:
        print(f"[ERROR] 端到端主控迁移执行失败: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0 if res.plan.feasible and not res.rolled_back else 1

    print(f"=== 端到端跨平台主控迁移闭环: {res.plan.source_mcu} -> {res.plan.target_mcu} ===")
    print(f"[OK] ECO 工程变更单 : {res.eco_markdown_path}")
    print(f"[OK] 求解耗时/直出率: {res.plan.solve_time_ms:.2f}ms | 同侧扇出直出率={res.plan.same_side_fanout_ratio * 100:.1f}%")
    if res.firmware_result:
        print(f"[OK] 迁移后固件目录 : {res.firmware_result.output_dir} ({res.firmware_result.target_platform}, 映射 {res.firmware_result.mapped_io_count} 信号)")
    if res.build_verify:
        bv = res.build_verify
        tag = "[PASS]" if bv.passed else "[FAIL]"
        print(f"{tag} 固件编译闭环验证: mode={bv.verifier_mode}, compiler={bv.compiler_used}, checks={len(bv.contract_checks_passed)}")
        for chk in bv.contract_checks_passed:
            print(f"       ✓ {chk}")
    if res.applied_to_eda:
        print(
            f"[EDA] sch_Drc={res.eda_sch_drc_passed} | pcb_Drc={res.eda_pcb_drc_passed} | "
            f"BOM={res.exported_bom_csv or '(未导出)'}"
        )
    if res.eda_sync_note:
        print(f"[INFO] {res.eda_sync_note}")
    return 0 if res.plan.feasible and not res.rolled_back else 1


def cmd_fix(args: argparse.Namespace) -> int:
    """调用嘉立创 EDA CLI (lceda-pro) 自动修复原理图并执行二次 DRC 复检。"""
    try:
        res = run_auto_fix(
            target_path=args.project,
            apply_changes=args.apply,
            extra_pullups=args.add_pullup,
            headless=(not args.gui),
            mcu_designator=args.mcu,
        )
    except (Eprj3ParseError, LcedaCliError, ValueError) as exc:
        print(f"[ERROR] 修复执行失败: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 1 if res.error_message else 0

    mode_label = "DRY-RUN 预览模式 (加 --apply 真实写入)" if res.dry_run else "LIVE 真实写回模式 (lceda-pro CLI)"
    print(f"工程修复: {res.project_name} | 模式: {mode_label}")
    for idx, act in enumerate(res.planned_actions, 1):
        print(f"  {idx}. [{act['action_type']}] {act.get('description', '')}")
    if not res.dry_run and res.planned_actions:
        if res.error_message:
            print(f"[ROLLBACK] {res.error_message}")
            return 1
        print(f"[OK] 已写回 {len(res.applied_actions)} 项 | 原生原理图 DRC: passed={res.sch_drc_passed}, 违规={res.sch_drc_violation_count}")
    return 0


def cmd_codegen(args: argparse.Namespace) -> int:
    """生成跨平台板级头文件、时钟树与 Bring-up 自检固件，并可选立即触发编译验证。"""
    try:
        res = generate_bringup_firmware(
            target_path=args.project,
            output_dir=args.output,
            target_platform=args.target,
            mcu_designator=args.mcu,
        )
    except Eprj3ParseError as exc:
        print(f"[ERROR] 固件生成失败: {exc}", file=sys.stderr)
        return 2

    print(f"[OK] 目标平台: {res.target_platform} | 主控: {res.mcu_part_name} | 映射信号数: {res.mapped_io_count}")
    for fp in res.generated_files:
        print(f"  -> {fp}")

    if args.verify_compile:
        bv = verify_firmware_build(res.output_dir, compiler_path=args.cc)
        print(f"[{'PASS' if bv.passed else 'FAIL'}] 编译在环校验: mode={bv.verifier_mode}, compiler={bv.compiler_used}")
        return 0 if bv.passed else 1
    return 0


def cmd_build_verify(args: argparse.Namespace) -> int:
    """对已生成/迁移的固件目录执行真实交叉编译或 C99 契约验证闭环。"""
    bv = verify_firmware_build(
        firmware_dir=args.firmware_dir,
        compiler_path=args.cc,
        auto_fix_with_llm=args.auto_fix,
    )
    if args.json:
        print(json.dumps(bv.to_dict(), ensure_ascii=False, indent=2))
    else:
        print(f"[{'PASS' if bv.passed else 'FAIL'}] Compile-in-the-Loop 校验 ({bv.verifier_mode} / {bv.compiler_used})")
        for chk in bv.contract_checks_passed:
            print(f"  ✓ {chk}")
        for err in bv.errors:
            print(f"  ✗ ERROR: {err}")
        for warn in bv.warnings:
            print(f"  ! NOTE: {warn}")
    return 0 if bv.passed else 1


def cmd_diff(args: argparse.Namespace) -> int:
    """对比 v1 与 v2 两版 .eprj3 工程并生成固件引脚变更 Patch。"""
    try:
        res = diff_eprj3_revisions(
            v1_path=args.v1_project,
            v2_path=args.v2_project,
            output_dir=args.output,
            target_platform=args.target,
            mcu_designator=args.mcu,
        )
    except Eprj3ParseError as exc:
        print(f"[ERROR] 改版对比失败: {exc}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0
    print(res.to_markdown())
    for fp in res.written_files:
        print(f"[OK] 已写入产物: {fp}")
    return 0


def cmd_tidy(args: argparse.Namespace) -> int:
    """自动整理原理图过短引脚短线与网络标签/位号重叠，支持事务回滚与 DRC/网表零变更核验。"""
    try:
        res = run_schematic_tidy(
            target_path=args.project,
            apply_changes=args.apply,
            page_name=args.page,
            headless=(not args.gui),
            keep_open=args.keep_open,
            focus_ref=args.focus,
        )
    except (Eprj3ParseError, LcedaCliError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0 if not res.error_message else 1

    mode_str = "真实写回整理 (APPLY)" if not res.dry_run else "安全扫描预览 (DRY-RUN)"
    print(f"PinBridge-Agent 原理图防重叠自动整理 [{mode_str}]")
    print("=" * 60)
    print(f"目标工程      : {res.project_name}")
    print(f"拉长短线数量  : {res.total_stubs_tidied}")
    print(f"重排网络标签  : {res.total_labels_repositioned}")
    print(f"外移元件标注  : {res.total_comp_attrs_adjusted}")
    for p in res.pages:
        print(
            f"  - 页 [{p.page_name}]: 扫描导线 {p.wires_scanned} 条 | "
            f"整理短线 {p.stubs_tidied} | 重排标签 {p.labels_repositioned} (自适应缩放 {p.labels_font_scaled}) | "
            f"外移元件标注 {p.comp_attrs_adjusted}"
        )
    if not res.dry_run:
        print(f"原理图 DRC    : passed={res.sch_drc_passed}, violations={res.sch_drc_violation_count}")
        print(f"网表零变更    : {res.netlist_preserved}")
        if res.backup_dir:
            print(f"事务快照备份  : {res.backup_dir}")
    if res.rolled_back:
        print("[ROLLBACK] 已从事务快照无损回滚工程！")
    if res.error_message:
        print(f"[ERROR] {res.error_message}", file=sys.stderr)
        return 1
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    """严格按 IPC-2221 分级线宽执行 PCB 自动画板框、网络类布线、差分对、铺铜与 DRC 复检。"""
    try:
        res = run_pcb_auto_route(
            target_path=args.project,
            apply_changes=args.apply,
            add_board_outline=(not args.no_outline),
            outline_margin_mm=args.margin_mm,
            add_gnd_pour=(not args.no_pour),
            hybrid_ratio=args.hybrid_ratio,
            headless=(not args.gui),
            keep_open=args.keep_open,
        )
    except (Eprj3ParseError, LcedaCliError) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1

    if args.json:
        print(json.dumps(res.to_dict(), ensure_ascii=False, indent=2))
        return 0 if not res.error_message else 1

    mode_str = "真实写回布线 (APPLY)" if not res.dry_run else "分级线宽规则预览 (DRY-RUN)"
    print(f"PinBridge-Agent PCB 严格分级线宽自动布线 [{mode_str}]")
    print("=" * 68)
    print(f"目标工程 : {res.project_name}")
    print("\n[单端网络类与 IPC-2221 线宽策略 (单位: mil)]")
    for nc in res.net_classes:
        ws = "/".join(f"{w:g}" for w in nc.widths_mil)
        print(
            f"  - {nc.name:<15} | 主干={ws}mil, 颈缩>={nc.neck_mil:g}mil, 间距>={nc.clearance_mil:g}mil "
            f"| {len(nc.nets)}条网: {', '.join(nc.nets[:6])}{'...' if len(nc.nets) > 6 else ''}"
        )
    if res.diff_pairs:
        print("\n[自动识别差分对规则]")
        for dp in res.diff_pairs:
            print(
                f"  - {dp.name:<15} | {dp.p_net}/{dp.n_net} | 线宽={dp.width_mil:g}mil, 线距={dp.gap_mil:g}mil, "
                f"保护带={dp.guard_mil:g}mil ({dp.impedance_note})"
            )

    total_h_nets = len(res.pinbridge_routed_nets) + len(res.eda_auto_routed_nets)
    pb_pct = (len(res.pinbridge_routed_nets) / total_h_nets * 100.0) if total_h_nets > 0 else 0.0
    eda_pct = (len(res.eda_auto_routed_nets) / total_h_nets * 100.0) if total_h_nets > 0 else 0.0
    print(f"\n[混合布线分工 (目标自研占比={res.hybrid_ratio_target*100:.0f}%)]")
    print(
        f"  - PinBridge 自研 A* 内核直布 (锁定铜皮): {len(res.pinbridge_routed_nets)}/{total_h_nets} 条网 ({pb_pct:.1f}%)"
        + (f" [{res.pinbridge_routed_segments}段 / {res.pinbridge_routed_vias}过孔]" if not res.dry_run else "")
    )
    if res.pinbridge_routed_nets:
        print(f"    网络清单: {', '.join(res.pinbridge_routed_nets)}")
    print(f"  - 嘉立创极速内核协同补齐            : {len(res.eda_auto_routed_nets)}/{total_h_nets} 条网 ({eda_pct:.1f}%)")
    if res.eda_auto_routed_nets:
        print(f"    网络清单: {', '.join(res.eda_auto_routed_nets)}")
    if res.pinbridge_fallback_nets:
        print(f"  - 拥挤让渡回退至嘉立创引擎          : {', '.join(res.pinbridge_fallback_nets)}")

    if not res.dry_run:
        print("\n[实机布线与 DRC 核验结果]")
        print(f"  布线状态   : {res.auto_route_status}")
        if res.deoverlapped_components:
            print(f"  DFM 自动防碰撞推离: {', '.join(res.deoverlapped_components)}")
        if res.board_outline_mm:
            print(f"  板框尺寸   : {res.board_outline_mm[0]} mm × {res.board_outline_mm[1]} mm")
        print(f"  走线段/过孔: {res.total_tracks} 段走线 / {res.total_vias} 个过孔 / 覆铜 {res.pours_rebuilt} 处")
        print(f"  剩余未布飞线: {res.remaining_ratlines}")
        print(f"  PCB DRC    : passed={res.pcb_drc_passed}, violations={res.pcb_drc_violation_count}")
        if res.pcb_drc_sample:
            for item in res.pcb_drc_sample[:3]:
                print(f"    DRC 详情: {json.dumps(item, ensure_ascii=False)[:180]}")
        if res.width_audit:
            print("\n[布线后实际线宽回读审计]")
            for wa in res.width_audit:
                tag = "PASS" if wa.compliant else "WARN"
                print(
                    f"  - [{tag}] {wa.net_class:<15} ({wa.segment_count:>3}段) | "
                    f"实测 min={wa.min_width_mil:g} / med={wa.median_width_mil:g} / max={wa.max_width_mil:g} mil "
                    f"(规范主干={wa.expected_trunk_mil:g} / 颈缩>={wa.expected_neck_mil:g} mil)"
                )
        if res.backup_dir:
            print(f"\n事务快照备份: {res.backup_dir}")

    if res.rolled_back:
        print("[ROLLBACK] 已从事务快照无损回滚工程！")
    if res.error_message:
        print(f"[ERROR] {res.error_message}", file=sys.stderr)
        return 1
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pinbridge",
        description="PinBridge-Agent：跨手册硬件审查、主控迁移重构与固件编译闭环系统",
    )
    parser.add_argument("-V", "--version", action="version", version=f"%(prog)s {__version__}")

    subparsers = parser.add_subparsers(dest="command", help="可用子命令")

    doctor_parser = subparsers.add_parser("doctor", help="检查本地 Python、LLM 与嘉立创 lceda-pro 端点环境")
    doctor_parser.set_defaults(func=cmd_doctor)

    parse_parser = subparsers.add_parser("parse", help="解析 .eprj3(.esch2/.epcb2) 提取全板语义拓扑与 PCB 空间方位")
    parse_parser.add_argument("project", help=".eprj3 文件路径或工程根目录路径")
    parse_parser.add_argument("--mcu", help="指定主控 MCU 位号（默认自动识别）")
    parse_parser.add_argument("--netlist", help="可选：指定导出的 .net 网表文件进行引脚级交叉验证")
    parse_parser.add_argument("--json", action="store_true", help="直接向标准输出打印完整 JSON")
    parse_parser.add_argument("--all-components", action="store_true", help="JSON 中包含全部无源/阵列元件明细")
    parse_parser.add_argument("-o", "--output", help="将解析后的语义与空间图谱 JSON 保存到文件")
    parse_parser.set_defaults(func=cmd_parse)

    ds_parser = subparsers.add_parser(
        "extract-ds",
        help="从任意芯片手册 (.pdf/.txt/.md) 或 .eprj3 工程动态抽取 Pinmux 与电气/热极限规格",
    )
    ds_parser.add_argument("source", help="芯片手册文件路径 (.pdf/.txt/.md) 或 .eprj3 工程路径")
    ds_parser.add_argument("--part", help="显式指定芯片型号名称（解析单份手册时可选）")
    ds_parser.add_argument("--use-llm", action="store_true", help="启用大模型对复杂手册/复用功能做结构化增强补全")
    ds_parser.add_argument("--model", help="覆盖 .env 中的 LLM_MODEL")
    ds_parser.add_argument("--json", action="store_true", help="直接向标准输出打印完整 JSON")
    ds_parser.add_argument("-o", "--output", help="将抽取的规格书 JSON 保存到文件")
    ds_parser.set_defaults(func=cmd_extract_ds)

    audit_parser = subparsers.add_parser(
        "audit",
        help="执行跨芯片手册电气/热安全裕量定量审查与多模型联合审计",
    )
    audit_parser.add_argument("project", help=".eprj3 文件路径或工程根目录路径")
    audit_parser.add_argument("--mcu", help="指定主控 MCU 位号（默认自动识别）")
    audit_parser.add_argument("--datasheets", help="可选：外部芯片手册 (.pdf/.md/.txt/.json) 文件或目录路径")
    audit_parser.add_argument("--offline", action="store_true", help="仅运行跨手册确定性定量引擎，不调用大模型")
    audit_parser.add_argument("--model", help="覆盖 .env 中的 LLM_MODEL（支持多模型横向验证）")
    audit_parser.add_argument("--base-url", help="覆盖 .env 中的 LLM_BASE_URL")
    audit_parser.add_argument("--json", action="store_true", help="向标准输出打印结构化 JSON 报告")
    audit_parser.add_argument("--fail-on-error", action="store_true", help="用于 CI：存在 CRITICAL/ERROR 时返回非零退出码")
    audit_parser.add_argument("-o", "--output", help="保存报告路径（.md 输出 Markdown，.json 输出 JSON）")
    audit_parser.set_defaults(func=cmd_audit)

    mig_parser = subparsers.add_parser(
        "solve-migrate",
        help="非 Pin-to-Pin 跨型号/跨架构换主控引脚约束求解与外围阻容重算",
    )
    mig_parser.add_argument("project", help="源 .eprj3 文件路径或工程根目录路径")
    mig_parser.add_argument(
        "--to-mcu",
        required=True,
        help=f"目标新主控型号（内置支持: {', '.join(list_builtin_targets())}，或配合 --target-spec 任意扩展）",
    )
    mig_parser.add_argument("--target-spec", help="可选：由 extract-ds 抽取的目标芯片规格 JSON 或手册文件路径")
    mig_parser.add_argument("--mcu", help="指定源工程主控 MCU 位号（默认自动识别）")
    mig_parser.add_argument("--json", action="store_true", help="输出结构化 JSON 迁移方案")
    mig_parser.add_argument("-o", "--output", help="保存 ECO 变更单路径（.md 或 .json）")
    mig_parser.set_defaults(func=cmd_solve_migrate)

    e2e_parser = subparsers.add_parser(
        "migrate",
        help="端到端跨平台换主控三端联动重构（求解 + ECO + 固件迁移编译 + 可选 lceda-pro 复检/BOM）",
    )
    e2e_parser.add_argument("project", help="源 .eprj3 文件路径或工程根目录路径")
    e2e_parser.add_argument("--to-mcu", required=True, help=f"目标主控型号（内置: {', '.join(list_builtin_targets())}）")
    e2e_parser.add_argument("--target-spec", help="可选：外部抽取的目标芯片规格 JSON/手册")
    e2e_parser.add_argument("--mcu", help="指定源主控位号")
    e2e_parser.add_argument("--apply", action="store_true", help="调用 lceda-pro 执行双端 DRC 复检与立创 BOM 导出")
    e2e_parser.add_argument("--gui", action="store_true", help="可见窗口模式执行 EDA 联动")
    e2e_parser.add_argument("--cc", help="可选：显式指定交叉编译器路径 (arm-none-eabi-gcc / riscv-gcc)")
    e2e_parser.add_argument("--json", action="store_true", help="输出结构化 JSON")
    e2e_parser.add_argument("-o", "--output", default="outputs/migration_eco", help="迁移产物与固件输出目录")
    e2e_parser.set_defaults(func=cmd_migrate)

    fix_parser = subparsers.add_parser("fix", help="通过 lceda-pro 自动写回修复原理图并执行二次 DRC 复检")
    fix_parser.add_argument("project", help=".eprj3 文件路径或工程根目录路径")
    fix_parser.add_argument("--mcu", help="指定主控 MCU 位号")
    fix_parser.add_argument("--add-pullup", action="append", default=[], help="追加上下拉修复指令 <信号>:<电源或GND>[:阻值]")
    fix_parser.add_argument("--apply", action="store_true", help="真实写入工程（默认安全预览模式）")
    fix_parser.add_argument("--gui", action="store_true", help="可见窗口模式执行")
    fix_parser.add_argument("--json", action="store_true", help="输出 JSON")
    fix_parser.set_defaults(func=cmd_fix)

    tidy_parser = subparsers.add_parser(
        "tidy",
        help="原理图防重叠自动整理（拉长短引脚线、重排网络标签与元件标注，并校验 DRC 与网表零变更）",
    )
    tidy_parser.add_argument("project", help=".eprj3 文件路径或工程根目录路径")
    tidy_parser.add_argument("--page", help="仅整理指定原理图页名称（默认整理所有页）")
    tidy_parser.add_argument("--apply", action="store_true", help="真实写回整理（默认安全扫描预览）")
    tidy_parser.add_argument("--gui", action="store_true", help="可见窗口模式执行")
    tidy_parser.add_argument("--keep-open", action="store_true", help="整理完成后保持嘉立创 EDA 窗口打开以便查看")
    tidy_parser.add_argument("--focus", help="整理后自动选中并缩放聚焦指定位号（如 USB1）")
    tidy_parser.add_argument("--json", action="store_true", help="输出 JSON")
    tidy_parser.set_defaults(func=cmd_tidy)

    route_parser = subparsers.add_parser(
        "route",
        help="严格按 IPC-2221 分级线宽执行 PCB 板框、差分对、自动布线、铺铜与 DRC 复检",
    )
    route_parser.add_argument("project", help=".eprj3 文件路径或工程根目录路径")
    route_parser.add_argument("--apply", action="store_true", help="真实写入 PCB 布线与覆铜（默认仅预览线宽策略）")
    route_parser.add_argument("--no-outline", action="store_true", help="跳过自动生成/更新板框")
    route_parser.add_argument("--no-pour", action="store_true", help="跳过自动 GND 覆铜")
    route_parser.add_argument("--margin-mm", type=float, default=8.0, help="自动板框距外围器件边距 (mm，默认 8.0)")
    route_parser.add_argument("--hybrid-ratio", type=float, default=0.5, help="PinBridge 自研 A* 直布关键网络比例 (0.0~0.85，默认 0.5 即 5/5 混合)")
    route_parser.add_argument("--gui", action="store_true", help="可见窗口模式执行")
    route_parser.add_argument("--keep-open", action="store_true", help="布线完成后保持嘉立创 EDA 窗口打开以便查看")
    route_parser.add_argument("--json", action="store_true", help="输出 JSON")
    route_parser.set_defaults(func=cmd_route)

    cg_parser = subparsers.add_parser("codegen", help="一键生成跨平台 board_pins.h、时钟树与 Bring-up 固件")
    cg_parser.add_argument("project", help=".eprj3 文件路径或工程根目录路径")
    cg_parser.add_argument("--target", choices=["auto", "esp-idf", "stm32-hal"], default="auto")
    cg_parser.add_argument("--mcu", help="指定主控位号")
    cg_parser.add_argument("--verify-compile", action="store_true", help="生成后立即运行编译在环验证")
    cg_parser.add_argument("--cc", help="可选：交叉编译器路径")
    cg_parser.add_argument("-o", "--output", default="outputs/generated_fw", help="固件输出目录")
    cg_parser.set_defaults(func=cmd_codegen)

    bv_parser = subparsers.add_parser("build-verify", help="对固件目录执行真实 GCC 编译在环或 C99 契约验证")
    bv_parser.add_argument("firmware_dir", help="包含 board_pins.h 与 board_bringup.c 的目录")
    bv_parser.add_argument("--cc", help="可选：交叉编译器路径")
    bv_parser.add_argument("--auto-fix", action="store_true", help="编译报错时启用 LLM 自动修复闭环")
    bv_parser.add_argument("--json", action="store_true", help="输出 JSON")
    bv_parser.set_defaults(func=cmd_build_verify)

    diff_parser = subparsers.add_parser("diff", help="对比 v1 与 v2 两版 .eprj3 工程并生成固件变更 Patch")
    diff_parser.add_argument("v1_project", help="旧版 (v1) .eprj3 路径")
    diff_parser.add_argument("v2_project", help="新版 (v2) .eprj3 路径")
    diff_parser.add_argument("--target", choices=["auto", "esp-idf", "stm32-hal"], default="auto")
    diff_parser.add_argument("--mcu", help="指定主控位号")
    diff_parser.add_argument("--json", action="store_true", help="输出 JSON")
    diff_parser.add_argument("-o", "--output", help="输出改版报告与 board_pins.patch 的目录")
    diff_parser.set_defaults(func=cmd_diff)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "func"):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
