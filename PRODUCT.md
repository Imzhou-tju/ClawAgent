# Product

<!-- impeccable:product-schema 1 -->

## Platform

web

## Users

1. **Primary users**: 工程研发人员与技术评审/面试官。
2. **Situation & job**:
   - **日常研发与治理场景**：在桌面浏览器中排查一次多智能体科研/工科调研链路（8 节点 LangGraph 流水线、并行 DAG 拓扑、多跳检索、证据溯源、重试/降级/熔断日志），并审校冷热双库中的原子知识卡片、工况适用边界、双时态版本替代关系与冲突熔断队列。
   - **技术评审与项目演示场景**：在面试或方案评审中，需要在首屏清晰展示“多智能体可控调研 + 证据溯源 + 冷热双库治理”的完整工程闭环，证明结论有出处、有工况边界、有防污染护栏。

## Product Purpose

智研枢（KnowBase-Agent）本地只读可观测与知识治理看板。它把后台 JSONL 审计日志（增量索引至 SQLite）与冷热双库元数据（Golden KB / Staging KB）转化为可查、可验、可审计的工作台，让研发者与评审者无需翻原始日志或数据库表即可完成链路诊断、引文溯源与人工晋升/冲突裁决前置核对。

## Positioning

不同于通用聊天机器人日志面板或泛用 APM 监控台，本工作台围绕**领域知识可控沉淀**构建双重视角：
- **调研追踪视角**：把 8 节点确定性调度（`planner → scheduler ⇄ researcher → aggregator → review → repair → judge → compiler`）的 DAG 并发、局部修复重开与多跳盲区探测可视化；
- **双库治理视角**：显式呈现冷热库隔离（Golden 只读 / Staging 动态池）、结构化工况边界硬过滤（温度/压力/浓度/标准号归一化区间）、独立信源指纹聚簇、双时态版本替代链（`SUPERSEDED`）与冲突熔断队列，并通过生成只读 CLI 治理命令保持写路径单一可控。

## Operating Context

- **Runtime**: 本地单进程只读 HTTP 服务（`python -m entry.dashboard --host 127.0.0.1 --port 8765`），单页静态前端 [index.html](clawgent/dashboard/static/index.html) 零构建工具链直出。
- **Data endpoints**: `/api/refresh`、`/api/runs`、`/api/runs/<id>`、`/api/dualkb/overview`。
- **Human governance ritual**: 看板本身严格只读，审核员在界面核对卡片结论、结构化工况边界与逐字引文后，一键复制对应 CLI 命令（`python scripts/dual_kb_governance.py promote ...` / `resolve ...`）在终端执行写操作。

## Capabilities and Constraints

- **严格只读红线**：前端与 Dashboard 服务不修改 Research State，不直接写业务 SQLite。
- **双工作区结构**：固定保留「调研追踪」与「双库治理」两个顶级工作区；调研追踪包含 5 个详情页签（任务拓扑 / 瀑布时间线 / 检索迭代 / 证据溯源 / 事件流），双库治理包含 3 个详情页签（卡片详情与溯源 / 冲突裁决队列 / Golden 术语别名）。
- **离线与空库可用性**：当后端不可达或双库尚无真实卡片时，自动回退内置的高保真工科与多智能体基准示例数据（如 316L 点蚀工况卡、GB/T 150.3-2024 替代 2011 版本链、Q345R 冲突熔断卡、钻石拓扑演示 Run），并在界面明确标注示例态，保障评审演示与空库引导始终可用。
- **技术栈约束**：原生 HTML / CSS / ES6 JavaScript 单文件交付（无前端构建打包器），保持与 `tests/test_dashboard_dualkb.py` 集成测试及 `DashboardServer` 兼容。

## Brand Commitments

- **产品名称**：智研枢 · KnowBase-Agent（简体中文为主，工程术语、标准号与节点名保留精准英文/规范代码）。

## Evidence on Hand

- 实时后端服务与只读 API：`clawgent/dashboard/server.py`
- 现有前端实现：`clawgent/dashboard/static/index.html`
- 双库核心数据模型与治理逻辑：`clawgent/core/dualkb/`（`boundary.py`、`cards.py`、`store.py`、`writeback.py`、`source_dedup.py`）
- 30 条工科对抗评测集：`tests/eval/domain_adversarial_golden.json`
- 集成测试：`tests/test_dashboard_dualkb.py`

## Product Principles

1. **证据优先于修饰**：任何结论、状态、耗时与指标都必须直接回溯到事件、引文、标准号或归一化边界，不虚构实时感或营销文案。
2. **异常即焦点**：正常通过的节点和卡片保持克制，失败、重开、冲突熔断与越界拦截在视觉扫描路径中第一时间浮现。
3. **一次扫视完成判断**：在研发排障与面试演示双场景下，首屏同时承载全局健康度、链路/卡片导航与核心结构视图，减少无谓跳转。
4. **只读边界清晰可操作**：绝不伪造可写表单，把“核对证据 → 复制精确 CLI 治理命令”做成顺手的最后一步。

