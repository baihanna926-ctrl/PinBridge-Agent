# 开发日志 (Changelog)

本文件记录 PinBridge-Agent 从立项启动到最终交付的真实迭代过程。

## [Unreleased]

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
