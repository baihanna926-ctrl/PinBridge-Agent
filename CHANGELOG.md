# 开发日志 (Changelog)

本文件记录 PinBridge-Agent 从立项启动到最终交付的真实迭代过程。

## [Unreleased]

### 2026-12-05 — 立项架构升级（全系跨手册审查 × 三端联动重构 × 固件编译在环）
- 根据立项评审反馈拓宽应用覆盖面并全面提升工程闭环深度：从单一芯片静态检查升级为**动态 Datasheet 解析驱动的全系板卡架构**。
- 新增规划四大高难度工程闭环：跨手册电气/热安全裕量定量核算、基于约束求解的非 Pin-to-Pin 换主控原理图/PCB/BOM 三端联动重构与 ECO 输出、固件跨平台无缝迁移以及 GCC/ESP-IDF 真实交叉编译在环验证（Compile-in-the-Loop）。
- 同步更新 `README.md`、`ACCEPTANCE.md`、`docs/ARCHITECTURE.md` 与 3 个跨架构真实工程验证方案。

### 2026-12-04 — Phase 1 启动与仓库初始化
- 初始化开源项目脚手架（`pyproject.toml`、`MIT LICENSE`、`.gitignore`、`.env.example`）。
- 完成初始中文 `README.md`、`ACCEPTANCE.md` 目标验收表以及 `docs/ARCHITECTURE.md` 系统架构文档。
- 实现 CLI 入口 `pinbridge` 与环境自检命令 `pinbridge doctor`，实机打通嘉立创 EDA 专业版 `lceda-pro doctor` 端点与桥接版本检测。
