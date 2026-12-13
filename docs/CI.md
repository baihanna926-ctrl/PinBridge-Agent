# CI 与代码审查

本仓库包含两套 GitHub Actions：

| 文件 | 作用 | 是否必需 |
|---|---|---|
| `.github/workflows/ci.yml` | lint、类型检查、Python 3.10–3.13 测试矩阵、构建与安装冒烟 | 必需 |
| `.github/workflows/code-review.yml` | PR-Agent 自动代码审查（OpenCode Go） | 可选，需要仓库 secret |
| `.github/dependabot.yml` | 每周更新 pip 依赖与 GitHub Actions | 建议 |

## 本地运行

```powershell
cd PinBridge-Agent

# 安装项目与开发工具（pdf extra 用于 datasheet 测试）
.\.venv\python.exe -m pip install -e ".[pdf,dev]"

# 与 CI 相同的检查
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe src
.\.venv\python.exe -W error -m unittest discover -s tests -v

# 构建与安装冒烟
.\.venv\python.exe -m build
.\.venv\Scripts\twine.exe check dist\*
```

## CI 作业

### Lint & type check

- `ruff check .`
- `mypy src`

### Test (Python 3.10–3.13)

- 4 个 Python 版本矩阵
- `coverage run -m unittest discover -s tests`
- 上传 `coverage.xml` artifact
- 当前不设覆盖率门槛，后续稳定后可加 `--fail-under`

### Build & install smoke test

- `python -m build` 构建 sdist + wheel
- `twine check` 校验元数据
- 在干净 venv 中安装 wheel
- 运行 `pinbridge --version` 和 `pinbridge doctor`

### CI Success

聚合检查，建议把它设为唯一 required status check。

## AI Code Review

使用 [PR-Agent](https://github.com/the-pr-agent/pr-agent)，模型为 OpenCode Go 的
`opencode_go/deepseek-v4.1-flash`。

### 配置 secret

仓库 **Settings → Secrets and variables → Actions → New repository secret**：

```text
OPENCODE_API_KEY=你的 OpenCode Go key
```

没有配置时 workflow 会跳过 AI review，不会让 CI 变红。

### 触发方式

- 同仓库分支的 PR：`pull_request` 自动触发
- fork PR：在 PR 评论里发 `/review`，由 owner / member / collaborator 触发
- 只允许可信成员触发，避免路人消耗 token

### 模型注意事项

PR-Agent 官方提醒：`deepseek-v4.1-flash` 在大 PR 上可能长时间 reasoning。
当前配置已加：

```text
CONFIG__REASONING_EFFORT=none
```

如果仍然超时，可以换成：

```text
CONFIG__MODEL=opencode_go/glm-5.3-flash
```

### 使用 OpenCode Zen

如果使用 OpenCode Zen，而不是 OpenCode Go，改为：

```yaml
env:
  OPENAI__API_BASE: "https://opencode.ai/zen/v1"
  OPENAI__KEY: ${{ secrets.OPENCODE_ZEN_API_KEY }}
  CONFIG__MODEL: "openai/<zen-model-id>"
```

## 分支保护建议

Owner 在 **Settings → Branches → Branch protection rules** 中建议开启：

- Require a pull request before merging
- Require status checks to pass
- 选择 `CI Success`
- Require conversation resolution
- Dismiss stale approvals

AI review 是建议项，不建议设为 required，因为它依赖 secret，且 fork PR 需要手动 `/review`。

## 成本与安全

- 公开仓库的标准 GitHub-hosted runner 免费
- 成本主要来自 OpenCode API token
- `OPENCODE_API_KEY` 只放在 GitHub Actions secret，不写入 workflow 或 `.pr_agent.toml`
- workflow 权限最小化：`contents: read` + `pull-requests: write` + `issues: write`
- `pull_request` 来自 fork 时默认没有 secret，所以走 `issue_comment` 的 `/review`
- 不要把 API base 放到 PR 可修改的仓库配置里，避免恶意 PR 改 endpoint 窃取 key
- Action 已 pin 到 `the-pr-agent/pr-agent@v0.51.0`；升级时请同步检查 release notes

## 故障排查

- **CI 在 fork PR 上不跑**：首次贡献需要 owner 在 Actions 页面点 “Approve and run”
- **AI review 没反应**：确认已配置 `OPENCODE_API_KEY`，并在 PR 评论 `/review`
- **AI review 超时**：把 `CONFIG__REASONING_EFFORT` 设为 `none`，或换 `glm-5.3-flash`
- **`pinbridge doctor` 在 CI 里全是 WARN**：正常，runner 上没有嘉立创 EDA 客户端；该步骤只验证命令可执行
