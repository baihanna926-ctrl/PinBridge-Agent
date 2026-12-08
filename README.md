# PinBridge-Agent

> **跨手册硬件审查、主控迁移重构与固件编译闭环系统**
>
> **统一参赛话题**：#嘉立创EDA AI生态热身赛  #嘉立创EDA CLI API AI硬件开发工具生态热身赛
>
> 参赛赛道：**AI Agent 赛道**（底层同步兼容工具生态标准 MCP Server）

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Track](https://img.shields.io/badge/赛道-AI%20Agent-orange.svg)](#)
[![Scope](https://img.shields.io/badge/覆盖范围-全系%20MCU%20%2F%20SoC%20板卡-green.svg)](#)
[![Engine](https://img.shields.io/badge/架构-Datasheet%20%2B%20CP--SAT%20%2B%20LLM%20%2B%20GCC-purple.svg)](docs/ARCHITECTURE.md)

---

## 1. 工程背景、解决难题与实际价值

面向**全系嵌入式板卡**（ARM Cortex-M、RISC-V、无线 SoC 及外围电源/传感器/驱动电路）的**安全裕量审查、芯片缺货/国产替代换主控与底层固件迁移**三大高价值工程场景：

### 解决的核心工程难题
1. **跨芯片手册（Multi-Datasheet）隐性烧板/死机隐患难排查**：常规 ERC/DRC 仅检查连线语法，无法结合多颗芯片 Datasheet 联合核算全板电源树上电时序、LDO/开关管热耗散降额、跨电压域 `VIH/VIL`/耐压裕量及总线端接协议硬伤，易导致首板烧毁或隐性死机。
2. **非 Pin-to-Pin 跨平台换主控与改版重构成本极高**：面对芯片缺货涨价、国产化替代或产品高低配派生（如跨架构/跨封装换主控），工程师需人工翻阅数百页手册重排引脚复用、重算外围分压/滤波/晶振阻容、手动同步修改原理图与 PCB，并重写时钟树/DMA/中断及驱动代码，一次改版耗时数天且极易软硬脱节。

### 创造的实际工程与商业价值
- **大幅压缩改版与国产替代周期（数天 → 分钟级）**：打通「跨型号换主控选型 → 约束求解引脚重映射 → 原理图/PCB局部重布/BOM 三端联动重构 → 固件跨平台迁移与编译验证」自动化闭环，并联动**立创商城现货与基础库**实现 BOM 降本。
- **显著提升首板一次点亮率**：在打样贴片前通过跨手册定量裕量核算 + 真实交叉编译器在环验证（Compile-in-the-Loop），彻底拦截电气/热硬伤与软硬件配置偏差导致的废板返工。
- **全品类通用与生态即插即用**：依托动态芯片手册解析摆脱固定芯片模板限制，并将全套工程读写、约束求解与重构能力封装为开源 CLI 与标准 **MCP Server**，供社区开发者与主流 AI 编程工具直接复用。

---

## 2. 核心功能（四大高难度工程闭环）

- **📑 跨器件手册（Datasheet）深度电气与热裕量审查**：动态解析工程内主控、电源及外围 IC 手册参数，联合推理全板电源树功率与时序、器件热降额、跨压接口 `VIH/VIL`/耐压边界及总线端接硬伤，自动生成并调用 `lceda-pro` 写回修复补丁。
- **🧩 非 Pin-to-Pin 主控替换与原理图/PCB/BOM 三端联动重构**：基于确定性约束求解器（CP-SAT / Z3），在满足外设复用、时钟、DMA/中断及原 PCB 焊盘扇出方位约束下自动求解最优引脚重映射方案，自动重算外围分压/滤波/晶振匹配阻容，联动更新原理图、PCB 局部重布线与立创现货 BOM，输出完整工程变更单（ECO）。
- **⚙️ 手册驱动的 BSP/驱动生成与固件跨平台无缝迁移**：结合网表与芯片寄存器手册生成引脚复用、时钟树、DMA/中断配置及外设驱动代码；当硬件换主控或挪脚时，自动追踪迁移固件配置与驱动逻辑。
- **🔬 软硬件双端闭环验证（DRC + Compile-in-the-Loop）**：硬件侧自动执行嘉立创原生 `sch_Drc` 与 `pcb_Drc` 双端复检（含事务快照与失败自动回滚）；软件侧自动调用真实交叉编译工具链（ARM-GCC / RISC-V-GCC / ESP-IDF）执行编译自检并闭环修复至零报错产出可烧录固件。

> **与现有工具的核心差异**：突破传统插件“仅限文字聊天提建议”或“绑定单一芯片静态模板”的局限，以动态手册解析覆盖全系板卡，首创打通**「跨手册定量审查 → 约束求解三端重构 → 固件迁移与真实编译验证」**全链路工程闭环。

---

## 3. 系统架构

详细架构设计请查看 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)。

```mermaid
flowchart TB
    A[".eprj3 工程目录<br/>(.esch2 原理图 / .epcb2 版图 / 网表)"] --> B["全板拓扑与空间方位解析引擎"]
    D["器件 Datasheet PDF / 立创商城参数"] --> E["动态芯片规格与电气极限抽取器"]
    B --> F["跨手册电气/热裕量核算 & 约束求解器 (CP-SAT/Z3)"]
    E --> F
    F <--> G["多模型推理规划 Agent<br/>(支持多厂商模型横向验证)"]
    G -->|事务快照 + lceda-pro CLI| H["原理图 / PCB 局部重布 / 现货 BOM 三端重构 & ECO"]
    H -->|sch_Drc & pcb_Drc 双端复检| A
    G --> I["跨平台 BSP / 时钟树 / 外设驱动生成与迁移"]
    I --> J["GCC / ESP-IDF 交叉编译在环验证闭环"]
```

---

## 4. 目录结构

```text
PinBridge-Agent/
├── README.md                  # 项目中文说明文档
├── ACCEPTANCE.md              # 赛事目标验收表（逐项追踪验收标准与进度）
├── CHANGELOG.md               # 连续开发记录
├── pyproject.toml             # Python 项目与依赖配置
├── .env.example               # 模型 API、交叉编译链与 lceda-pro 环境变量模板
├── docs/
│   └── ARCHITECTURE.md        # 五层混合智能与编译在环系统架构文档
├── src/
│   └── pinbridge/
│       ├── __init__.py
│       ├── cli.py             # 命令行入口（当前含 doctor 环境与端点自检）
│       ├── eda/               # [开发中] .eprj3(.esch2/.epcb2) 解析、lceda-pro 三端写回与快照回滚
│       ├── datasheet/         # [开发中] 芯片手册 PDF 参数、引脚复用表与电气/热边界抽取器
│       ├── solver/            # [开发中] 非 Pin-to-Pin 引脚重映射约束求解器与阻容重算引擎
│       ├── rules/             # [开发中] 跨手册电源时序、热降额与电平裕量定量核算引擎
│       ├── agent/             # [开发中] 多模型推理审计、重构规划与 ECO 生成 Agent
│       ├── codegen/           # [开发中] 跨平台固件生成/迁移与 GCC/ESP-IDF 编译在环验证器
│       └── mcp/               # [开发中] 标准化事务级 MCP Server 封装
├── examples/                  # 3 个高难度真实 .eprj3 工程测试案例
│   ├── README.md
│   ├── 01_mcu_migration_eco/  # 案例 1：ARM -> RISC-V 跨架构非 Pin-to-Pin 国产替代三端重构
│   ├── 02_multirail_iot_audit/# 案例 2：多电源域无线物联网板跨手册裕量审查与自动修复
│   └── 03_motor_ctrl_upgrade/ # 案例 3：电机驱动采集板换封装升级、阻容重算与固件编译闭环
└── benchmarks/                # [开发中] 多厂商模型横向实测评测脚本与报告
```

---

## 5. 快速开始

> 当前处于 **Phase 1（立项启动与环境打通）**，已提供基础 CLI 框架与嘉立创 `lceda-pro` 实时端点自检。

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

复制 `.env.example` 为 `.env`，填入 `lceda-pro` 路径（可选，支持自动探测）与大模型 API Key：

```bash
cp .env.example .env
```

### 5.3 运行环境自检与工程解析

```bash
# 1. 环境与 lceda-pro 桥接端点自检
pinbridge doctor

# 2. 解析任意 .eprj3 工程（提取多页原理图语义拓扑 + .epcb2 版图空间扇出方位）
pinbridge parse path/to/your_project.eprj3 -o outputs/semantic_graph.json

# 3. 动态抽取任意芯片手册 (.pdf/.txt/.md) 或整板 .eprj3 器件电气/热/Pinmux 规格书
pinbridge extract-ds path/to/your_project.eprj3 -o outputs/board_specs.json
# （加 --use-llm 可启用大模型增强补全复杂芯片手册复用表）

# 4. 运行自动化单元测试
python -m unittest discover -s tests -v
```

---

## 6. 测试案例复现说明（安装、运行命令与预期结果）

仓库 `examples/` 目录规划了 **3 个覆盖不同芯片架构与工程闭环的真实 `.eprj3` 案例**（随开发进度逐步解锁对应子命令）：

### 案例 1：工业传感控制板跨架构国产替代三端重构（`examples/01_mcu_migration_eco/`）
- **运行命令**（规划）：
  ```bash
  pinbridge migrate examples/01_mcu_migration_eco/ctrl_arm.eprj3 --to-mcu CH32V203C8T6 --datasheet docs/datasheets/ --apply -o outputs/case01_eco
  pinbridge build-verify outputs/case01_eco/firmware
  ```
- **预期结果**：
  1. 自动解析原 ARM 主控板拓扑与新主控 Datasheet 引脚复用矩阵，通过约束求解器输出无冲突引脚重映射与晶振/滤波阻容重算方案；
  2. 调用 `lceda-pro` 完成主控替换、原理图重连、PCB 变更导入与局部自动布线优化，通过 `sch_Drc` 与 `pcb_Drc` 双端零错误复检，导出立创现货 BOM 与完整工程变更单（`ECO.md`）；
  3. 自动完成固件时钟树、中断与外设驱动跨架构迁移，并通过交叉编译器零报错生成 `.elf/.bin` 固件。

### 案例 2：多电源域物联网终端板跨手册安全裕量审查与修复（`examples/02_multirail_iot_audit/`）
- **运行命令**（规划）：
  ```bash
  pinbridge audit examples/02_multirail_iot_audit/iot_board.eprj3 --datasheets examples/02_multirail_iot_audit/datasheets/
  pinbridge fix examples/02_multirail_iot_audit/iot_board.eprj3 --apply
  pinbridge codegen examples/02_multirail_iot_audit/iot_board.eprj3 --verify-compile -o outputs/case02_fw
  ```
- **预期结果**：
  1. 跨手册定量检出全板电源树时序隐患、LDO 热降额不足、跨电压域 `VIH/VIL`/耐压越限及总线端接缺失等隐性硬伤；
  2. 通过 `lceda-pro` 自动写回电路修复补丁并通过二次 DRC 复检（异常场景下自动触发事务快照无损回滚）；
  3. 生成外设驱动与自检工程并通过编译闭环校验。

### 案例 3：电机/执行器驱动采集板升级改版闭环（`examples/03_motor_ctrl_upgrade/`）
- **运行命令**（规划）：
  ```bash
  pinbridge upgrade examples/03_motor_ctrl_upgrade/motor_v1.eprj3 --spec examples/03_motor_ctrl_upgrade/upgrade_spec.yaml --apply -o outputs/case03_v2
  pinbridge diff examples/03_motor_ctrl_upgrade/motor_v1.eprj3 outputs/case03_v2/motor_v2.eprj3 -o outputs/case03_diff
  ```
- **预期结果**：
  1. 在锁定既有功率级与接插件位置约束下，完成新增编码器/电流采样通道与主控换封装升级，自动重算采样分压与 RC 滤波参数；
  2. 同步输出原理图/PCB/BOM 三端更新工程、前后版本 ECO 差异报告及通过编译验证的升级版固件补丁。

---

## 7. 目标验收表与开发路线图

完整的逐项验收标准与实时完成状态请查看 **[ACCEPTANCE.md](ACCEPTANCE.md)**。

| 阶段 | 时间周期 | 核心目标 | 状态 |
| :--- | :--- | :--- | :--- |
| **Phase 1** | 2026.12.03 — 12.07 | `lceda-pro` 端点摸底、高难度工程闭环立项通过、初始化仓库与自检框架 | ✅ 已完成 |
| **Phase 2** | 2026.12.07 — 12.08 | 完成 `.eprj3`（`.esch2`/`.epcb2`）全板拓扑空间解析器与 Datasheet 动态规格抽取模块 | ✅ 已完成 |
| **Phase 3** | 2026.12.09 — 01.08 | 完成跨手册电气/热裕量核算引擎 + CP-SAT 非 Pin-to-Pin 引脚重映射与阻容重算求解器 | 🔄 进行中 |
| **Phase 4** | 2027.01.09 — 01.22 | 打通 `lceda-pro` 原理图/PCB局部重布/BOM 三端联动重构、ECO 输出与双端 DRC 复检闭环 | ⏳ 待开始 |
| **Phase 5** | 2027.01.23 — 02.02 | 打通跨平台固件迁移、GCC/ESP-IDF 编译在环验证、事务级 MCP Server 与多模型评测 | ⏳ 待开始 |
| **Phase 6** | 2027.02.03 — 02.12 | 3 个真实工程全链路复现验收、异常处理打磨、录制实操演示视频并提交 | ⏳ 待开始 |

---

## 8. 多厂商模型横向评测计划

本项目同一版本支持横向切换多家厂商大模型（DeepSeek、Qwen、Claude、Gemini 等），将在 `benchmarks/` 中基于真实工程实测对比：
- 跨手册电气/热隐患召回率与误报率
- 非 Pin-to-Pin 换主控三端重构一次 DRC 通过率
- 固件跨平台迁移一次编译通过率、平均耗时与 Token 成本

---

## 9. 开源协议

本项目基于 [MIT License](LICENSE) 开源。

---

`#嘉立创EDA AI生态热身赛`  `#嘉立创EDA CLI API AI硬件开发工具生态热身赛`
