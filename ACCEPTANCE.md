# PinBridge-Agent 目标验收表

本表严格对应赛事立项目标，用于追踪各项核心功能的**可验证验收标准、复现命令与当前状态**，并在开发过程中随 Git 提交持续更新。

> 状态说明：`✅ 已完成` | `🔄 进行中` | `⏳ 待开始`

---

## 一、 核心能力验收项

| 编号 | 验收模块 | 目标描述 | 可验证验收标准（DoD） | 验证方式 / 命令 | 当前状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A1** | 基础框架与环境自检 | 建立规范项目结构，可检测本地 Python、模型配置与嘉立创 EDA CLI 状态 | 运行自检命令可准确输出环境状态与缺失项提示 | `pinbridge doctor` | ✅ 已完成 |
| **A2** | `.eprj3` 语义网表解析 | 真实读取 `.eprj3` / EDA CLI 导出数据，提取 MCU 引脚连接拓扑与总线 | 无 Mock 数据，正确输出 JSON 格式 MCU 拓扑与电源/总线列表 | `pinbridge parse <file.eprj3>` | ⏳ 待开始 |
| **A3** | 嵌入式专项逻辑审计 | 覆盖 STM32 & ESP32-S3 经典硬件坑（Strapping/BOOT/SWD/I2C上拉/UART交叉/电平冲突） | 在错题板案例中准确检出预埋的 5 类以上嵌入式隐患，附元件/网络定位 | `pinbridge audit <file.eprj3>` | ⏳ 待开始 |
| **A4** | EDA CLI 自动修复与复检 | 通过嘉立创 EDA CLI 对真实工程执行修改/标注，并二次复检确认 | 修改后的 `.eprj3` 在嘉立创 EDA 中可正常打开，且复检对应错误清零 | `pinbridge fix <file.eprj3>` | ⏳ 待开始 |
| **A5** | Bring-up 固件自动生成 | 根据原理图一键生成 `board_pins.h` 与 STM32 / ESP-IDF 自检工程骨架 | 生成代码与原理图引脚 100% 一致，且可通过对应工具链编译无语法错误 | `pinbridge codegen <file.eprj3>` | ⏳ 待开始 |
| **A6** | 硬件改版（v1→v2）Diff 同步 | 对比两版 `.eprj3` 工程，识别引脚/器件变更并生成固件 Patch | 准确列出新增/删除/换脚清单，并输出可直接应用的固件引脚变更 Patch | `pinbridge diff v1.eprj3 v2.eprj3` | ⏳ 待开始 |
| **A7** | MCP Server & Skill 封装 | 将核心读写与审计能力暴露为标准 MCP Server | 可在支持 MCP 的主流 AI 客户端中成功加载并调用至少 4 个核心工具 | `pinbridge mcp serve` | ⏳ 待开始 |
| **A8** | 多模型验证 Benchmark | 使用 3 个测试案例横向评测 ≥ 3 款主流大模型 | `benchmarks/` 输出完整对比表格（检出率、误报率、修复率、耗时） | `python benchmarks/run_eval.py` | ⏳ 待开始 |

---

## 二、 赛事必交测试案例验收项（≥ 3 个真实工程）

| 案例编号 | 工程名称 | 目标平台 | 核心验证内容 | 路径 | 当前状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Case 1** | ESP32-S3 物联网开发板 | ESP32-S3 | 语义网表提取 + Strapping/PSRAM/USB 专项审计 + ESP-IDF Bring-up 固件生成 | `examples/01_esp32s3_iot_board/` | ⏳ 待开始 |
| **Case 2** | STM32 控制采集板 | STM32 | 语义网表提取 + BOOT/SWD/晶振/ADC 审计 + STM32 引脚配置与 HAL 自检代码生成 | `examples/02_stm32_ctrl_board/` | ⏳ 待开始 |
| **Case 3** | 典型错题板 & v1→v2 改版同步 | STM32 / ESP32-S3 | 5+ 经典嵌入式暗雷检出 → CLI 自动修复 → 二次复检通过 → 改版固件 Diff Patch | `examples/03_faulty_and_rev_diff/` | ⏳ 待开始 |

---

## 三、 最终交付物自查清单（对齐官方细则）

- [x] GitHub 公开仓库已创建，且保持从启动阶段开始的真实连续 Commit / PR 记录
- [x] `README.md` 已完整保留必填参赛话题：`#嘉立创EDA AI生态热身赛`
- [x] 中文 `README.md` 与 `ACCEPTANCE.md` 已建立，写明安装步骤、运行命令与 3 个案例预期结果
- [ ] 至少 3 个可一键复现运行的真实测试案例
- [ ] 具备条件变化与异常场景处理能力（非法输入拦截、CLI 失败回滚、引脚冲突降级提示等）
- [ ] 项目演示视频（含话题 `#嘉立创EDA AI生态热身赛`，覆盖：目标用户与场景、真实输入与操作结果、**条件变化/异常处理演示**、对照立项目标的完成情况与现有限制）
- [ ] 评审前最终复现自检通过
