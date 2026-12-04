# 开发日志 (Changelog)

本文件记录 PinBridge-Agent 从立项启动到最终交付的真实迭代过程。

## [Unreleased]

### 2026-12-04 — Phase 1 启动与仓库初始化
- 初始化开源项目脚手架（`pyproject.toml`、`MIT LICENSE`、`.gitignore`、`.env.example`）。
- 完成中文 `README.md`（含必填参赛话题 `#嘉立创EDA AI生态热身赛` 及 3 个案例复现说明）、`ACCEPTANCE.md` 目标验收表以及 `docs/ARCHITECTURE.md` 系统架构文档。
- 规划 3 个真实嵌入式测试案例目录（`examples/`）。
- 实现 CLI 入口 `pinbridge` 与环境自检命令 `pinbridge doctor`，实机打通嘉立创 EDA 专业版 `lceda-pro doctor` 端点与桥接版本检测。

### 2026-12-04 — 加固 EDA CLI 自检
- `pinbridge doctor` 在官方 `lceda-pro` / `easyeda-pro` 检测基础上，增加统一 JSON envelope 解析、未连接窗口 `[WARN]`、空输出 / 非法 JSON / 超时处理。
- `LCEDA_CLI_PATH` 支持指向目录；`.env` 读取兼容 UTF-8 BOM。
- 新增 `tests/test_cli.py`（14 个用例），覆盖 CLI 定位、JSON 返回解析与 `.env` 读取。
