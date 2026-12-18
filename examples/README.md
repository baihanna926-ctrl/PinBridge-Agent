# 测试案例说明 (Examples)

本目录存放用于验证 PinBridge-Agent 全链路高难度工程闭环的 **3 个真实 `.eprj3` 工程测试案例**（均在嘉立创 EDA 专业版 v4.1 中使用真实立创现货料号构建，自带原理图、四象限 PCB 布局与导网表，且经防重叠自动整理）：

| 目录 | 案例名称 | 核心工程场景 | 闭环验证目标 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| [`01_mcu_migration_eco/`](01_mcu_migration_eco/README.md) | 工业传感控制板跨架构国产替代 | `STM32F103C8T6` → `CH32V203C8T6` (RISC-V) / `ESP32-S3` + `TINY8-UNSAT` 异常拦截 | 21 器件 140/140 (100%) 一致性 → 双路径非 Pin-to-Pin 约束求解 + UNSAT 冲突定位 → ECO + 跨架构固件编译通过 | ✅ 已完成并实测通过 |
| [`02_multirail_iot_audit/`](02_multirail_iot_audit/README.md) | 多电源域物联网板跨手册安全审查 | `ESP32-S3-N16R8` + `ME6211` + 5V `AT24C02` + 3.3V `LSM6DS3TR-C` | 18 器件 124/124 (100%) 一致性 → 0 误报检出 5V 过压/PSRAM 冲突/LDO 212°C 过热/悬空引脚 → `fix --apply` 自动放上拉+标 NC 后 DRC 清零 | ✅ 已完成并实测通过 |
| [`03_motor_ctrl_upgrade/`](03_motor_ctrl_upgrade/README.md) | 电机/执行器驱动采集板升级改版 | 锁定 `TB6612FNG` + CAN + 24V 分压/RC 滤波，主控 `STM32F103` (`v1`) → `STM32F407VET6` (`v2`) | `v1` (19 器件 DRC=0) & `v2` (22 器件 DRC=0) 双版 100% 匹配 → 跨封装迁移编译通过 + 真实 `v1 -> v2` `board_pins.patch` | ✅ 已完成并实测通过 |
