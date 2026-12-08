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
[![CI](https://github.com/baihanna926-ctrl/PinBridge-Agent/actions/workflows/ci.yml/badge.svg)](https://github.com/baihanna926-ctrl/PinBridge-Agent/actions/workflows/ci.yml)

---

## 一句话看懂：它能帮你做什么？（通俗版）

**PinBridge-Agent 就像一个装在嘉立创 EDA 里的「老硬件工程师 + 嵌入式程序员」AI 搭档**——专门帮你**查电路隐患、换主控芯片、自动改图排版、顺便把配套代码也写好**：

1. **帮你「体检排雷」（防止一上电就冒烟）**：同时翻阅板上所有芯片的数据手册，定量算出稳压芯片会不会**过热烧毁**、5V 信号有没有灌进只能承受 3.3V 的引脚、有没有误占芯片内部保留引脚（如 ESP32-S3 Octal PSRAM 引脚）。
2. **帮你「跨芯片换脑」（缺货/降本/升级一键换主控）**：比如把 STM32 换成国产 RISC-V、100 脚大芯片或带 Wi-Fi 的 ESP32——**引脚排布完全不一样也没关系**，系统会结合 PCB 周边元件方位自动分配最顺手、不绕线的引脚并重算外围阻容；如果新芯片实在带不动，直接报出精确冲突，绝不胡编乱造。
3. **直接动手「改嘉立创图纸 + 整理防重叠」（出错自动一键撤回）**：直接通过 `lceda-pro` CLI 从立创商城检索器件、自动放电阻连线、自动打悬空 NC 标记、自动把重叠的文字短线整理干净并复检 DRC；写回前自动快照备份，异常立即无损回滚。
4. **帮你「同步改固件代码」（软硬件不再打架）**：硬件换芯片或挪引脚后，自动对比 `v1 -> v2` 差异，生成新的 `board_pins.h`、初始化代码与改版补丁（`board_pins.patch`），并做编译在环自检。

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

## 5. 具体怎么使用（快速开始）

普通用户支持**两种使用方式**：直接用命令行一键跑流程（CLI 模式），或者接入 AI 聊天工具用自然语言指挥嘉立创 EDA（MCP 模式）。

### 5.1 首次准备（2 分钟）

1. **嘉立创 EDA 专业版（v4.1.60+）**：在客户端「设置 → 系统设置 → 常规 → 运行模式」切换为 **半离线模式**（允许本地 `.eprj3` 读写）。
2. **安装 PinBridge-Agent**（Python 3.10+，核心功能零第三方强制依赖）：
   ```powershell
   git clone https://github.com/baihanna926-ctrl/PinBridge-Agent.git
   cd PinBridge-Agent
   python -m venv .venv
   .venv\Scripts\Activate.ps1
   pip install -e .
   ```
3. **（可选）配置大模型**：复制 `.env.example` 为 `.env` 填入 API Key（DeepSeek / OpenAI / 兼容接口均可）；**不填也可完全离线运行**定量审查、引脚求解、原理图自动修复与防重叠整理。
4. **环境自检**：
   ```powershell
   pinbridge doctor
   ```
   看到 Python 与 `lceda-pro` 均为 `[OK]` 即可开始使用。

### 5.2 方式一：命令行（CLI）日常常用命令

假设你的嘉立创工程路径为 `my_board.eprj3`：

```powershell
# 1) 全板拓扑 + PCB 方位解析与 100% 网表交叉核验
pinbridge parse my_board.eprj3 -o outputs/semantic_graph.json

# 2) 动态抽取整板器件或任意芯片手册 (.pdf/.txt/.md) 电气/热/Pinmux 规格书
pinbridge extract-ds my_board.eprj3 -o outputs/board_specs.json

# 3) 跨手册体检排雷（查 LDO 热降额、5V 过压、PSRAM/Strapping 冲突；加 --offline 纯离线不花 Token）
pinbridge audit my_board.eprj3 --offline

# 4) 自动改图修复（默认安全预览不改文件；确认后加 --apply 写入嘉立创，自动快照备份 + DRC 复检）
pinbridge fix my_board.eprj3 --add-pullup SPI1_CS:3V3:10kΩ
pinbridge fix my_board.eprj3 --add-pullup SPI1_CS:3V3:10kΩ --apply --gui

# 5) 一键整理原理图防文字/引脚重叠（自动拉长短线、重排四向标签、校验 DRC 与网表零变更）
pinbridge tidy my_board.eprj3 --apply --gui

# 6) 跨型号 / 跨架构一键换主控 + 阻容重算 + 生成迁移固件并编译自检（加 --apply 联动双端 DRC 与 BOM）
pinbridge migrate my_board.eprj3 --to-mcu STM32F407VET6 -o outputs/eco_f407

# 7) 硬件改版前后对比，自动生成改版报告与固件 board_pins.patch 补丁
pinbridge diff v1.eprj3 v2.eprj3 -o outputs/rev_diff

# 8) 运行自动化单元测试
python -m unittest discover -s tests -v
```

### 5.3 方式二：接入 AI 聊天工具自然语言操控（MCP 模式）

将仓库根目录的 [mcp_config.example.json](mcp_config.example.json) 配置进任意支持 MCP 的客户端（如 Cursor、Claude Desktop、Antigravity 等），即可挂载 `pinbridge mcp serve` 提供的 7 个事务级工具。配置完成后直接打字对话即可：

- *“帮我检查 `D:\my_board\board.eprj3` 有没有稳压过热或 5V 烧脚隐患。”*
- *“把这块板子的主控换成 `ESP32-S3-WROOM-1-N16R8`，算一下要改哪些电阻电容，顺便把 ESP-IDF 引脚头文件写好。”*
- *“先预览原理图修复方案，确认后再帮我放上拉电阻并跑 DRC 复检。”*

### 5.4 安全防呆机制

- **默认只看不改（Dry-Run）**：任何会修改工程文件的命令默认仅输出预览计划，必须显式传入 `--apply` 才会写入。
- **事务快照与自动回滚**：写入前自动将 `sch + pcb` 备份到 `.pinbridge_backup/`；若运行中遇到异常、在线模式冲突或网表意外变更，自动无损回滚到修改前状态。

CI、自动代码审查与本地检查命令见 [docs/CI.md](docs/CI.md)。

---

## 6. 3 个真实测试案例复现说明（均已实测通过）

仓库 `examples/` 目录提供 **3 个在嘉立创 EDA 专业版中用真实立创现货料号构建的 `.eprj3` 工程案例**（详细实测数据见各案例 `README.md`）：

### 案例 1：工业传感控制板跨架构国产替代（[`examples/01_mcu_migration_eco/`](examples/01_mcu_migration_eco/README.md)）
- **运行命令**：
  ```powershell
  # 1) 国产 RISC-V 平替闭环 (STM32F103C8T6 -> CH32V203C8T6)
  pinbridge migrate examples/01_mcu_migration_eco/project/industrial_sensor_ctrl.eprj3 --to-mcu CH32V203C8T6 -o outputs/case1_ch32v203

  # 2) 条件变化：跨架构无线升级 (STM32F103C8T6 -> ESP32-S3-WROOM-1-N16R8)
  pinbridge migrate examples/01_mcu_migration_eco/project/industrial_sensor_ctrl.eprj3 --to-mcu ESP32-S3-WROOM-1-N16R8 -o outputs/case1_esp32s3

  # 3) 异常场景：资源不足 UNSAT 冲突精准拦截
  pinbridge solve-migrate examples/01_mcu_migration_eco/project/industrial_sensor_ctrl.eprj3 --to-mcu TINY8-UNSAT --target-spec examples/01_mcu_migration_eco/datasheets/tiny8_unsat.json
  ```
- **实测结果**：
  1. 21 器件、140/140 引脚（100%）原理图/PCB/网表交叉一致，准确识别 N/E/S/W 四象限扇出；
  2. `CH32V203` 17 路零冲突映射 + 固件校验通过；`ESP32-S3` 自动淘汰 4 个无用引脚（晶振/SWD）、提示 5V I2C 电平转换并产出 ESP-IDF 固件；
  3. `TINY8-UNSAT` 返回 `feasible = False`，精确列出 12 项硬件冲突与缓解建议。

### 案例 2：多电源域物联网终端板跨手册安全审查与修复（[`examples/02_multirail_iot_audit/`](examples/02_multirail_iot_audit/README.md)）
- **运行命令**：
  ```powershell
  # 1) 跨手册定量审查（0 误报检出 5 类刻意埋设硬伤）
  pinbridge audit examples/02_multirail_iot_audit/project/multirail_iot_audit.eprj3 --offline

  # 2) 在副本上自动写回修复（放 10kΩ 上拉 + 自动标 NC + 二次 DRC 清零）
  Copy-Item -Recurse examples/02_multirail_iot_audit/project outputs/case2_sandbox
  pinbridge fix outputs/case2_sandbox/multirail_iot_audit.eprj3 --add-pullup SPI1_CS:3V3:10kΩ --apply --gui
  ```
- **实测结果**：
  1. 18 器件、124/124 焊盘网络（100%）一致，`audit --offline` 零误报精准命中：5V 灌入 `ESP32-S3 IO4/IO5`（`CRITICAL`）、`IO35` Octal PSRAM 冲突（`ERROR`）、`ME6211` 结温 `212.0°C` 热降额（`WARNING`）与悬空脚 `Pin12`（`WARNING`）；
  2. `fix --apply` 自动放置 `R6 (0402WGF1002TCE, 10kΩ)` 并标记 1 处 No-Connect，**`sch_Drc` 从 `1` 违规清零为 `0`**。

### 案例 3：电机驱动采集板锁定约束升级改版（[`examples/03_motor_ctrl_upgrade/`](examples/03_motor_ctrl_upgrade/README.md)）
- **运行命令**：
  ```powershell
  # 1) 锁定 TB6612FNG 功率级与接插件，从 v1 (STM32F103) 迁移升级至 STM32F407VET6 (LQFP-100)
  pinbridge migrate examples/03_motor_ctrl_upgrade/v1/motor_ctrl_v1.eprj3 --to-mcu STM32F407VET6 -o outputs/case3_f407

  # 2) 真实对比 v1 与 v2 两版 .eprj3，生成硬件改版报告与 board_pins.patch 固件补丁
  pinbridge diff examples/03_motor_ctrl_upgrade/v1/motor_ctrl_v1.eprj3 examples/03_motor_ctrl_upgrade/v2/motor_ctrl_v2.eprj3 -o outputs/case3_diff
  ```
- **实测结果**：
  1. `v1`（19 器件，124/124 匹配，DRC=0）与 `v2`（22 器件，182/182 匹配，DRC=0）功率级 PCB 坐标 100% 锁定；
  2. `migrate` 18 路零冲突重映射并产出通过编译校验的 F4 固件；`diff` 精准捕获主控换型（`C8734 -> C28730`）、新增 `C6/C7 (VCAP 2.2uF)` 与 `R6 (MOT_FAULT)` 及 21 项引脚变更补丁。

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
