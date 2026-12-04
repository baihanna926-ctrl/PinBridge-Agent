# 测试案例说明 (Examples)

本目录存放用于验证 PinBridge-Agent 核心能力的 **3 个真实 `.eprj3` 工程测试案例**（严格对齐赛事至少 3 个可运行测试案例的要求）：

| 目录 | 案例名称 | 目标平台 | 验证目标 | 状态 |
| :--- | :--- | :--- | :--- | :--- |
| `01_esp32s3_iot_board/` | ESP32-S3 物联网开发板 | ESP32-S3 | 语义网表解析 + Strapping/PSRAM/USB 专项审计 + ESP-IDF Bring-up 固件生成 | ⏳ 待补充工程文件 |
| `02_stm32_ctrl_board/` | STM32 控制采集板 | STM32 | 语义网表解析 + BOOT/SWD/晶振/ADC 专项审计 + STM32 引脚配置与 HAL 自检代码生成 | ⏳ 待补充工程文件 |
| `03_faulty_and_rev_diff/` | 典型错题板 & v1→v2 改版同步 | STM32 / ESP32-S3 | 5+ 经典嵌入式硬件隐患检出 → EDA CLI 自动修复 → 二次复检通过 → 改版固件 Patch | ⏳ 待补充工程文件 |
