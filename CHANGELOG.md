# 开发日志 (Changelog)

本文件记录 PinBridge-Agent 从立项启动到最终交付的真实迭代过程。

## [Unreleased]

### 2026-12-04 — Phase 1 启动与仓库初始化
- 初始化开源项目脚手架（`pyproject.toml`、`MIT LICENSE`、`.gitignore`、`.env.example`）。
- 完成中文 `README.md`、逐项对应的 `ACCEPTANCE.md` 目标验收表以及 `docs/ARCHITECTURE.md` 系统架构设计文档。
- 规划 3 个真实嵌入式测试案例目录（`examples/`）。
- 实现初始 CLI 入口 `pinbridge` 与环境自检命令 `pinbridge doctor`（检测 Python 版本、环境变量与嘉立创 EDA CLI 路径配置）。
