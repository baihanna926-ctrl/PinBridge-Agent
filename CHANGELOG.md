# 开发日志 (Changelog)

本文件记录 PinBridge-Agent 从立项启动到最终交付的真实迭代过程。

## [Unreleased]

### 2026-12-18 — 完成模块 A6–A7（三端联动重构 / 固件跨平台迁移与编译在环闭环）& Case 3 双版改版工程
- **完成模块 A6（原理图/PCB/BOM 三端联动重构与自动修复）**：新增 `src/pinbridge/eda/fixer.py` 与 `src/pinbridge/eda/migrator.py`，解锁 `pinbridge fix` 与 `pinbridge migrate` 命令：
  - 支持基于事务快照的安全预览（Dry-Run）与真实写回修复（自动添加缺失上拉电阻、标记悬空引脚 `NO_CONNECT`），写回后自动执行原理图/PCB 双端 DRC 复检，异常时无损回滚；
  - 打通「跨手册约束求解 → ECO 变更单 → 固件迁移编译闭环 → `lceda-pro` 双端 DRC 复检与 BOM 导出」端到端流水线。
- **完成模块 A7（跨平台固件生成、编译在环验证与双版改版 Diff）**：新增 `src/pinbridge/codegen/`（`generator.py`、`compiler_loop.py`、`differ.py`）与 `tests/test_codegen_and_build_verify.py`，解锁 `pinbridge codegen`、`pinbridge build-verify` 与 `pinbridge diff` 命令：
  - 自动生成 `board_pins.h`、时钟树与外设初始化 Bring-up 代码（覆盖 `stm32-hal` / `esp-idf` 跨架构模板）；
  - 支持真实 GCC 交叉编译在环验证与 C99 语义契约兜底校验，以及 `v1 -> v2` `.eprj3` 硬件差异分析与 `board_pins.patch` 自动生成。
- **新增 Case 3 真实改版工程**（`examples/03_motor_ctrl_upgrade/`）：锁定 `TB6612FNG` 电机驱动功率级 + CAN + 24V 采样分压电路，完整交付 `v1`（`STM32F103`，19 器件 DRC=0）与 `v2`（`STM32F407VET6`，22 器件 DRC=0）两版真实 `.eprj3` 工程，支持一键 `pinbridge diff` 输出硬件与固件 Patch。
- **多模型推理客户端与单窗桥接稳定性加固**：
  - 升级 `src/pinbridge/llm.py`：支持推理型大模型 `<think>` 标签剥离、HTTP 400 参数自动降级（`response_format`/`temperature`）、`IncompleteRead` 瞬断重试与超时不重复计费保护，兼容主流 OpenAI 协议兼容端点；
  - 优化 `src/pinbridge/agent/auditor.py` 上下文序列化（剔除空字段与紧凑 JSON，减少 ~37% 输入 Token 消耗且零信息损失）；
  - 扩展 `src/pinbridge/eda/pcb_router.py` 支持复用已有会话 `existing_session_id`。
- 同步更新 `ACCEPTANCE.md`（标记 `A6 ✅`、`A7 ✅`、`Case 3 ✅`）与 `examples/README.md`。

### 2026-12-14 — 消除 PCB 90° 直角走线（45° 倒角升级）& 完成模块 A5（非 Pin-to-Pin 换主控约束求解与阻容重算）
- **PCB 工程走线规范升级**：升级 `src/pinbridge/eda/astar_router.py`，新增焊盘径向 45° 八向狗腿线出口、逃逸射线异网走线碰撞拦截与带障碍栅格安全校验的同层 45° 倒角后处理；新增 `count_right_angle_bends()` 及 `tests/test_pcb_router_rules.py` 零直角断言，并在 Case 1 工程实机复跑验证 PinBridge 自研锁定走线 **0 处 90° 直角拐点**、0 飞线、6/6 分级线宽审计 PASS。
- **完成模块 A5（非 Pin-to-Pin 主控迁移约束求解器）**：新增 `src/pinbridge/solver/`（`target_catalog.py`、`passives_calc.py`、`pinmux_solver.py`）与 `tests/test_pinmux_solver.py`，解锁 `pinbridge solve-migrate` 命令：
  - 支持基于 MRV 分支定界（Branch-and-Bound）的精确外设实例一致约束求解与 PCB 八向空间扇出优化，内置 `STM32F103C8T6` / `CH32V203C8T6` / `STM32F407VET6` / `ESP32-S3-WROOM-1-N16R8`（支持 `--target-spec` 任意扩展）；
  - 自动按 E24 工业标准重算晶振负载电容、分压电阻、RC 低通滤波、ESP32-S3 `EN` 复位延时电路与跨压电平转换需求；
  - 面对引脚/外设不足的目标芯片（如 `TINY8-UNSAT`）确定性返回 `UNSAT` 与结构化硬件冲突清单，拒绝大模型幻觉乱分脚。
- 同步更新 `ACCEPTANCE.md`（标记 `A5 ✅`）与 `examples/README.md`。

### 2026-12-11 — 完成模块 A4（跨芯片手册电气与热安全裕量审查引擎）与 Case 2 真实工程
- 新增 `src/pinbridge/rules/`（`mcu_db.py`、`engine.py`）与 `src/pinbridge/agent/auditor.py`，解锁 `pinbridge audit` 命令：
  - 支持多器件手册联合定量核算：LDO 满载结温与 $25^\circ\text{C}/55^\circ\text{C}$ 安全持续电流热降额、压差裕量、芯片供电过压/欠压、5V-FT 耐压倒灌、跨压逻辑 $V_{IH}$ 门限欠压（精准排除无源 Type-C 接插件误报）、ESP32-S3 Octal PSRAM/Strapping 冲突及悬空未标 NC 检查；
  - 支持 `--offline` 纯确定性零误报模式，以及叠加多厂商大模型混合深度审计。
- 新增 **Case 2 真实工程**（`examples/02_multirail_iot_audit/`：`ESP32-S3-WROOM-1-N16R8` + `ME6211` + 5V `AT24C02` + `LSM6DS3TR-C`，18 器件、124/124 焊盘网络 100% 匹配，0 误报精准检出 5 类埋设硬伤）。
- 新增单元测试 `tests/test_cross_datasheet_audit.py`，同步更新 `ACCEPTANCE.md`（标记 `A4 ✅`、`Case 1 ✅`、`Case 2 ✅`）。

### 2026-12-09 — 升级 PCB 50/50 混合布线架构（自研双层障碍感知 A* + 嘉立创极速引擎协同）
- 新增 `src/pinbridge/eda/astar_router.py`：基于 `5 mil` 精密网格、H-V 正交分层纪律（顶层横向/底层纵向）、多引脚 IC 门前扇出走廊保护与 `0.5mm` 细间距焊盘径向直出的自研障碍感知 A* 布线器。
- 升级 `src/pinbridge/eda/pcb_router.py` 与 `pinbridge route --hybrid-ratio 0.5`：支持按工程关键度 5/5 切分网络，自研内核锁定直布 ~50% 核心网络（时钟晶振/高速总线/控制/关键电源）并由嘉立创引擎保留锁定铜皮协同补齐其余网络与底层覆铜，同时附全量实测线宽回读审计。
- 在 Case 1 上实机验证 50/50 混合布线（10/23 关键网自研直布 105 段锁定铜皮 + 13/23 嘉立创协同补齐，0 未布飞线，6/6 线宽分级全部 PASS），新增 A* 绕障单元测试 `tests/test_pcb_router_rules.py`。

### 2026-12-08 — 完成模块 A3（通用芯片手册 Datasheet 动态规格抽取引擎）与原理图/PCB 防碰撞整理
- 新增 `src/pinbridge/llm.py`：轻量级零外部依赖 OpenAI 兼容多模型客户端，支持耗时与 Token 统计及平滑降级。
- 新增 `src/pinbridge/datasheet/`（`models.py`、`pdf_reader.py`、`extractor.py`），解锁 `pinbridge extract-ds` 命令：
  - 支持多后端 PDF/文本芯片手册读取（`pymupdf` / `pdfplumber` / `pypdf` / 内置 FlateDecode 兜底）及高价值章节页码智能切片，避免百页手册撑爆大模型上下文；
  - 支持直接扫描真实 `.eprj3` 工程提取全板主控/LDO/保险丝/传感器/驱动 IC 的供电电压、压差、输出电流、封装典型热阻 $\theta_{JA}$、LQFP/QFN 四边物理方位及官方 Datasheet URL；
  - 支持可选 `--use-llm` 启用多模型结构化补全 Pinmux 复用矩阵、5V 容忍 (`FT`) 与 `VIH/VIL` 门限。
- 新增 `tests/test_datasheet_extractor.py` 单元测试（6 项测试全通过），同步更新 `ACCEPTANCE.md`（标记 `A3 ✅`）与 `pyproject.toml`。

### 2026-12-07 — 立项通过 & 完成模块 A2（`.eprj3` 全板拓扑与 `.epcb2` 空间方位解析引擎）
- 完成 `src/pinbridge/eda/` 核心解析与客户端桥接模块（`models.py`、`bridge.py`、`eprj3_parser.py`），解锁 `pinbridge parse` 命令：
  - 支持 `.esch2` 多页原理图符号引脚几何变换、并查集 T 型节点导线连通性求解、显式 `NO_CONNECT` 识别及上拉/下拉/串联无源语义抽取；
  - 支持 `.epcb2` PCB 版图层叠识别、元件毫米级物理坐标转换、外设相对于主控的八向空间扇出方位（`N/NE/E/SE/S/SW/W/NW`）计算及 `PAD_NET` 焊盘网络同步率核验；
  - 支持与导出的 `.net` 网表执行引脚级交叉验证（295 元件 / 727 引脚实测匹配率 100.00%）。
- 封装 `LcedaBridge`（支持 `doctor`、`mode query` 在线模式拦截、无头会话异步挂载就绪等待与 `invoke` 调用）。
- 新增自动化单元测试 `tests/test_eprj3_parser.py` 并更新 `ACCEPTANCE.md`（标记 `A2 ✅`）。

### 2026-12-05 — 立项架构升级（全系跨手册审查 × 三端联动重构 × 固件编译在环）
- 根据立项评审反馈拓宽应用覆盖面并全面提升工程闭环深度：从单一芯片静态检查升级为**动态 Datasheet 解析驱动的全系板卡架构**。
- 新增规划四大高难度工程闭环：跨手册电气/热安全裕量定量核算、基于约束求解的非 Pin-to-Pin 换主控原理图/PCB/BOM 三端联动重构与 ECO 输出、固件跨平台无缝迁移以及 GCC/ESP-IDF 真实交叉编译在环验证（Compile-in-the-Loop）。
- 同步更新 `README.md`、`ACCEPTANCE.md`、`docs/ARCHITECTURE.md` 与 3 个跨架构真实工程验证方案。

### 2026-12-04 — Phase 1 启动与仓库初始化
- 初始化开源项目脚手架（`pyproject.toml`、`MIT LICENSE`、`.gitignore`、`.env.example`）。
- 完成初始中文 `README.md`、`ACCEPTANCE.md` 目标验收表以及 `docs/ARCHITECTURE.md` 系统架构文档。
- 实现 CLI 入口 `pinbridge` 与环境自检命令 `pinbridge doctor`，实机打通嘉立创 EDA 专业版 `lceda-pro doctor` 端点与桥接版本检测。
