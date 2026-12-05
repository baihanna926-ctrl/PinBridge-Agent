# PinBridge-Agent 系统架构设计

## 1. 核心设计理念：攻克「全品类广度 × 三端硬件重构 × 固件编译在环」

传统 AI 硬件辅助工具普遍受限于两大瓶颈：一是仅停留在**只读文字问答**，无法对真实 EDA 工程执行可验证的原理图/PCB/BOM 联动修改；二是依赖写死的少数芯片规则，无法泛化到海量新型号芯片与非 Pin-to-Pin 跨平台替代场景。

**PinBridge-Agent** 采用 **五层混合智能闭环架构**，将大模型的跨文档语义理解能力与确定性运筹约束求解器、EDA 原生 DRC 引擎、交叉编译工具链深度耦合：

1. **工程全息图谱层（确定性解析）**：直接解析 `.eprj3` 文件夹工程（`.esch2` 多页原理图、`.epcb2` 版图焊盘坐标与导出网表），构建零幻觉的全板网络拓扑与空间扇出方位图谱。
2. **动态手册知识抽取层（全品类扩展底座）**：自动提取任意 MCU、电源芯片与外围器件 Datasheet PDF 及立创商城规格书中的引脚复用矩阵（Pinmux）、绝对耐压、`VIH/VIL` 门限、封装热阻 $\theta_{JA}$ 及典型外围公式，打破单一芯片型号限制。
3. **定量裕量核算与约束求解层（CP-SAT / Z3 精确求解）**：
   - 定量计算全板各级电源负载电流、LDO/开关管热耗散温升、跨电压域信号裕量与时序约束；
   - 针对非 Pin-to-Pin 换主控或改版扩通道需求，将外设功能复用、时钟/DMA/中断互斥及原 PCB 走线扇出方位建模为约束满足与优化问题（CSP/COP），毫秒级求得零冲突且 PCB 飞线交叉最少的引脚重映射方案，并自动重算分压/滤波/晶振匹配阻容。
4. **多模型推理规划与 ECO 层**：基于结构化求解结果生成完整的电路修复/迁移方案与工程变更单（ECO），支持横向切换多家厂商大模型对比验证。
5. **三端联动执行与软硬双闭环验证层**：
   - **硬件侧闭环**：前置创建 `.eprj3` 事务快照，通过 `lceda-pro` CLI（`open` / `invoke`）执行器件替换、原理图重连、PCB 变更导入与局部自动布线优化、立创现货 BOM 导出，并调用 `sch_Drc` + `pcb_Drc` 完成双端规则清零复检（异常自动无损回滚）。
   - **固件侧闭环（Compile-in-the-Loop）**：结合新网表与芯片手册生成/迁移时钟树、DMA/中断与外设驱动，自动调用本地交叉编译器（`arm-none-eabi-gcc` / `riscv-none-embed-gcc` / `idf.py`）编译验证，捕获编译器诊断反馈自动修正直至零错误产出可烧录固件。

---

## 2. 全链路闭环时序图

```mermaid
sequenceDiagram
    participant U as 硬件/嵌入式工程师
    participant PB as PinBridge-Agent
    participant DS as Datasheet 抽取 & 约束求解器
    participant EDA as 嘉立创 lceda-pro (.eprj3)
    participant GCC as 交叉编译工具链 (GCC/ESP-IDF)

    U->>PB: 输入 .eprj3 工程 + 手册 / 换主控或改版需求
    PB->>EDA: 解析 .esch2/.epcb2 拓扑与空间方位 + 建立事务快照
    PB->>DS: 抽取目标芯片 Pinmux/热电极限 + 核算裕量 & 求解引脚重映射/阻容重算
    DS-->>PB: 零冲突重映射方案 + 定量裕量报告 + ECO 草案
    PB->>EDA: lceda-pro invoke 替换器件/重连原理图/导入PCB局部重布/导出BOM
    EDA-->>PB: 执行 sch_Drc & pcb_Drc 双端复检 (失败则自动回滚或局部调优)
    PB->>GCC: 生成/跨平台迁移 BSP、时钟树与外设驱动并触发真实交叉编译
    GCC-->>PB: 编译诊断反馈闭环修复 -> 0 Error 产出 .elf/.bin 固件
    PB-->>U: 交付三端更新后的 .eprj3 + ECO 变更单 + 裕量报告 + 可烧录固件
```

---

## 3. 核心模块划分

| 模块路径 | 职责说明 |
| :--- | :--- |
| `src/pinbridge/eda/` | `.eprj3`（`.esch2` / `.epcb2` / `.net`）解析、`lceda-pro` 会话控制、三端写回与事务快照回滚 |
| `src/pinbridge/datasheet/` | 任意芯片 Datasheet PDF 表格/文本解析，结构化抽取引脚复用矩阵、电气极限与热阻参数 |
| `src/pinbridge/solver/` | 基于约束求解的非 Pin-to-Pin 主控引脚重映射优化器（兼顾外设复用与 PCB 扇出方位）及外围阻容重算 |
| `src/pinbridge/rules/` | 跨手册全板电源树功率/时序、热降额裕量、跨压电平兼容性与总线协议定量核算引擎 |
| `src/pinbridge/agent/` | 多厂商大模型适配层、跨器件深度推理、ECO 工程变更单生成与多模型评测统计 |
| `src/pinbridge/codegen/` | 手册驱动的跨平台 BSP/时钟树/驱动生成、改版 Diff 同步与 GCC/ESP-IDF 编译在环验证器 |
| `src/pinbridge/mcp/` | 带 Dry-Run 预览与回滚护栏的标准 MCP Server 封装 |
