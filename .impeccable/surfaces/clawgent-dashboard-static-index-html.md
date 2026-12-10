---
version: 1
slug: "clawgent-dashboard-static-index-html"
primary_target: "clawgent/dashboard/static/index.html"
related_targets: []
---

# Surface Brief: 智研枢本地只读观测与双库治理台

- **Scope**: `clawgent/dashboard/static/index.html`（单页只读看板，覆盖「调研追踪」与「双库治理」双工作区）
- **Visitor Mode**: Operate
- **Audience & Job**: 工程研发人员与技术评审/面试官，用于排查 8 节点多智能体调研链路（DAG、多跳检索、证据溯源、熔断日志）并审校冷热双库卡片（工况边界、独立信源、双时态版本替代链与冲突熔断队列），确认后复制 CLI 命令执行人工治理。
- **Constraints**: 严格只读不改写业务库；单文件原生 HTML/CSS/JS；保留双工作区及全部 8 个子页签；离线/空库时自动回退并标明高保真工科示例数据；保持与 `tests/test_dashboard_dualkb.py` 兼容。
- **Chosen Direction**: 工程标准活页规范库（Engineering Standards Binder）
- **Memorable Moment**: 左侧深普鲁士工程蓝主导航轨定锚工作台秩序；双库工作区以「结构化工况边界刻度尺 + 双时态版本替代链」直观呈现读前硬过滤与标准换代，调研工作区以「可下钻 8 节点工序检核轨」直连 DAG 与事件流。

## Direction contract

- **THESIS:** 以国家工程标准活页规范库的精密档案秩序替代通用暗黑监控台和白纸红点极简套路，让每条调研结论与知识卡片都以标准号、工况适用区间、逐字引文和双时态版本链接受审校。
- **OWN-WORLD:** 三层冷调工程纸墨体系——深普鲁士蓝主导航轨（`#162e4d` 配冰蓝激活线 `#7cb3f5` 与同色系浅字 `#c8daf0`）、工程图浅灰索引栏（`#eef2f6`）、微冷纸面主档案区（`#fafbfd`），铜铬警示橙（`#b84a1b`）专用于冲突熔断与失败拦截，规范绿（`#16653e`）标示已晋升黄金卡与闭环；全套自绘线性 SVG 图标、等宽编号与三线规范表，零卡片嵌套、零伪实时动画、零侧边圆角彩条。
- **STORY:** 访问者在首屏即看懂智研枢的双闭环（多智能体可控调研 + 冷热双库防污染沉淀），能立刻定位异常节点或冲突卡片、核验结构化工况边界与逐字原文摘录，并一键复制精准的只读治理 CLI 命令。
- **FIRST VIEWPORT:** 桌面端采用三段结构——最左侧 `72px` 深普鲁士蓝主功能导轨（品牌标识 + 「调研追踪 / 双库治理」切换 + 同步按钮），中间 `312px` 工程灰索引栏（搜索框 + 底线状态筛选 + 会话/卡片列表），右侧主档案区自上而下为平衡排版的 `24px` 标题与元数据条、6 列紧凑指标带、标志性「8 节点工序检核轨」（调研态）或「工况边界刻度尺与版本替代链」（双库态），首屏主动作即工作区切换、节点下钻与「复制治理命令」按钮。
- **FORM:** Grounded candidate #1 (`工程标准活页规范库`, IMPECCABLE’S PICK), `seed:3c0688556eac3aec`（code-led，降级抽选无 challengers）。
- **FINISH:** unreviewed and undocumented is unfinished; this build ends with the finish review, the verdict, DESIGN.md, and every shipping raster carrying its provenance
