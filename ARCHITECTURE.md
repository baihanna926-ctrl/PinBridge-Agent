# PinBridge-Agent 系统架构设计

## 1. 设计原则：为什么采用「确定性引擎 + LLM Agent」混合架构？

直接将原始 `.eprj3` 工程文件丢给大模型存在三大缺陷：
1. **上下文爆炸**：中等复杂度原理图包含大量坐标、图元、样式冗余信息。
2. **引脚级幻觉**：大模型容易数错引脚号或混淆同名网络，在硬件审计场景下不可接受。
3. **难以复现与验证**：纯 Prompt 流程无法保证修改后的工程满足基础电气约束。

因此，PinBridge-Agent 将任务严格解耦为四层：

1. **接入与解析层（确定性）**：调用嘉立创 EDA CLI 或直接解析 `.eprj3`，剥离绘图坐标噪音，提取**零幻觉的 MCU 语义网表图（MCU-Centric Netlist Graph）**。
2. **知识库与硬规则层（确定性）**：内置 STM32 与 ESP32-S3 引脚复用矩阵、Strapping/BOOT/SWD 约束与常见总线规则（I2C/SPI/UART/USB/ADC），对明确错误实现 100% 确定性检出。
3. **Agent 推理与规划层（多模型支持）**：将压缩后的结构化拓扑 + 硬规则初筛结果交给 LLM，结合外设芯片语义完成复杂问题推理（如电平域兼容性、启动时序、改版影响分析），并生成结构化的修复计划（Fix Plan）。
4. **执行与双向同步层（闭环校验）**：
   - **硬件侧**：通过嘉立创 EDA CLI 执行修改/标注，并自动重新触发解析与复检（Self-Verification Loop）。
   - **软件侧**：基于确认无误的语义网表，确定性生成 STM32 / ESP-IDF 头文件与 Bring-up 自检代码，或针对 v1/v2 工程生成固件变更 Patch。

---

## 2. 核心数据流

```mermaid
sequenceDiagram
    participant U as 嵌入式工程师
    participant CLI as PinBridge CLI / MCP
    participant EDA as 嘉立创 EDA CLI / .eprj3
    participant ENG as 确定性解析与规则引擎
    participant LLM as 多模型推理 Agent
    participant FW as 固件生成器 (STM32/ESP-IDF)

    U->>CLI: 输入目标工程 (.eprj3)
    CLI->>EDA: 读取/导出工程网表与器件信息
    EDA-->>ENG: 原始工程数据
    ENG-->>ENG: 构建 MCU 语义网表 + 硬规则初筛
    ENG->>LLM: 结构化拓扑 + 疑似风险清单
    LLM-->>CLI: 深度审计报告 + 结构化修复计划 (Fix Plan)
    U->>CLI: 确认执行修复
    CLI->>EDA: 调用 EDA CLI 写回修改/标注
    EDA-->>ENG: 重新拉取修改后工程做二次复检
    ENG-->>FW: 校验通过的最终引脚映射表
    FW-->>U: 输出 board_pins.h + Bring-up 自检工程 / 改版 Patch
```

---

## 3. 模块规划

| 模块路径 | 职责说明 |
| :--- | :--- |
| `src/pinbridge/eda/` | 嘉立创 EDA CLI 调用封装、`.eprj3` 工程解包与网表语义提取 |
| `src/pinbridge/rules/` | STM32 / ESP32-S3 引脚属性知识库与确定性电气逻辑检查规则 |
| `src/pinbridge/agent/` | 多模型适配层（OpenAI 兼容接口）、审计 Prompt 编排与 Fix Plan 校验 |
| `src/pinbridge/codegen/` | STM32（`.ioc` / HAL）与 ESP32-S3（ESP-IDF）板级代码生成与 v1→v2 Diff |
| `src/pinbridge/mcp/` | 标准 MCP Server 封装，暴露 `parse / audit / fix / codegen / diff` 工具 |
