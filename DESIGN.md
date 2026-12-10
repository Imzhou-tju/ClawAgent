---
name: "智研枢 · KnowBase-Agent"
description: "工程标准活页规范库视觉体系：三层冷调纸墨、深普鲁士蓝主导航轨、自托管 Barlow / JetBrains Mono 字体与精密工程三线表"
colors:
  prussian-rail: "#162e4d"
  prussian-rail-hover: "#1e3c63"
  prussian-rail-active: "#244875"
  prussian-rail-border: "#274870"
  ice-blue-indicator: "#7cb3f5"
  blueprint-brand: "#1b467a"
  blueprint-brand-hover: "#13355e"
  blueprint-brand-ink: "#14365e"
  blueprint-brand-wash: "#e8f0fa"
  cli-action-bg: "#234673"
  cli-action-hover: "#2d5991"
  standards-ok: "#16653e"
  standards-ok-wash: "#eaf5ef"
  standards-ok-border: "#a7d7bd"
  copper-alert: "#b84a1b"
  copper-alert-wash: "#fdf2ed"
  copper-alert-border: "#eab9a4"
  amber-warn: "#8a5600"
  amber-warn-wash: "#fbf5e6"
  amber-warn-border: "#e5ca8b"
  paper-surface: "#fafbfd"
  paper-pure: "#ffffff"
  paper-subtle: "#f2f5f9"
  drafting-index-bg: "#eef2f6"
  drafting-index-hover: "#e4ebf2"
  rail-ink-muted: "#c2d6ee"
  terminal-code-bg: "#152538"
  terminal-code-ink: "#e8f0fa"
  ink-primary: "#132030"
  ink-secondary: "#33465c"
  ink-muted: "#506276"
  muted-tag-ink: "#4a5b6e"
  rule-default: "#d4dde8"
  rule-soft: "#e2e8f0"
  muted-border: "#cbd5e1"
  control-border: "#bac8d8"
typography:
  display:
    fontFamily: "Barlow, Noto Sans SC, Source Han Sans SC, Microsoft YaHei UI, sans-serif"
    fontSize: "26px"
    fontWeight: 700
    lineHeight: 1.28
    letterSpacing: "-0.015em"
    fontVariation: '"wdth" 95'
  kpi:
    fontFamily: "Barlow, Noto Sans SC, Source Han Sans SC, Microsoft YaHei UI, sans-serif"
    fontSize: "24px"
    fontWeight: 700
    lineHeight: 1.15
    fontFeature: '"tnum" 1'
    fontVariation: '"wdth" 92'
  headline:
    fontFamily: "Barlow, Noto Sans SC, Source Han Sans SC, Microsoft YaHei UI, Segoe UI, system-ui, sans-serif"
    fontSize: "16px"
    fontWeight: 700
    lineHeight: 1.35
  title:
    fontFamily: "Barlow, Noto Sans SC, Source Han Sans SC, Microsoft YaHei UI, Segoe UI, system-ui, sans-serif"
    fontSize: "15px"
    fontWeight: 700
    lineHeight: 1.4
  body:
    fontFamily: "Barlow, Noto Sans SC, Source Han Sans SC, Microsoft YaHei UI, Segoe UI, system-ui, sans-serif"
    fontSize: "14px"
    fontWeight: 400
    lineHeight: 1.55
  body-sm:
    fontFamily: "Barlow, Noto Sans SC, Source Han Sans SC, Microsoft YaHei UI, Segoe UI, system-ui, sans-serif"
    fontSize: "13px"
    fontWeight: 400
    lineHeight: 1.5
  label:
    fontFamily: "Barlow, Noto Sans SC, Source Han Sans SC, Microsoft YaHei UI, Segoe UI, system-ui, sans-serif"
    fontSize: "12px"
    fontWeight: 600
    lineHeight: 1.35
  mono:
    fontFamily: "JetBrains Mono, Cascadia Mono, Consolas, ui-monospace, monospace"
    fontSize: "12px"
    fontWeight: 400
    lineHeight: 1.45
rounded:
  none: "0px"
  xs: "1px"
  sm: "2px"
spacing:
  xs: "4px"
  sm: "8px"
  md: "12px"
  lg: "16px"
  xl: "20px"
  2xl: "26px"
  pane-x: "28px"
  rail-w: "76px"
  index-w: "320px"
components:
  button-cli-primary:
    backgroundColor: "{colors.cli-action-bg}"
    textColor: "{colors.paper-pure}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "30px"
  button-cli-primary-hover:
    backgroundColor: "{colors.cli-action-hover}"
  button-secondary:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "0 12px"
    height: "32px"
  button-secondary-hover:
    backgroundColor: "{colors.paper-subtle}"
    textColor: "{colors.blueprint-brand}"
  button-compact:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "0 9px"
    height: "26px"
  rail-nav-item:
    backgroundColor: "{colors.prussian-rail}"
    textColor: "{colors.rail-ink-muted}"
    typography: "{typography.label}"
    padding: "12px 6px"
  rail-nav-item-active:
    backgroundColor: "{colors.prussian-rail-active}"
    textColor: "{colors.paper-pure}"
  input-search:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "0 10px 0 32px"
    height: "34px"
  input-control:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.sm}"
    padding: "0 10px"
    height: "32px"
  badge-ok:
    backgroundColor: "{colors.standards-ok-wash}"
    textColor: "{colors.standards-ok}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "2px 7px"
  badge-run:
    backgroundColor: "{colors.blueprint-brand-wash}"
    textColor: "{colors.blueprint-brand-ink}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "2px 7px"
  badge-warn:
    backgroundColor: "{colors.amber-warn-wash}"
    textColor: "{colors.amber-warn}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "2px 7px"
  badge-err:
    backgroundColor: "{colors.copper-alert-wash}"
    textColor: "{colors.copper-alert}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "2px 7px"
  badge-idle:
    backgroundColor: "{colors.drafting-index-bg}"
    textColor: "{colors.muted-tag-ink}"
    typography: "{typography.label}"
    rounded: "{rounded.sm}"
    padding: "2px 7px"
  tab-item:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-muted}"
    typography: "{typography.body}"
    padding: "12px 14px 10px"
  tab-item-active:
    textColor: "{colors.blueprint-brand}"
  index-item:
    backgroundColor: "{colors.drafting-index-bg}"
    textColor: "{colors.ink-primary}"
    padding: "12px 16px 12px 13px"
  index-item-active:
    backgroundColor: "{colors.paper-pure}"
  cli-strip:
    backgroundColor: "{colors.terminal-code-bg}"
    textColor: "{colors.terminal-code-ink}"
    typography: "{typography.mono}"
    rounded: "{rounded.sm}"
    padding: "9px 12px 9px 14px"
  spec-table:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.none}"
    padding: "11px 12px"
  pipeline-node:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-primary}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.none}"
    padding: "10px 10px 12px"
  boundary-gauge:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-muted}"
    typography: "{typography.mono}"
    rounded: "{rounded.none}"
    height: "18px"
  version-chain:
    backgroundColor: "{colors.paper-pure}"
    textColor: "{colors.ink-secondary}"
    typography: "{typography.body-sm}"
    rounded: "{rounded.none}"
    padding: "12px 16px"
---

# Design System: 智研枢 · KnowBase-Agent

## Overview

**Creative North Star: "工程标准活页规范库（Engineering Standards Binder）"**

本视觉系统以国家工程标准活页规范库的精密档案秩序作为全局隐喻，服务于「智研枢 · KnowBase-Agent」本地只读多智能体观测与冷热双库知识治理工作台。整体采用高信息密度、零装饰冗余的三层冷调纸墨体系：左侧以全高贯通的深普鲁士工程蓝主导航轨定锚工作台秩序，中段以工程图浅灰索引栏承载高速筛选与目录定位，右侧微冷纸面主档案区则通过国家标准三线表、8 节点连续工序检核轨、双时态版本替代链与结构化工况边界标尺，让每一条调研结论和知识卡片都能以标准号、适用区间与逐字原文摘录接受审校。

本系统明确拒绝暗黑霓虹监控台、圆角卡片套卡片、伪实时呼吸脉冲动画与漂浮阴影等通用后台套路，所有视觉重量全部让渡给真实审计数据、异常拦截信号与只读治理动作。系统以原生单文件 HTML/CSS/JS 直出并由本地服务只读托管 SIL OFL 1.1 字体文件（`Barlow` 与 `JetBrains Mono`），依靠精确的 1px/2px 结构线、等宽工程编号、清晰数值排版与自绘线性 SVG 图标，在研发排障与技术评审双场景下实现“一次扫视完成判断，核验后一键复制精确 CLI 治理命令”。

**Key Characteristics:**
- 三层冷调纸墨空间分工：深普鲁士工程蓝主导航轨、工程图浅灰索引栏、微冷工程纸面主档案区全高贯通，彻底消除长页留白与卡片套嵌。
- 异常即焦点的克制语义色谱：正常状态沉静于冷蓝灰体系，铜铬警示橙仅在冲突熔断、任务失败与定点硬限位时亮起，规范绿专用于已晋升黄金卡与闭环达标。
- 精密印刷与度量秩序：自托管 OFL 字体 `Barlow`（600/700）与 `JetBrains Mono`（400/600）衔接中文清晰黑体栈（`Noto Sans SC` / `Source Han Sans SC`），所有计量指标、时间戳与表格计数强制启用等宽数字对齐。
- 零阴影结构线层次：全站不设 `box-shadow`，依靠色层落差、1px 结构细线与 2px 深普鲁士强横线建立国家标准规范册式的视觉纵深。
- 全套自绘线性工程图标与三大领域标志组件：8 节点连续流向工序检核轨、9 档微刻度工况边界硬过滤标尺与双时态版本替代链，并辅以首屏深蓝黑只读 CLI 治理条。

## Colors

以冷调普鲁士工程蓝与微冷工程图纸面为基底，语义状态色全部满足 WCAG AA（>= 4.5:1）文本对比度，通过低饱和浅洗底与高对比墨色实现长时间审校无疲劳。

### Primary
- **深普鲁士工程蓝 · 导轨底** (`#162e4d`): 左侧全高主导航轨背景与三线表上下 2px 强横线、检查器顶边强线的锚定色，奠定厚重的标准规范活页册书脊感。
- **普鲁士蓝悬停态** (`#1e3c63`): 主导航轨按钮与同步按钮的悬停底色。
- **普鲁士蓝选中态** (`#244875`): 主导航轨当前激活工作区的块面底色。
- **普鲁士导轨结构线** (`#274870`): 主导航轨右侧边界、品牌与页脚分隔线以及同步按钮描边。
- **冰蓝标尺指示线** (`#7cb3f5`): 仅用于深蓝主导航轨内当前项左侧 `3px` 激活标尺线、品牌方框描边、同步按钮悬停描边及深底键盘焦点环。
- **蓝图交互主蓝** (`#1b467a`): 浅色档案区内的主交互色，用于标准页签激活底线、索引选中项左侧 `3px` 标尺线、超链接、输入控件聚焦描边、工况标尺安全区间填充以及全局键盘焦点环。
- **蓝图主蓝加深态** (`#13355e`): 主交互蓝的深色按压/悬停备选令牌。
- **蓝图深墨文字** (`#14365e`): 浅蓝洗底上的高对比度文字色，用于运行中徽章、反馈回环标签、领域标签芯片与标尺中心读数。
- **蓝图浅洗底** (`#e8f0fa`): 主蓝的极浅底色，用于运行中状态徽章、进行中工序节点、领域标签芯片、反馈回环胶囊与按钮按下态。
- **深蓝 CLI 主动作底** (`#234673`): 专用于首屏深色 CLI 治理条右侧「复制治理命令」主动作按钮背景（悬停加深提亮至 `#2d5991`）。

### Secondary
- **规范绿** (`#16653e`): 标示已晋升黄金卡（`PROMOTED`）、任务闭环（`COMPLETED`）、核验通过（`VERIFIED`）、标准号徽章及双时态当前生效版本；配套浅洗底 `#eaf5ef` 与描边 `#a7d7bd`。
- **铜铬警示橙** (`#b84a1b`): 系统最高优先级警示色，专用于冲突熔断（`CONFLICT_PENDING`）、任务/节点失败（`FAILED`）、无支撑/冲突声明、异常事件整行高亮及工况定点限位界桩；配套浅洗底 `#fdf2ed` 与描边 `#eab9a4`。
- **工程琥珀黄** (`#8a5600`): 标示任务重开（`REOPENED`）、部分支撑、降级重试警告以及离线/空库回退的基准示例模式提示；配套浅洗底 `#fbf5e6` 与描边 `#e5ca8b`。

### Neutral
- **微冷工程纸面** (`#fafbfd`): 主档案工作区全局画布底色，比纯白略降眩光以承载长时阅读。
- **纯白档案面** (`#ffffff`): 顶部工作区状态栏、主档案页头、标准页签栏、三线规范表、DAG 画布、工序轨与选中索引项底色，同时作为深蓝主导航轨的主文字色。
- **工程浅灰洗底** (`#f2f5f9`): 6 列计量指标带底色、三线表表头底色、空闲工序节点底色与骨架屏条底色。
- **工程图浅灰索引底** (`#eef2f6`): 左侧全高索引栏底色及中性/已归档状态标签底色（悬停加深至 `#e4ebf2`）。
- **导轨次级冰灰字** (`#c2d6ee`): 深普鲁士蓝主导航轨内的未选中项文字、图标与只读标识文字色。
- **终端代码深蓝黑** (`#152538`): 首屏只读 CLI 治理条背景，配套高对比浅蓝白等宽字 `#e8f0fa`，直观区隔“界面只读核验”与“终端写操作入口”。
- **主墨色** (`#132030`): 全站标题、正文、KPI 数值与规范表主要内容文字色。
- **次墨色** (`#33465c`): 节点名称、事件摘要、分组标头与时间轴节点名文字色。
- **辅助墨色** (`#506276`): 元数据键名、时间戳、指标副注、输入框占位符与次级说明色。
- **中性归档标签墨** (`#4a5b6e`): `SUPERSEDED`、`EXPIRED`、`PENDING`、`SKIPPED` 等中性归档状态标签文字色，配套描边 `#cbd5e1`。
- **标准结构细线** (`#d4dde8`): 主栏与索引栏分界、指标单元格竖线、工序轨与卡片框默认 `1px` 分隔线。
- **表内柔和细线** (`#e2e8f0`): 规范表数据行底线、键值对分隔线与计量条未填充轨底色。
- **控件描边灰蓝** (`#bac8d8`): 标准按钮、文本筛选输入框与下拉选择器的静息边框色。

### Named Rules
**The Anomaly-Only Heat Rule.** 铜铬警示橙（`#b84a1b`）与琥珀警告黄（`#8a5600`）只允许承载真实的熔断、失败、重开、越界或示例态提示；常规按钮、导航激活与装饰元素严禁借用暖色，确保界面中每一处暖色都意味着需要人工关注或已触发护栏。

**The Three-Layer Cold Ink Rule.** 宏观空间严格锁定深普鲁士蓝导轨（`#162e4d`）→ 工程图浅灰索引（`#eef2f6`）→ 微冷工程纸面（`#fafbfd` / `#ffffff`）三级递进，不得在主档案区内大面积反黑，仅允许在只读 CLI 命令条（`#152538`）使用深色终端面。

## Typography

**Display Font:** `"Barlow"`（本地自托管 SIL OFL 1.1 WOFF2：`/fonts/barlow-latin-600-normal.woff2`、`/fonts/barlow-latin-700-normal.woff2`，中文衔接 `"Noto Sans SC"`、`"Source Han Sans SC"`、`"Microsoft YaHei UI"`, `sans-serif`）
**Body Font:** `"Barlow"` + `"Noto Sans SC"`（拉丁数字与标识优先 `Barlow`，中文顺接 `"Noto Sans SC"`、`"Source Han Sans SC"`、`"Microsoft YaHei UI"`, `"Segoe UI"`, `system-ui`, `sans-serif`）
**Label/Mono Font:** `"JetBrains Mono"`（本地自托管 SIL OFL 1.1 WOFF2：`/fonts/jetbrains-mono-latin-400-normal.woff2`、`/fonts/jetbrains-mono-latin-600-normal.woff2`，回退 `"Cascadia Mono"`, `"Consolas"`, `ui-monospace`, `monospace`）

**Character:** 低对比度几何工业无衬线 `Barlow` 赋予档案主标题与 6 列计量指标冷峻精确的铭牌与标尺感，中文黑体（`Noto Sans SC` / `Source Han Sans SC`）保障高密度技术条文清晰利落，自托管 `JetBrains Mono` 将 Run/Card ID、标准号、物理量键名与 CLI 命令与自然语言彻底分野，且全部离线零外链直出。

### Hierarchy
- **Display** (`700`, `26px`, `1.28`, 字距 `-0.015em`, `font-variation-settings: "wdth" 95`): 档案页头 `<h1>` 主标题，启用 `text-wrap: balance` 且桌面端限制行宽 `max-width: 58ch`（移动端 `<=820px` 收敛至 `20px`）。
- **KPI** (`700`, `24px`, `1.15`, `tabular-nums`, `font-variation-settings: "wdth" 92`): 6 列计量指标带核心大数，紧跟 `12px` 单位后缀（移动端 `<=820px` 收敛至 `19px`）。
- **Headline** (`700`, `16px`, `1.35`): 主档案区各功能分节 `<h2>` 标题及空态标题。
- **Title** (`700`, `15px`, `1.4`): DAG 检查器标题、多跳检索轮次标题；同字号 `15px` 常规体（`400`, 行高 `1.66`, `max-width: 74ch`, `text-wrap: pretty`）用于双库「原子工程结论」正文以突出结论权威性。
- **Body** (`400`, `14px`, `1.55`): 全局正文、工作区子栏标题（`700`）、索引项研究主题（选中态 `600`，2 行省略）与标准页签标签。
- **Body Small** (`400`, `13px`, `1.5`): 三线工程规范表单元格、表头（`600`）、标准按钮与输入控件、档案元数据行及首屏 CLI 命令文本。
- **Label** (`600`, `12px`, `1.35`): 状态徽章、计量指标标签与副注、筛选页签、导轨标签、分节副说明与页脚只读标识。
- **Mono** (`400`, `12px`, `1.45`): Run ID、Card ID、事件类型、物理量 `metric_key`、时间戳、计数胶囊与反馈回环标识（正文代码内联与 CLI 治理条提升至 `13px`）。

### Named Rules
**The Tabular Measurement Rule.** 所有指标数值、耗时、百分比、任务进度、行号与时间戳必须启用等宽数字（`font-variant-numeric: tabular-nums`），避免列对齐抖动或动态刷新时的横向位移。

**The Readable Measure Rule.** 档案主标题限定 `58ch`、原子结论段落限定 `74ch`、多跳检索说明限定 `68ch`、表格原文摘录列限定 `66ch` 并搭配 `text-wrap: pretty`，防止宽屏桌面下长行失读。

## Layout

全站采用**严格三段全高贯通网格**，外层容器撑满整页视口高度（`min-height: 100vh`），杜绝长页面滚动时侧栏截断或左下角露白：

- **一级外壳（App Shell）**：桌面端为 `grid-template-columns: 76px minmax(0, 1fr)`。左侧深普鲁士蓝主导航轨外层自然延展全页高度，内层 `position: sticky; top: 0; height: 100vh` 保持品牌标识、双工作区切换与底部同步按钮常驻可达。
- **二级双栏（Split Layout）**：右侧工作区在 `46px` 顶栏（`.subbar`）之下切分为 `grid-template-columns: 320px minmax(0, 1fr)` 且 `align-items: stretch`。左侧工程灰索引栏内层 `position: sticky; top: 0; height: calc(100vh - 46px)` 独立垂直滚动列表，顶部固定标题、搜索框与底线状态筛选条。
- **主档案流与节奏**：主档案区统一使用 `28px` 水平内边距（`--pane-x`，移动端 `<=820px` 收缩至 `14px`），自上而下依次排布：档案页头（含双库首屏 CLI 治理条）→ 6 列等宽计量指标带 → 8 节点工序检核轨（调研工作区）→ 标准底线页签栏 → 主内容区（`padding: 22px 28px 36px`，分节间距 `26px`，分节标题下距 `11px`）。
- **四级响应式降级**：
  - `<= 1280px`：8 节点工序轨由 `8×1` 折为 `4×2` 网格（隐藏第 4 节点跨行箭头，且每行首格左内边距复位至 `10px`），6 列指标带折为 `3×2`。
  - `<= 1024px`：双栏转为单列纵向排布，主档案区优先置顶（`order: 1`），索引栏退居下方（`order: 2`），取消粘性定位并将列表限高 `360px`，顶部以 `2px solid #162e4d` 强横线区隔。
  - `<= 820px`：左侧 `76px` 深蓝导轨转为顶部横向粘性导航栏（激活指示线同步由左 `3px` 转为底 `3px`），指标带严格收束为 `2` 列防止副注截断，工序轨隐藏英文角色与连接箭头并将全部节点内边距统一收束为 `8px 7px 10px`，CLI 治理条纵向堆叠换行。
  - `<= 640px`（脚本自适应）：DAG 工程结构框图自动由横向分层切换为纵向分层排布（画布宽度 `>=336px`），彻底避免窄屏节点横向裁切。

### Named Rules
**The Full-Height Spine Rule.** 左侧主导轨与工程灰索引栏的外层网格容器必须始终随整页高度拉伸，仅在内部粘性子层执行 `sticky` 定位，任何长内容页面均不得出现侧栏半途中断或露白。

## Elevation & Depth

本系统采用**纯平面零阴影体系（Zero-Shadow Structural Flatness）**。全站样式表不包含任何 `box-shadow` 或模糊浮层效果；空间层级完全通过三层冷调表面色阶（`#162e4d` / `#eef2f6` / `#fafbfd` → `#ffffff`）、高对比语义洗底以及精确分级的结构边界线来传达：

- **一级锚定边界（`2px solid #162e4d`）**：三线规范表顶线与底线、瀑布时间线顶底线、DAG 检查器顶边线及窄屏索引分隔线；双库版本替代链与原子结论框分别使用 `2px solid #16653e` 与 `2px solid #1b467a` 顶边线标示语义主次。
- **二级容器结构线（`1px solid #d4dde8`）**：栏间竖线、指标格分隔、工序轨外框、版本链与结论框三侧边线。
- **三级行内细线（`1px solid #e2e8f0`）**：表格数据行分隔、键值对内部隔线与计量条轨道底线。
- **焦点与状态凸显**：键盘焦点统一采用 `2px solid #1b467a`（`outline-offset: 2px`；深蓝主导轨内为 `2px solid #7cb3f5`，`outline-offset: -2px`），不借阴影模拟聚焦。

### Named Rules
**The Zero-Shadow Rule.** 任何面板、表格、按钮、索引条目或检查器均禁止添加 `box-shadow` 或毛玻璃滤镜；需要提升视觉层级时，一律使用表面色阶切换（`#fafbfd` → `#ffffff`）或 `2px` 顶部结构强线。

## Shapes

整体形态遵循**精密工程图纸的直切几何语言**，以锐利直角建立严谨的表格与刻度秩序，仅对可交互与徽章类小型组件施加极克制的微切角：

- **纯直角（`0px`）**：三线规范表、8 节点工序轨外框、工况边界标尺轨、双时态版本替代链外框、原子结论框、DAG 画布与检查器、瀑布时间线、滚动条滑块。
- **微切角（`2px`，`--radius`）**：全部按钮、文本输入框、下拉框、语义状态徽章、领域/模式/回环芯片、导轨品牌方框、多跳序号方框、首屏 CLI 治理条及 DAG 节点框（SVG `rx="2"`）。
- **微点色块（`1px`）**：事件流中 `8px × 8px` 节点归属色块（`.node-swatch`）。
- **线性图标规范**：全站图标均为内联自绘线性 SVG（`fill: none`，`stroke: currentColor`，`stroke-width: 1.7`，圆角线帽与连接），固定 `13px`（`ico-sm`）、`16px`（`ico`）、`19px`（`ico-lg`）三档尺寸，彻底杜绝 emoji 或字体字形图标。

### Named Rules
**The 2px Micro-Chamfer Ceiling Rule.** 系统中任何常规元素的圆角不得超过 `2px`（仅状态点圆、放大镜与图标几何圆弧例外），全面禁用药丸形（`999px`）胶囊标签与大圆角卡片。

## Components

组件气质追求**图纸仪器般的克制、干脆与即时反馈**：所有过渡锁定 `cubic-bezier(0.16, 1, 0.3, 1)`（`140ms–160ms`），并完整响应 `prefers-reduced-motion: reduce`（降级至 `0.01ms`）。

### Buttons
干脆的 2px 微切角矩形触发器，明确区分只读导航操作与终端写路径复制动作。
- **Shape:** 微切角矩形（`2px` 圆角），内置线性 SVG 图标与文本 `6px` 间距，单行不换行。
- **Primary（深底 CLI 主动作）:** 专用于首屏深色 CLI 治理条右侧「复制治理命令」：深蓝背景（`#234673`）、`1px` 蓝灰边框（`#4c739e`）、纯白半粗体字（`#ffffff`, `13px`, `600`），高 `30px`，左右内边距 `12px`。点击后反馈“已复制”并在 `1400ms` 后复位。
- **Hover / Focus:** 主按钮悬停提亮至 `#2d5991` 且描边切换为冰蓝 `#7cb3f5`；标准按钮悬停转为浅灰底（`#f2f5f9`）、蓝图主蓝描边与文字（`#1b467a`），按下态切至浅蓝洗底（`#e8f0fa`）；禁用态 `opacity: 0.5`。
- **Secondary & Compact:** 标准工具按钮（`.btn`）白底（`#ffffff`）、主墨字（`#132030`）、`1px` 灰蓝边框（`#bac8d8`），高 `32px`、`padding: 0 12px`；表格与元数据内溯源跳转采用紧凑变体（`.btn-compact`），高 `26px`、`padding: 0 9px`、`12px` 字号。

### Chips
以低饱和语义洗底加同色系细描边构成微切角状态标牌，图标与文字同行对齐。
- **Style:** 统一 `2px` 圆角、`12px` 字号、`padding: 2px 7px`、`1px` 实线描边。状态徽章（`.status-badge`）前置 `13px` 线性状态 SVG 图标；领域标签芯片（`.domain-chip`）采用等宽体蓝图浅洗底无描边；反馈回环胶囊（`.loop-pill`）采用等宽体蓝图浅洗底加细描边；示例态/模式标识（`.mode-pill` / `.sample-chip`）在演示回退时切换为琥珀浅洗底（`#fbf5e6`）与琥珀字（`#8a5600`）。
- **State:** 严格映射 5 组语义态：规范绿（`ok`: `#eaf5ef` / `#16653e` / `#a7d7bd`）、运行主蓝（`run`: `#e8f0fa` / `#14365e` / `#b5cde8`）、重开警示（`warn`: `#fbf5e6` / `#8a5600` / `#e5ca8b`）、熔断失败（`err`: `#fdf2ed` / `#b84a1b` / `#eab9a4`）、归档待机（`idle`: `#eef2f6` / `#4a5b6e` / `#cbd5e1`）。

### Cards / Containers
拒绝“大圆角白卡片堆叠”，容器全部以贴合文档流的直角规范区块呈现。
- **Corner Style:** 纯直角（`0px`）。
- **Background:** 纯白（`#ffffff`）承托核心表项与结论，浅灰洗底（`#f2f5f9`）承托 6 列计量指标带与表头，深蓝黑（`#152538`）专用于首屏 CLI 治理条（`2px` 圆角）。
- **Shadow Strategy:** 零阴影，遵循「Elevation & Depth」所述 `2px` 顶部结构强线 + `1px` 三侧细线体系。
- **Border:** 三线规范表上下 `2px solid #162e4d`、表头下 `1px solid #162e4d`、行间 `1px solid #e2e8f0`（异常/冲突行整行填充 `#fdf2ed`）；DAG 检查器顶部 `2px solid #162e4d`；原子结论框顶部 `2px solid #1b467a`；双时态版本替代链顶部 `2px solid #16653e`。
- **Internal Padding:** 结论框 `14px 18px`、检查器 `16px 20px`、表格单元格 `11px 12px`、6 列指标单元 `13px 14px`（首末格对齐 `28px` 页边距）。

### Inputs / Fields
扁平白底、微切角、清晰的蓝图主蓝聚焦切换。
- **Style:** 索引栏搜索框高 `34px`，左留 `32px` 放置 `13px` 线性放大镜图标，白底（`#ffffff`）、`2px` 圆角、`13px` 字号、光标色锁定蓝图主蓝（`#1b467a`）；工具条输入框与下拉框高 `32px`、`padding: 0 10px`、`1px solid #bac8d8`。
- **Focus:** 聚焦时描边立即切换为 `var(--brand)`（`#1b467a`），键盘导航叠加标准焦点环。

### Navigation
由左侧全高主导航轨、工程灰索引目录与主档案底线页签三层协同构成。
- **主导航轨（Prussian Rail）：** 宽 `76px`、底色 `#162e4d`，纵向排布品牌印记（`34px × 34px` 冰蓝描边十字标尺框）、工作区按钮（`12px` 字号 + `19px` 线性图标）及底部同步按钮与 `READ ONLY` 标识；激活项切换底色 `#244875`、纯白加粗并在左侧绘出 `3px` 冰蓝标尺线（`#7cb3f5`）。移动端 `<=820px` 折为顶部横向粘性栏，指示线迁至底部 `3px`。
- **索引目录与状态筛选：** 筛选条采用纯文字底线页签（激活项 `#1b467a` 加粗配 `2px` 底线）；目录列表按「内置基准示例 / 本地审计记录」显式分组，单条记录含等宽编号、状态徽章、两行截断主题与等宽数字元数据，选中项切为纯白底与左侧 `3px solid #1b467a` 激活线。
- **主档案标准页签栏：** 纯白通栏底配 `1px` 底线，页签 `14px` 字号、`padding: 12px 14px 10px`，附带 `12px` 等宽计数胶囊；激活项文字与 `2px` 底部指示线切至 `#1b467a`，计数胶囊切至浅蓝洗底 `#e8f0fa`。

### 8-Node Pipeline Inspection Rail（标志性组件：8 节点工序检核轨）
以连续单行 8 格工程流向检核轨直观映射 LangGraph 确定性调度链路（`planner` → `scheduler` → `researcher` → `aggregator` → `review` → `repair` → `judge` → `compiler`）。
- 顶部标头附带等宽反馈回环胶囊（`scheduler ⇄ researcher`、`repair → scheduler`）提示并行与局部补查语义；每个节点按钮以 `1px solid #d4dde8` 隔开，节点右侧通过 `8px × 8px` 旋转 `45°` 的直角流向箭头串联上下游并随节点状态着色。桌面端非首格节点施加 `padding-left: 16px`（`<=1280px` 折行首格复位 `10px`，`<=820px` 移动端统一 `7px`），为前置流向箭头留足防挤压呼吸间距。
- 内部呈现序号、中文工序名、状态线性图标、等宽英文节点名、耗时与事件计数；底部紧贴 `3px` 耗时占比计量条按相对跨度填色（绿/蓝/铜铬橙）。点击任意节点立即切换至「事件流」页签、按该节点过滤并对工具条触发 `320ms` 蓝图浅洗底聚焦闪烁反馈（`@keyframes filterFocus`）。

### Boundary Condition Gauge & Dual-Temporal Version Chain（标志性组件：精密工况边界标尺与双时态版本替代链）
面向冷热双库读前硬过滤与标准换代审计的核心可视化构件。
- **精密工况边界标尺：** 针对数值区间边界，以 `18px` 高冷灰蓝标尺轨内置 9 档高低交替微刻度齿；安全适用区间以蓝图主蓝（`#1b467a`）色块加左右 `2px` 深蓝垂直硬限位界桩标示，并在渲染时执行 `260ms` 自左向右裁剪展标动效（`@keyframes gaugeReveal`）；单点约束切换为 `8px` 宽铜铬橙（`#b84a1b`）定点限位块；标尺下方以等宽数字并列标注下限/越界拦截说明、区间中值与上限；遵循国标号条款则直接渲染规范绿等宽标准号徽章（`.std-code-pill`）。
- **双时态版本替代链：** 置顶于卡片详情页首，顶部 `2px solid #16653e` 强调线，左侧竖线标签标明“双时态版本替代链”，横向串联旧版（删除线样式、可点击跳转）→ 箭头与替代说明 → 当前生效版本（规范绿浅洗底与描边），直观呈现如 `GB/T 150.3-2011 → 2024` 的自动归档演进；超过 42 字符的卡片题名执行末尾国标号优先保留截断（`formatVersionLabel`），始终完整保留末尾括号标准号与年份（如 `（GB/T 150.3-2011）`）再压缩前段文本。
- **首屏只读 CLI 治理条：** 紧贴双库卡片页头元数据之下，深蓝黑底（`#152538`）左置等宽场景标签（如 `CLI 晋升写入口` / `CLI 冲突裁决`）与单行命令，右置深蓝主复制按钮，严格守住看板只读红线并打通终端人工治理闭环。

## Do's and Don'ts

### Do:
- **Do** 严格保持三层冷调纸墨分工（深普鲁士蓝 `#162e4d` 主导轨、工程图浅灰 `#eef2f6` 索引栏、微冷纸面 `#fafbfd` / `#ffffff` 主档案区），并在外层网格撑满整页高度防止侧栏露白。
- **Do** 仅将铜铬警示橙（`#b84a1b`）与工程琥珀黄（`#8a5600`）用于冲突熔断、失败拦截、任务重开、定点界桩与示例回退提示，落实「The Anomaly-Only Heat Rule」。
- **Do** 对所有数值指标、耗时、计数与时间戳启用等宽数字（`tabular-nums`），并优先使用自托管 `Barlow` 呈现 `26px` 主标题与 `24px` 计量大数、`JetBrains Mono` 呈现 ID、标准号与 CLI 命令。
- **Do** 使用三线工程规范表（上下 `2px solid #162e4d`、表头下 `1px`、数据行 `1px solid #e2e8f0`）与纯直角结构容器组织审计数据与工况边界。
- **Do** 为全部状态标签与交互控件配备自绘线性 SVG 图标（`stroke-width: 1.7`）与清晰键盘焦点环（`2px solid #1b467a` / 深底 `#7cb3f5`），并保证 `prefers-reduced-motion: reduce` 下动效瞬时归零。
- **Do** 在离线回退或空库示例态下显式展示琥珀色模式标识与目录分组标头，并对双库人工写操作统一通过深底只读 CLI 治理条一键复制，绝不伪造前端写表单。

### Don't:
- **Don't** 添加任何 `box-shadow`、渐变玻璃拟态、大圆角（`>2px`）或药丸形胶囊标签，破坏国家工程标准规范册的平面锐利秩序。
- **Don't** 使用卡片套卡片的嵌套布局，或为索引条目/标题添加装饰性圆角彩条与上方全大写营销眉标（kicker/eyebrow）。
- **Don't** 引入伪实时呼吸脉冲动画、持续闪烁状态灯或脱离数据交互的装饰动效。
- **Don't** 使用 emoji、系统字形符号或外部图标字体替代自绘线性 SVG 图标。
- **Don't** 把主档案区或工作台切换为通用暗黑霓虹监控台风格，或在非异常元素上滥用铜铬橙与琥珀黄。
- **Don't** 在界面中添加直接修改 Research State 或业务 SQLite 的写操作表单，违背本地只读观测与单一 CLI 写入口红线。
