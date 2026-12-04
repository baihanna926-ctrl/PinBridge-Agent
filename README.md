# PinBridge-Agent

> **面向 STM32 与 ESP32-S3 的嘉立创 EDA 软硬协同闭环 AI 助手**
>
> **话题**：#嘉立创EDA AI生态热身赛
>
> 参赛赛道：**AI Agent 赛道**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Track](https://img.shields.io/badge/赛道-AI%20Agent-orange.svg)](#)
[![MCU](https://img.shields.io/badge/MCU-STM32%20%7C%20ESP32--S3-green.svg)](#)
[![Status](https://img.shields.io/badge/Status-Phase%201%20立项启动-yellow.svg)](ACCEPTANCE.md)
[![CI](https://github.com/baihanna926-ctrl/PinBridge-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/baihanna926-ctrl/PinBridge-Agent/actions/workflows/ci.yml)

---

## 1. 项目简介与解决痛点

在嵌入式硬件开发中，**原理图设计**与**固件驱动开发**之间长期存在信息割裂，导致三大高频痛点：

1. **传统 DRC 查不出“嵌入式逻辑暗雷”**：例如 ESP32-S3 的 Strapping 引脚（`GPIO0/3/45/46`）或 Octal PSRAM 引脚误占、STM32 `BOOT0`/`SWD` 调试口冲突、I2C 缺上拉电阻、UART `TX/RX` 未交叉、非 5V 容忍引脚误接 5V 信号等，往往要等打样回板“变砖”后才能发现。
2. **硬件与软件配置重复劳动**：画完 `.eprj3` 原理图后，工程师需要肉眼核对几十上百个引脚，手动在 STM32CubeMX / ESP-IDF 中逐一配置引脚并编写外设自检代码。
3. **硬件改版（v1 → v2）同步易漏**：原理图调整引脚或器件后，软件侧缺乏自动化 Diff 机制，极易遗漏修改导致调试排错耗时。

**PinBridge-Agent** 采用 **“确定性网表解析与规则引擎 + LLM 多步推理 Agent + 嘉立创 EDA CLI 写回校验”** 的混合架构，消除大模型直接读工程产生的引脚幻觉，打通 **「读 `.eprj3` → 嵌入式专项审计 → CLI 自动修复与复检 → 一键生成 Bring-up 固件 → v1/v2 改版同步」** 全闭环。

---

## 2. 核心功能

- **🔍 `.eprj3` 语义网表提取**：真实解析嘉立创 EDA 工程，构建以 MCU 为中心的引脚连接拓扑、外设总线挂载关系与电源树。
- **🛡️ STM32 / ESP32-S3 专项逻辑审计**：结合芯片官方引脚复用表与外设电气规则，联合 LLM Agent 检出传统 DRC 无法覆盖的嵌入式隐患，输出带元件/网络定位的审计报告。
- **🔧 嘉立创 EDA CLI 自动修复闭环**：生成结构化修复计划（Fix Plan），确认后通过 EDA CLI 执行自动化修改与问题标注，并自动重新拉取工程做二次复检。
- **⚡ 一键生成可编译 Bring-up 固件**：自动生成 `board_pins.h`、STM32CubeMX / ESP-IDF 配置骨架以及板级自检代码（I2C 扫描、串口回环、GPIO/ADC 巡检）。
- **🔄 硬件改版（v1 → v2）软硬 Diff 同步**：对比两版 `.eprj3` 工程，自动输出受影响外设清单与固件引脚变更 Patch。
- **🔌 标准化 MCP Server & Agent Skill**：将底层 EDA 读写能力封装为标准 MCP / Skill，方便社区开发者接入主流 AI 编程工具复用。

---

## 3. 系统架构

详细架构设计请查看 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

```mermaid
flowchart LR
    A[".eprj3 工程 / 嘉立创 EDA CLI"] --> B["确定性网表与拓扑解析器"]
    B --> C["MCU 语义网表图"]
    C --> D["静态硬规则引擎<br/>(STM32 / ESP32-S3 引脚库)"]
    C --> E["LLM 深度审计 Agent<br/>(支持多模型切换)"]
    D --> F["审计报告 & 修复计划 Fix Plan"]
    E --> F
    F -->|CLI 写回与二次复检| A
    C --> G["BSP & Bring-up 固件生成器"]
    C --> H["v1 -> v2 改版 Diff 引擎"]
```

---

## 4. 目录结构

```text
PinBridge-Agent/
├── README.md                  # 项目中文说明文档
├── ACCEPTANCE.md              # 赛事目标验收表（逐项追踪验收标准与进度）
├── CHANGELOG.md               # 连续开发记录
├── pyproject.toml             # Python 项目与依赖配置
├── .env.example               # 模型 API 与嘉立创 EDA CLI 环境变量模板
├── docs/
│   └── ARCHITECTURE.md        # 系统架构与模块设计文档
├── src/
│   └── pinbridge/
│       ├── __init__.py
│       ├── cli.py             # 命令行入口（当前含 doctor 环境自检）
│       ├── eda/               # [开发中] .eprj3 解析器与嘉立创 EDA CLI 封装
│       ├── rules/             # [开发中] STM32 / ESP32-S3 引脚知识库与硬规则引擎
│       ├── agent/             # [开发中] 多模型推理审计与修复规划 Agent
│       ├── codegen/           # [开发中] STM32 / ESP-IDF Bring-up 固件生成与 Diff
│       └── mcp/               # [开发中] 标准化 MCP Server 封装
├── examples/                  # 3 个可运行真实工程测试案例
│   ├── README.md
│   ├── 01_esp32s3_iot_board/  # 案例 1：ESP32-S3 物联网开发板
│   ├── 02_stm32_ctrl_board/   # 案例 2：STM32 控制采集板
│   └── 03_faulty_and_rev_diff/# 案例 3：高危错题板自动修复 + v1->v2 改版同步
└── benchmarks/                # [开发中] 多模型对比评测脚本与结果报告
```

---

## 5. 快速开始

> 当前处于 **Phase 1（立项启动与环境打通）**，已提供基础 CLI 框架与本地环境自检命令。

### 5.1 安装依赖

```bash
# 克隆仓库
git clone https://github.com/baihanna926-ctrl/PinBridge-Agent.git
cd PinBridge-Agent

# 创建虚拟环境并可编辑安装（推荐 Python 3.10+）
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1

pip install -e .
```

### 5.2 配置环境变量

复制 `.env.example` 为 `.env`，填入你的嘉立创 EDA CLI 路径和大模型 API Key：

```bash
cp .env.example .env
```

### 5.3 运行环境自检

```bash
pinbridge doctor
```

CI、自动代码审查与本地检查命令见 [docs/CI.md](docs/CI.md)。

---

## 6. 测试案例复现说明（安装、运行命令与预期结果）

仓库 `examples/` 目录规划了 **3 个可运行的真实 `.eprj3` 测试案例**（随开发进度逐步解锁对应子命令）：

### 案例 1：ESP32-S3 物联网开发板（`examples/01_esp32s3_iot_board/`）
- **运行命令**（规划）：
  ```bash
  pinbridge audit examples/01_esp32s3_iot_board/board.eprj3
  pinbridge codegen examples/01_esp32s3_iot_board/board.eprj3 --target esp-idf -o outputs/case01_fw
  ```
- **预期结果**：
  1. 成功解析 `.eprj3` 并输出 ESP32-S3 引脚连接拓扑（Type-C USB、I2C 传感器、SPI 屏幕、按键/LED）及电源树 JSON；
  2. 完成 Strapping 引脚（`GPIO0/3/45/46`）、Octal PSRAM 占用及 USB 差分引脚专项审计报告；
  3. 在 `outputs/case01_fw` 生成与原理图引脚 100% 对应的 `board_pins.h` 与可编译的 ESP-IDF 板级自检固件。

### 案例 2：STM32 控制采集板（`examples/02_stm32_ctrl_board/`）
- **运行命令**（规划）：
  ```bash
  pinbridge audit examples/02_stm32_ctrl_board/board.eprj3
  pinbridge codegen examples/02_stm32_ctrl_board/board.eprj3 --target stm32-hal -o outputs/case02_fw
  ```
- **预期结果**：
  1. 提取 STM32 主控外设拓扑（SWD、HSE 晶振、UART、I2C、PWM、ADC）；
  2. 完成 `BOOT0/NRST/SWD`、5V 容忍（FT）电平域与 ADC 通道合法性审查；
  3. 生成 STM32 引脚映射配置、`board_pins.h` 及 HAL 外设巡检源码。

### 案例 3：典型错题板自动修复 & v1→v2 改版同步（`examples/03_faulty_and_rev_diff/`）
- **运行命令**（规划）：
  ```bash
  pinbridge audit examples/03_faulty_and_rev_diff/faulty_v1.eprj3
  pinbridge fix examples/03_faulty_and_rev_diff/faulty_v1.eprj3 --apply
  pinbridge diff examples/03_faulty_and_rev_diff/board_v1.eprj3 examples/03_faulty_and_rev_diff/board_v2.eprj3 -o outputs/case03_patch
  ```
- **预期结果**：
  1. 准确检出预埋的 5+ 类经典嵌入式硬件暗雷（Strapping 误拉、I2C 缺上拉、UART `TX/RX` 未交叉、SWD 冲突等）；
  2. 调用嘉立创 EDA CLI 执行修复/标注后，自动二次复检确认高危错误清零，且工程可在嘉立创 EDA 中正常打开；
  3. 对比 v1/v2 两版工程，输出引脚/外设变更报告与固件侧引脚变更 Patch；当遇到引脚资源不足或异常输入时给出明确的异常处理与回退提示。

---

## 7. 目标验收表与开发路线图

完整的逐项验收标准与实时完成状态请查看 **[ACCEPTANCE.md](ACCEPTANCE.md)**。

| 阶段 | 时间周期 | 核心目标 | 状态 |
| :--- | :--- | :--- | :--- |
| **Phase 1** | 2026.12.03 — 12.10 | 摸清嘉立创 EDA CLI 能力边界、完成立项、初始化仓库与环境自检 | 🔄 进行中 |
| **Phase 2** | 2026.12.11 — 12.25 | 完成 `.eprj3` 语义解析器、STM32/ESP32-S3 规则库与 EDA CLI 封装 | ⏳ 待开始 |
| **Phase 3** | 2026.12.26 — 01.12 | 跑通审图 Agent、CLI 自动修复闭环、Bring-up 固件生成与 v1→v2 Diff | ⏳ 待开始 |
| **Phase 4** | 2027.01.13 — 01.31 | 完成 3 个真实测试案例、多模型验证评测、MCP Server 封装与社区公测 | ⏳ 待开始 |
| **Phase 5** | 2027.02.01 — 02.12 | 文档精修、逐项验收复现、录制完整实操演示视频并提交 | ⏳ 待开始 |

---

## 8. 多模型验证计划

本项目支持通过 OpenAI 兼容接口切换多款主流大模型，后续将在 `benchmarks/` 目录中基于 3 个真实测试案例横向验证以下指标：
- 问题检出率（Recall）与误报率（False Positive Rate）
- CLI 修复计划一次通过率
- 单次审图平均耗时与 Token 成本

---

## 9. 开源协议

本项目基于 [MIT License](LICENSE) 开源，欢迎各位嵌入式与硬件开发者提 Issue、PR 或直接拿自己的 `.eprj3` 工程试用反馈。

---

`#嘉立创EDA AI生态热身赛`
