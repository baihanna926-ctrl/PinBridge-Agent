# Case 1：工业传感控制板跨架构国产替代 (`01_mcu_migration_eco`)

## 1. 工程简介与硬件拓扑
本案例是一个真实的 21 器件工业传感控制板 `.eprj3` 工程（[industrial_sensor_ctrl.eprj3](project/industrial_sensor_ctrl.eprj3)），以 **ARM Cortex-M3 (`STM32F103C8T6`, LQFP-48, LCSC `C8734`)** 为源主控，PCB 物理布局按典型工业控制板四象限划分：

- **中心主控**：`U1` `STM32F103C8T6` (`30mm, 22mm`)
- **北侧 (N)**：`U2` `LSM6DS3TR-C` 六轴 IMU（3.3V `SPI1` + `IMU_INT1`）
- **东侧 (E)**：`U3` `AT24C02N-10SU-2.7` EEPROM（**5V 供电 + 4.7kΩ 上拉至 5V** `I2C1`，用于触发跨架构 5V-FT 耐压与电平转换约束）
- **南侧 (S)**：`U4` `CH340C` USB-UART 桥接（`USART1`）+ `H1` SWD 调试排针
- **西侧 (W)**：`USB1` Type-C（配 5.1kΩ CC 下拉）+ `U5` `AMS1117-3.3` + `Y1` 8MHz 外部晶振（配 22pF 负载电容）

> 附带异常测试规格文件：[datasheets/tiny8_unsat.json](datasheets/tiny8_unsat.json)（仅 3 个可用 GPIO 的极简 8 脚 MCU，用于验证无解冲突诊断）。

---

## 2. 一键复现命令

```powershell
# 1) 全板拓扑 + PCB 四象限扇出 + 网表 100% 交叉核验
pinbridge parse examples/01_mcu_migration_eco/project/industrial_sensor_ctrl.eprj3

# 2) 主线闭环：ARM (STM32F103) -> 国产 RISC-V (CH32V203C8T6) 端到端迁移与固件编译验证
pinbridge migrate examples/01_mcu_migration_eco/project/industrial_sensor_ctrl.eprj3 `
  --to-mcu CH32V203C8T6 -o outputs/case1_ch32v203

# 3) 条件变化：跨架构无线升级 -> ESP32-S3-WROOM-1-N16R8（自动取消晶振/SWD、避开 Strapping/PSRAM、提示 5V I2C 电平转换并产出 ESP-IDF 固件）
pinbridge migrate examples/01_mcu_migration_eco/project/industrial_sensor_ctrl.eprj3 `
  --to-mcu ESP32-S3-WROOM-1-N16R8 -o outputs/case1_esp32s3

# 4) 异常场景（UNSAT 冲突拦截）：强行迁移至资源不足的 8 脚 MCU，验证零幻觉拒答与精确冲突定位
pinbridge solve-migrate examples/01_mcu_migration_eco/project/industrial_sensor_ctrl.eprj3 `
  --to-mcu TINY8-UNSAT --target-spec examples/01_mcu_migration_eco/datasheets/tiny8_unsat.json
```

---

## 3. 实测预期结果对照

| 验证项 | 实测结果 |
| :--- | :--- |
| `parse` 原理图 ↔ `.net` ↔ `.epcb2` 一致性 | 21 器件、23 网络，**140/140 引脚（100.00%）零误差一致**，准确识别 N/E/S/W 四象限扇出 |
| `migrate -> CH32V203C8T6` | `feasible = True`，17 路信号零冲突映射，自动生成 `ECO.md` 与迁移固件，`build-verify` 通过 |
| `migrate -> ESP32-S3-WROOM-1-N16R8` | `feasible = True`，自动淘汰 4 个无用引脚（`OSC_IN/OUT`、`SWDIO/SWCLK`），自动避开 `GPIO35~37` 与 Strapping 脚并输出 5V 电平转换及 `EN RC` 阻容变更，ESP-IDF 固件校验通过 |
| `solve-migrate -> TINY8-UNSAT` | `feasible = False`，精确列出 **12 项硬件外设/引脚冲突原因与替代缓解方案**，无任何幻觉引脚分配 |
