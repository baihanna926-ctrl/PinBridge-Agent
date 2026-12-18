# Case 3：电机驱动采集板锁定约束增量升级 (`03_motor_ctrl_upgrade`)

## 1. 工程简介与前后版本对照
本案例包含同一块电机驱动采集板的 **两版真实 `.eprj3` 工程**（[v1/motor_ctrl_v1.eprj3](v1/motor_ctrl_v1.eprj3) 与 [v2/motor_ctrl_v2.eprj3](v2/motor_ctrl_v2.eprj3)），模拟真实工程中「锁定功率级与外部接插件 PCB 位置不变，仅将主控跨封装升级并扩通道」的增量改版场景：

- **锁定区域（`v1` 与 `v2` PCB 物理坐标 100% 不变）**：
  - **东侧 (`56mm, 26mm`)**：`U2` `TB6612FNG` 双路 H 桥电机驱动（`24V` 电机电源）+ `J1` 电机输出端子
  - **北侧 (`36mm, 44mm`)**：`J2` 编码器接口（`ENC_A / ENC_B`）
  - **南侧 (`36mm, 10mm`)**：`U3` `SN65HVD230DR` 3.3V CAN 收发器 + `J3` 24V/CAN 总线端子
  - **西南侧 (`20mm, 14mm`)**：`24V` 母线电压采样分压（`68kΩ + 10kΩ -> 3.08V`）与 `10kHz` ADC 抗混叠 RC 滤波（`1.6kΩ + 10nF`, $f_c = 9.95\text{kHz}$）
  - **西侧 (`14mm, 28mm`)**：`U4` `AMS1117-3.3` + `J4` 5V/SWD 接口 + `Y1` 8MHz 晶振
- **增量升级差异（`v1 -> v2`）**：
  - 中心主控 `U1` 由 **`STM32F103C8T6` (LQFP-48, `C8734`)** 跨封装升级为 **`STM32F407VET6` (LQFP-100, `C28730`)**；
  - 新增 STM32F407 必配 **`C6/C7` (`2.2uF` `VCAP1/VCAP2` 核电源电容)** 与扩展故障检测通道 **`R6` (`10kΩ` `MOT_FAULT` 上拉至 `3V3`)**。

---

## 2. 一键复现命令

```powershell
# 1) 分别解析 v1 与 v2 两版工程，校验 100% 原理图/PCB/网表一致性
pinbridge parse examples/03_motor_ctrl_upgrade/v1/motor_ctrl_v1.eprj3
pinbridge parse examples/03_motor_ctrl_upgrade/v2/motor_ctrl_v2.eprj3

# 2) 从 v1 端到端求解迁移至 STM32F407VET6（自动保持扇出方位、重算阻容、生成 F4 固件并编译校验）
pinbridge migrate examples/03_motor_ctrl_upgrade/v1/motor_ctrl_v1.eprj3 `
  --to-mcu STM32F407VET6 -o outputs/case3_migrate_f407

# 3) 真实对比 v1 与 v2 两版 .eprj3，自动生成硬件改版报告与 board_pins.patch 固件补丁
pinbridge diff `
  examples/03_motor_ctrl_upgrade/v1/motor_ctrl_v1.eprj3 `
  examples/03_motor_ctrl_upgrade/v2/motor_ctrl_v2.eprj3 `
  -o outputs/case3_rev_diff
```

---

## 3. 实测预期结果对照

| 验证项 | 实测结果 |
| :--- | :--- |
| `v1` 工程解析与 DRC | 19 器件、29 网络，**`sch_Drc = 0 违规`**，`.epcb2` **124/124 (100.00%)**、`.net` **124/124 (100.00%)** |
| `v2` 工程解析与 DRC | 22 器件、32 网络，**`sch_Drc = 0 违规`**，`.epcb2` **182/182 (100.00%)**、`.net` **168/168 (100.00%)** |
| `migrate v1 -> STM32F407VET6` | `feasible = True`，18 路信号零冲突重映射，自动输出 `VCAP1/2` 与外围阻容 ECO，迁移固件 `build-verify` 通过 |
| `diff v1 v2` 增量改版对比 | 精准识别主控跨封装切换（`STM32F103C8T6 -> STM32F407VET6`）、新增 `C6/C7/R6` 与全部重映射引脚，自动产出 `rev_diff_report.md` 与 `board_pins.patch` |
