"""芯片手册 (Datasheet PDF / 文本) 与 .eprj3 工程立创元数据动态规格抽取器。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pinbridge.datasheet.models import (
    DeviceDatasheetSpec,
    PinCapability,
    ThermalElectricalSpec,
    infer_package_theta_ja,
    infer_quad_package_side,
)
from pinbridge.datasheet.pdf_reader import PdfReadError, read_datasheet_document
from pinbridge.eda.eprj3_parser import _resolve_eprj3_paths, parse_eprj3_project
from pinbridge.llm import LlmClient, LlmClientError, LlmConfig


class DatasheetExtractError(RuntimeError):
    """芯片手册读取或规格抽取失败时抛出。"""


PORT_RE = re.compile(r"\b(P[A-I]\d{1,2}|GPIO\d{1,2}|IO\d{1,2})\b", re.IGNORECASE)
FUNC_TOKEN_RE = re.compile(
    r"\b((?:I2C|IIC|SPI|QSPI|U?S?ART|CAN|FDCAN|USB\d?|OTG|TIM|ADC|DAC|PWM|SDIO|I2S|SWDIO|SWCLK|JTAG|BOOT\d?|NRST|OSC\d?_?(?:IN|OUT)|EN|CHIP_PU)[A-Z0-9_]*)\b",
    re.IGNORECASE,
)
VDD_RANGE_RE = re.compile(
    r"(?:VDD|VCC|supply(?:\s+voltage)?|operating\s+voltage|工作电压|供电电压)[^\n]{0,40}?(\d+(?:\.\d+)?)\s*V?\s*(?:to|~|-|–|至)\s*(\d+(?:\.\d+)?)\s*V",
    re.IGNORECASE,
)
THETA_JA_RE = re.compile(
    r"(?:θJA|theta[_\s-]?ja|RthJA|RθJA|热阻[^\n]{0,20})[^\n]{0,30}?(\d+(?:\.\d+)?)\s*(?:°C/W|℃/W|K/W)",
    re.IGNORECASE,
)
TJ_MAX_RE = re.compile(
    r"(?:TJ(?:max)?|junction\s+temperature|最大结温)[^\n]{0,30}?(?:up\s+to\s+|max\.?\s*)?(\d{2,3}(?:\.\d+)?)\s*(?:°C|℃)",
    re.IGNORECASE,
)
VIH_RATIO_RE = re.compile(
    r"(?:V_?IH|input\s+high\s+voltage)[^\n]{0,30}?(0\.\d+)\s*[*×x]?\s*V(?:DD|CC)",
    re.IGNORECASE,
)
DROPOUT_RE = re.compile(r"(?:dropout|压差)[^\n]{0,30}?(\d+(?:\.\d+)?)\s*(mV|V)", re.IGNORECASE)
CURRENT_MA_RE = re.compile(
    r"(?:output\s+current|输出电流|hold\s+current|保持电流)[^\n]{0,25}?(\d+(?:\.\d+)?)\s*(mA|A)\b",
    re.IGNORECASE,
)
PACKAGE_RE = re.compile(
    r"\b((?:LQFP|QFN|TQFP|TSSOP|SSOP|SOIC|SOP|ESOP|LGA|BGA|SOT-23|SOT-89|SOT-223|TO-252|DPAK)[-\s]?\d*(?:-\d+)?)\b",
    re.IGNORECASE,
)

DS_LLM_SYSTEM_PROMPT = """你是一名资深半导体应用工程师（FAE）。请根据提供的芯片手册关键节选文本（以及已初步抽取的字段），严格输出该芯片的结构化电气、热学与引脚复用规格 JSON。

【规则】
1. 仅输出芯片手册文本或标准官方规格中明确存在的参数，不确定时填 null，严禁编造虚假引脚号。
2. `role` 必须为以下之一: "mcu", "power_regulator", "sensor", "driver", "protection", "connector", "crystal", "other"。
3. 必须严格输出合法 JSON 对象，结构如下：
{
  "part_name": "芯片完整型号",
  "role": "mcu",
  "architecture": "ARM-Cortex-M / RISC-V / Xtensa-ESP32 / Analog/Power / Peripheral",
  "package": "如 LQFP-48 / QFN-56 / SOT-23-5",
  "electrical": {
    "vdd_min_v": 2.0,
    "vdd_max_v": 3.6,
    "vdd_nominal_v": 3.3,
    "vout_v": null,
    "max_output_current_ma": null,
    "dropout_mv": null,
    "abs_max_io_v": 4.0,
    "vih_min_v": null,
    "vih_vdd_ratio": 0.7,
    "vil_max_v": null,
    "theta_ja_c_per_w": 55.0,
    "tj_max_c": 125.0
  },
  "pins": [
    {
      "pin_number": "42",
      "pin_name": "PB6",
      "port": "PB6",
      "is_power_or_gnd": false,
      "five_volt_tolerant": true,
      "is_strapping": false,
      "strapping_note": "",
      "is_reserved_flash_psram": false,
      "functions": ["I2C1_SCL", "TIM4_CH1", "USART1_TX"]
    }
  ],
  "notes": ["关键硬件设计约束1", "关键热/电平注意事项2"]
}
"""


def _infer_role_and_arch(part_name: str, tags: list[str], text_hint: str = "") -> tuple[str, str]:
    up = (part_name + " " + " ".join(tags) + " " + text_hint[:500]).upper()
    if any(k in up for k in ("STM32", "GD32", "AT32", "APM32", "MSPM0", "R7FA", "CORTEX-M")):
        return "mcu", "ARM-Cortex-M"
    if any(k in up for k in ("CH32V", "GD32V", "RISC-V")):
        return "mcu", "RISC-V"
    if "ESP32" in up:
        arch = "RISC-V" if ("ESP32-C" in up or "ESP32-H" in up) else "Xtensa-ESP32"
        return "mcu", arch
    if any(k in up for k in ("单片机", "微控制器", "MCU", "MICROCONTROLLER")):
        return "mcu", "Generic-MCU"
    if any(k in up for k in ("LDO", "稳压", "BUCK", "BOOST", "REGULATOR", "DC-DC", "ME6211", "AMS1117", "MP1584")):
        return "power_regulator", "Analog/Power"
    if any(k in up for k in ("保险丝", "FUSE", "TVS", "ESD", "PTC")):
        return "protection", "Protection"
    if any(k in up for k in ("IMU", "传感器", "SENSOR", "陀螺仪", "LSM6", "MPU6050", "BME280", "INA226")):
        return "sensor", "Peripheral"
    if any(k in up for k in ("驱动", "DRIVER", "HT16K33", "DRV8", "TB6612", "L298")):
        return "driver", "Peripheral"
    if any(k in up for k in ("晶振", "CRYSTAL", "OSCILLATOR", "谐振器")):
        return "crystal", "Passive/Clock"
    if any(k in up for k in ("TYPE-C", "USB", "排针", "连接器", "CONNECTOR")):
        return "connector", "Interconnect"
    return "other", "Other"


def _parse_float_with_unit(val_str: str, unit_hint: str = "") -> float | None:
    if not val_str:
        return None
    m = re.search(r"(-?\d+(?:\.\d+)?)\s*([a-zA-ZΩμu℃°%]*)", val_str)
    if not m:
        return None
    num = float(m.group(1))
    unit = (m.group(2) or unit_hint).lower()
    if unit_hint == "mA" and unit == "a":
        return num * 1000.0
    if unit_hint == "mV" and unit == "v":
        return num * 1000.0
    return num


def _parse_deterministic_electrical(text: str, package_name: str) -> ThermalElectricalSpec:
    spec = ThermalElectricalSpec()

    m_vdd = VDD_RANGE_RE.search(text)
    if m_vdd:
        v1, v2 = float(m_vdd.group(1)), float(m_vdd.group(2))
        if 0.8 <= v1 <= v2 <= 60.0:
            spec.vdd_min_v = v1
            spec.vdd_max_v = v2
            spec.vdd_nominal_v = 3.3 if (v1 <= 3.3 <= v2) else (5.0 if (v1 <= 5.0 <= v2) else round((v1 + v2) / 2, 2))

    m_th = THETA_JA_RE.search(text)
    if m_th:
        spec.theta_ja_c_per_w = float(m_th.group(1))
    else:
        spec.theta_ja_c_per_w = infer_package_theta_ja(package_name)

    m_tj = TJ_MAX_RE.search(text)
    if m_tj:
        spec.tj_max_c = float(m_tj.group(1))

    m_vih = VIH_RATIO_RE.search(text)
    if m_vih:
        spec.vih_vdd_ratio = float(m_vih.group(1))

    m_drop = DROPOUT_RE.search(text)
    if m_drop:
        val = float(m_drop.group(1))
        spec.dropout_mv = val * 1000.0 if m_drop.group(2).lower() == "v" else val

    m_cur = CURRENT_MA_RE.search(text)
    if m_cur:
        val = float(m_cur.group(1))
        spec.max_output_current_ma = val * 1000.0 if m_cur.group(2).lower() == "a" else val

    return spec


def _parse_deterministic_pin_rows(text: str, package_name: str) -> list[PinCapability]:
    """从芯片手册纯文本/Markdown 引脚表中确定性抽取引脚号、端口名、5V 容忍 (FT) 与复用功能。"""
    pins_by_num: dict[str, PinCapability] = {}
    # 兼容 Markdown 表格 `| 42 | PB6 | I/O | FT | I2C1_SCL, TIM4_CH1 |` 及空格分隔手册行 `42  PB6  I/O  FT  I2C1_SCL / TIM4_CH1`
    row_re = re.compile(
        r"^\s*\|?\s*(\d{1,3})\s*(?:\||\s{2,}|\t)\s*([A-Za-z0-9_/\-+]+)\s*(?:\||\s+)(.*)$"
    )

    for raw_line in text.splitlines():
        m = row_re.match(raw_line)
        if not m:
            continue
        pnum, pname_raw, rest = m.group(1).strip(), m.group(2).strip(), m.group(3).strip()
        if int(pnum) < 1 or int(pnum) > 256:
            continue
        # 过滤章节编号或非引脚行（引脚名通常以字母开头且不含中文句子）
        if not re.match(r"^[A-Za-z][A-Za-z0-9_/\-+]{0,24}$", pname_raw):
            continue

        combined = f"{pname_raw} {rest}"
        up_comb = combined.upper()
        is_pwr = any(
            pname_raw.upper().startswith(k) for k in ("VDD", "VSS", "VCC", "GND", "VBAT", "VREF", "VDDA", "VSSA", "AGND")
        )
        m_port = PORT_RE.search(pname_raw)
        port = m_port.group(1).upper() if m_port else ""

        ft_flag: bool | None = None
        if re.search(r"(?:\bFT[a-z_]*\b|5V[\s-]*TOLERANT)", combined, re.IGNORECASE):
            ft_flag = True
        elif re.search(r"(?:\bTT[a-z_]*\b|\bTC\b|3\.3V\s*ONLY|NOT\s+5V\s+TOLERANT)", combined, re.IGNORECASE):
            ft_flag = False

        is_strap = "STRAPPING" in up_comb or pname_raw.upper().startswith("BOOT")
        is_res_flash = bool(re.search(r"(?:SPI\s*FLASH|OCTAL\s*PSRAM|INTERNAL\s*FLASH)", up_comb))

        funcs: list[str] = []
        for fm in FUNC_TOKEN_RE.finditer(combined):
            tok = fm.group(1).upper()
            if tok != port and tok not in funcs:
                funcs.append(tok)

        pins_by_num[pnum] = PinCapability(
            pin_number=pnum,
            pin_name=pname_raw,
            port=port,
            is_power_or_gnd=is_pwr,
            five_volt_tolerant=ft_flag,
            is_strapping=is_strap,
            strapping_note="Strapping/Boot pin detected in datasheet" if is_strap else "",
            is_reserved_flash_psram=is_res_flash,
            functions=funcs,
        )

    total = max((int(k) for k in pins_by_num), default=0)
    ordered = [pins_by_num[k] for k in sorted(pins_by_num, key=lambda x: int(x))]
    for p in ordered:
        p.package_side = infer_quad_package_side(p.pin_number, total, package_name)
    return ordered


def _merge_llm_spec(base: DeviceDatasheetSpec, llm_data: dict[str, Any]) -> DeviceDatasheetSpec:
    """将大模型结构化补全结果合并到确定性规格书（保留精确封装方位推导）。"""
    if llm_data.get("part_name"):
        base.part_name = str(llm_data["part_name"])
    if llm_data.get("role"):
        base.role = str(llm_data["role"])
    if llm_data.get("architecture"):
        base.architecture = str(llm_data["architecture"])
    if llm_data.get("package") and not base.package:
        base.package = str(llm_data["package"])

    elec_in = llm_data.get("electrical") or {}
    if isinstance(elec_in, dict):
        for field_name in (
            "vdd_min_v",
            "vdd_max_v",
            "vdd_nominal_v",
            "vout_v",
            "max_output_current_ma",
            "dropout_mv",
            "abs_max_io_v",
            "vih_min_v",
            "vih_vdd_ratio",
            "vil_max_v",
            "theta_ja_c_per_w",
            "tj_max_c",
        ):
            val = elec_in.get(field_name)
            if isinstance(val, (int, float)) and getattr(base.electrical, field_name) is None:
                setattr(base.electrical, field_name, float(val))

    if base.electrical.theta_ja_c_per_w is None:
        base.electrical.theta_ja_c_per_w = infer_package_theta_ja(base.package)

    llm_pins = llm_data.get("pins") or []
    if isinstance(llm_pins, list) and llm_pins:
        existing_map = {p.pin_number: p for p in base.pins}
        for rp in llm_pins:
            if not isinstance(rp, dict) or not rp.get("pin_number"):
                continue
            pnum = str(rp["pin_number"]).strip()
            if pnum in existing_map:
                ep = existing_map[pnum]
                if ep.five_volt_tolerant is None and rp.get("five_volt_tolerant") is not None:
                    ep.five_volt_tolerant = bool(rp["five_volt_tolerant"])
                if not ep.port and rp.get("port"):
                    ep.port = str(rp["port"]).upper()
                if rp.get("is_strapping"):
                    ep.is_strapping = True
                    ep.strapping_note = str(rp.get("strapping_note") or ep.strapping_note)
                if rp.get("is_reserved_flash_psram"):
                    ep.is_reserved_flash_psram = True
                for fn in rp.get("functions") or []:
                    fn_up = str(fn).upper()
                    if fn_up and fn_up not in ep.functions:
                        ep.functions.append(fn_up)
            else:
                existing_map[pnum] = PinCapability(
                    pin_number=pnum,
                    pin_name=str(rp.get("pin_name") or ""),
                    port=str(rp.get("port") or "").upper(),
                    is_power_or_gnd=bool(rp.get("is_power_or_gnd", False)),
                    five_volt_tolerant=(
                        bool(rp["five_volt_tolerant"]) if rp.get("five_volt_tolerant") is not None else None
                    ),
                    is_strapping=bool(rp.get("is_strapping", False)),
                    strapping_note=str(rp.get("strapping_note") or ""),
                    is_reserved_flash_psram=bool(rp.get("is_reserved_flash_psram", False)),
                    functions=[str(x).upper() for x in (rp.get("functions") or []) if x],
                )
        total = max((int(k) for k in existing_map if k.isdigit()), default=len(existing_map))
        base.pins = sorted(
            existing_map.values(),
            key=lambda p: (0, int(p.pin_number)) if p.pin_number.isdigit() else (1, p.pin_number),
        )
        base.pin_count = len(base.pins)
        for p in base.pins:
            if not p.package_side:
                p.package_side = infer_quad_package_side(p.pin_number, total, base.package)

    for note in llm_data.get("notes") or []:
        s_note = str(note).strip()
        if s_note and s_note not in base.notes:
            base.notes.append(s_note)
    return base


def extract_from_datasheet_file(
    file_path: str | Path,
    part_name: str | None = None,
    use_llm: bool = False,
    model_override: str | None = None,
    base_url_override: str | None = None,
) -> DeviceDatasheetSpec:
    """从单个芯片手册 (.pdf / .txt / .md) 动态抽取结构化电气、热阻与 Pinmux 规格书。"""
    try:
        doc = read_datasheet_document(file_path)
    except PdfReadError as exc:
        raise DatasheetExtractError(str(exc)) from exc

    full_text = doc.full_text()
    inferred_part = part_name or Path(file_path).stem
    m_pkg = PACKAGE_RE.search(full_text[:6000])
    pkg_name = m_pkg.group(1).upper() if m_pkg else ""

    role, arch = _infer_role_and_arch(inferred_part, [], full_text[:1500])
    electrical = _parse_deterministic_electrical(full_text, pkg_name)
    pins = _parse_deterministic_pin_rows(full_text, pkg_name)

    spec = DeviceDatasheetSpec(
        part_name=inferred_part,
        role=role,
        architecture=arch,
        package=pkg_name,
        pin_count=len(pins),
        source="pdf_deterministic",
        electrical=electrical,
        pins=pins,
        extraction_metrics={
            "reader_backend": doc.backend,
            "total_pages": doc.total_pages,
            "deterministic_pins_found": len(pins),
        },
    )

    if use_llm:
        excerpt, selected_pages = doc.select_key_excerpts(max_chars=16000)
        spec.extraction_metrics["llm_selected_pages"] = selected_pages
        try:
            cfg = LlmConfig.from_env(model_override=model_override, base_url_override=base_url_override)
            client = LlmClient(cfg)
            user_prompt = (
                f"目标芯片型号提示: {inferred_part}\n"
                f"已确定性初筛字段: {json.dumps(spec.to_dict(), ensure_ascii=False)[:4000]}\n\n"
                f"以下是筛选出的手册高价值章节节选:\n{excerpt}"
            )
            llm_json, meta = client.chat_json(DS_LLM_SYSTEM_PROMPT, user_prompt)
            spec = _merge_llm_spec(spec, llm_json)
            spec.source = "pdf_llm_hybrid"
            spec.extraction_metrics.update(
                {
                    "llm_model": meta.model,
                    "llm_latency_ms": meta.latency_ms,
                    "llm_total_tokens": meta.total_tokens,
                }
            )
        except LlmClientError as exc:
            spec.notes.append(f"LLM 增强抽取未启用/已自动降级至确定性抽取: {exc}")

    return spec


def _extract_raw_device_attributes_from_esch2(proj_dir: Path) -> dict[str, dict[str, Any]]:
    """直接扫描 .esch2 内嵌 DEVICE 文档，获取立创商城精细参数（压差、输出电流、工作电压、保持电流等）。"""
    by_part: dict[str, dict[str, Any]] = {}
    sch_root = proj_dir / "sch"
    if not sch_root.is_dir():
        return by_part

    for esch2 in sorted(sch_root.rglob("*.esch2")):
        cur_doc = None
        for raw_line in esch2.read_text(encoding="utf-8", errors="replace").splitlines():
            if "||" not in raw_line:
                continue
            hs, bs = raw_line.split("||", 1)
            bs = bs.rstrip("|").strip()
            if not bs:
                continue
            try:
                head = json.loads(hs)
                body = json.loads(bs)
            except json.JSONDecodeError:
                continue
            t = head.get("type")
            if t == "DOCHEAD":
                cur_doc = body.get("docType")
            elif cur_doc == "DEVICE" and t == "META":
                title = str(body.get("title") or "").strip()
                attrs = dict(body.get("attributes") or {})
                mpn = str(attrs.get("Manufacturer Part") or title).strip()
                if mpn:
                    by_part[mpn] = {
                        "tags": list(body.get("tags") or []),
                        "attributes": attrs,
                    }
    return by_part


def extract_board_specs_from_eprj3(
    eprj3_path: str | Path,
    use_llm: bool = False,
    model_override: str | None = None,
    base_url_override: str | None = None,
) -> dict[str, DeviceDatasheetSpec]:
    """从真实 .eprj3 工程批量抽取全板所有关键芯片/电源/保护器件的结构化规格书字典 (key=part_name)。"""
    proj_dir, eprj3_file = _resolve_eprj3_paths(eprj3_path)
    sem = parse_eprj3_project(eprj3_file)
    raw_dev_meta = _extract_raw_device_attributes_from_esch2(proj_dir)

    specs: dict[str, DeviceDatasheetSpec] = {}
    for ref, comp in sorted(sem.components.items()):
        # 跳过纯阻容阵列与 LED 点阵，聚焦主动 IC / 电源 / 保护 / 连接器 / 晶振
        if not ref.startswith(("U", "IC", "F", "USB", "Y", "X", "Q")):
            continue
        part = comp.part_name or ref
        if part in specs:
            continue

        dev_info = raw_dev_meta.get(part, {})
        attrs: dict[str, Any] = dev_info.get("attributes", {})
        tags: list[str] = dev_info.get("tags", comp.category_tags)

        role, arch = _infer_role_and_arch(part, tags, str(attrs.get("Description") or ""))
        elec = ThermalElectricalSpec(theta_ja_c_per_w=infer_package_theta_ja(comp.package))

        # 解析立创商城标准属性中的电压、输出电流、压差、工作温度
        v_sup = str(attrs.get("Voltage - Supply") or comp.supply_voltage or "")
        m_rng = re.search(r"(\d+(?:\.\d+)?)\s*V?\s*(?:~|-|to)\s*(\d+(?:\.\d+)?)\s*V", v_sup, re.IGNORECASE)
        if m_rng:
            elec.vdd_min_v, elec.vdd_max_v = float(m_rng.group(1)), float(m_rng.group(2))
            elec.vdd_nominal_v = 3.3 if (elec.vdd_min_v <= 3.3 <= elec.vdd_max_v) else elec.vdd_max_v
        else:
            v_single = _parse_float_with_unit(v_sup, "V")
            if v_single is not None:
                elec.vdd_max_v = v_single
                elec.vdd_nominal_v = v_single

        if attrs.get("Output Voltage"):
            elec.vout_v = _parse_float_with_unit(str(attrs["Output Voltage"]), "V")
        if attrs.get("Output Current"):
            elec.max_output_current_ma = _parse_float_with_unit(str(attrs["Output Current"]), "mA")
        elif attrs.get("Hold Current"):
            elec.max_output_current_ma = _parse_float_with_unit(str(attrs["Hold Current"]), "mA")
        if attrs.get("Voltage Dropout"):
            elec.dropout_mv = _parse_float_with_unit(str(attrs["Voltage Dropout"]), "mV")

        temp_str = str(attrs.get("Operating Temperature") or "")
        m_temp = re.search(r"(-?\d+)\s*[℃°C]*\s*(?:~|-|to)\s*\+?(\d+)", temp_str)
        if m_temp:
            elec.operating_temp_min_c = float(m_temp.group(1))
            elec.operating_temp_max_c = float(m_temp.group(2))
            if role == "power_regulator" and elec.operating_temp_max_c >= 125:
                elec.tj_max_c = elec.operating_temp_max_c

        total_pins = len(comp.pins)
        pins: list[PinCapability] = []
        for pnum, pinst in sorted(
            comp.pins.items(),
            key=lambda kv: (0, int(kv[0])) if kv[0].isdigit() else (1, kv[0]),
        ):
            m_port = PORT_RE.search(pinst.name)
            port = m_port.group(1).upper() if m_port else ""
            funcs = []
            for fm in FUNC_TOKEN_RE.finditer(pinst.name):
                tok = fm.group(1).upper()
                if tok != port and tok not in funcs:
                    funcs.append(tok)
            is_pwr = any(
                pinst.name.upper().startswith(k) for k in ("VDD", "VSS", "VCC", "GND", "VBAT", "VDDA", "VSSA", "VBUS")
            )
            pins.append(
                PinCapability(
                    pin_number=pnum,
                    pin_name=pinst.name,
                    port=port,
                    package_side=infer_quad_package_side(pnum, total_pins, comp.package),
                    is_power_or_gnd=is_pwr,
                    is_strapping=("BOOT" in pinst.name.upper() or port in ("GPIO0", "GPIO3", "GPIO45", "GPIO46")),
                    functions=funcs,
                )
            )

        spec = DeviceDatasheetSpec(
            part_name=part,
            role=role,
            architecture=arch,
            package=comp.package,
            pin_count=total_pins,
            lcsc_part=comp.lcsc_part,
            manufacturer=comp.manufacturer,
            datasheet_url=comp.datasheet,
            source="eprj3_metadata",
            electrical=elec,
            pins=pins,
        )

        # 若启用 --use-llm，则针对主控 MCU 与电源芯片补全标准复用功能、5V 容忍 (FT) 及 VIH 门限
        if use_llm and role in ("mcu", "power_regulator", "driver"):
            try:
                cfg = LlmConfig.from_env(model_override=model_override, base_url_override=base_url_override)
                client = LlmClient(cfg)
                prompt = (
                    f"请基于你的官方芯片手册知识与下方从嘉立创 .eprj3 工程提取的真实器件元数据，"
                    f"补全该器件的电气耐压/热阻/VIH 门限及引脚复用与 5V 容忍(FT)属性:\n"
                    f"器件名称: {part}, 封装: {comp.package}, 立创描述: {attrs.get('Description', '')}\n"
                    f"当前初提取数据: {json.dumps(spec.to_dict(), ensure_ascii=False)[:8000]}"
                )
                llm_json, meta = client.chat_json(DS_LLM_SYSTEM_PROMPT, prompt)
                spec = _merge_llm_spec(spec, llm_json)
                spec.source = "eprj3_llm_hybrid"
                spec.extraction_metrics = {
                    "llm_model": meta.model,
                    "llm_latency_ms": meta.latency_ms,
                    "llm_total_tokens": meta.total_tokens,
                }
            except LlmClientError as exc:
                spec.notes.append(f"LLM 规格补全已平滑降级: {exc}")

        specs[part] = spec

    return specs
