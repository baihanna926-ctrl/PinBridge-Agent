# Case 2：多电源域物联网终端板跨手册安全审查与自动修复 (`02_multirail_iot_audit`)

## 1. 工程简介与刻意埋设的真实工程隐患
本案例是一个真实的 18 器件多电源域无线物联网终端板 `.eprj3` 工程（[multirail_iot_audit.eprj3](project/multirail_iot_audit.eprj3)），以 **`ESP32-S3-WROOM-1-N16R8` (`C2913202`) + `ME6211C33M5G-N` (`C82942`) + `5V` `AT24C02` + `3.3V` `LSM6DS3TR-C` + Type-C** 构成，内部刻意埋设了 5 类常见却极易遗漏的跨芯片手册硬件隐患：

1. **`CRITICAL` 5V 灌入非容忍 IO（`R005`）**：`AT24C02` 供电 `5V` 且 `I2C1_SCL/SDA` 经 `4.7kΩ` 上拉至 `5V`，直连全脚严禁 5V 输入的 `ESP32-S3` `IO4/IO5`（超绝对耐压 `3.6V`）。
2. **`ERROR` Octal PSRAM 保留引脚冲突（`R003`）**：将 `SPI1_CS` 误连至 `ESP32-S3-N16R8` 内部 8MB Octal PSRAM 独占脚 `IO35 (Pin28)`。
3. **`WARNING` LDO 满载热降额超温（`R009`）**：`ME6211C33M5G-N` (SOT-23-5, $\theta_{JA}=220^\circ\text{C/W}$) 由 `5V -> 3.3V` 为 Wi-Fi 模组供电，满载 500mA 结温达 **`212.0°C > 150°C`**（`25°C` 安全持续上限仅 `267.4mA`，`55°C` 仅 `187.2mA`）。
4. **`WARNING` 悬空未标 NC 引脚（`R001`）**：刻意保留 `U1 Pin12 (IO8)` 未打 No-Connect 标记，导致原理图 DRC 报出 1 处 `CHECKFLOATPIN` 违规。
5. **`SPI1_CS` 缺少 10kΩ 上拉电阻**：用于配合 `pinbridge fix --apply` 现场演示从立创库检索 `0402WGF1002TCE` 自动放电阻、自动连线、自动标 NC 并使原理图 DRC 从 `1` 违规清零为 `0`。

> 关键器件参数对照：[datasheets/key_limits_reference.md](datasheets/key_limits_reference.md)

---

## 2. 一键复现命令

```powershell
# 1) 全板拓扑与 100% 焊盘/网表交叉核验
pinbridge parse examples/02_multirail_iot_audit/project/multirail_iot_audit.eprj3

# 2) 跨手册定量电气/热安全裕度审查（离线零误报；去掉 --offline 可叠加多厂商大模型深度审查）
pinbridge audit examples/02_multirail_iot_audit/project/multirail_iot_audit.eprj3 --offline

# 3) 安全预览自动修复计划（Dry-Run 默认不改文件）
pinbridge fix examples/02_multirail_iot_audit/project/multirail_iot_audit.eprj3 `
  --add-pullup SPI1_CS:3V3:10kΩ

# 4) 在副本上真实写回修复（自动事务快照 + 放 10kΩ 上拉 + 自动标 NC + 二次 DRC 清零）
Copy-Item -Recurse examples/02_multirail_iot_audit/project outputs/case2_sandbox
pinbridge fix outputs/case2_sandbox/multirail_iot_audit.eprj3 `
  --add-pullup SPI1_CS:3V3:10kΩ --apply --gui
```

---

## 3. 实测预期结果对照

| 验证项 | 实测结果 |
| :--- | :--- |
| `parse` 原理图 ↔ `.net` ↔ `.epcb2` | 18 器件、18 网络，**`.epcb2` 124/124 (100.00%)**、**`.net` 116/116 (100.00%)** |
| `audit --offline` 检出结果 | 精准命中 **5/5** 项硬伤：`R005` (IO4/IO5 5V 过压)、`R003` (IO35 PSRAM 冲突)、`R009` (ME6211 结温 `212.0°C`)、`R001` (Pin12 悬空)，**0 误报** |
| `fix --apply` 写回与 DRC 复检 | 自动放置 `R6 (0402WGF1002TCE, 10kΩ)` 连接 `SPI1_CS <-> 3V3`，自动标 `1` 处 `No-Connect`，**`sch_Drc` 从 1 违规清零为 `0` (`passed = True`)** |
