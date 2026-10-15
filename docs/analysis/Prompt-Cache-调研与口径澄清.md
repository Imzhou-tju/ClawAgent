# Prompt Cache 三项澄清（调研结论）

> 调研时间 2026-10-02。定价与规则随时间变动，**口径不变、数字需面试前复核**。

---

## 结论速览

| # | 问题 | 结论 |
|---|---|---|
| 1 | 系统提示插日期会否缓存全废 | **取决于位置**：在开头 → 全废；在中间 → 变动点之前仍可命中；在末尾 → 几乎全部命中。见第二节 |
| 2 | 「降到 10%」是否合理 | **不合理**。10% 是 Anthropic 缓存**读取单价倍率**，不是端到端成本。Agent 场景端到端现实区间约 **40%–60% 降幅**，理论上限 90% |
| 3 | 「降低到 18%」还是「降低了 18%」 | **降低了 18%**。端到端口径下降 82% 在有输出 token 的前提下**数学上不可能**，见第三节 |

---

## 一、缓存失效机制：位置决定一切

### 1.1 铁律：严格的逐字节前缀匹配

缓存是从第 0 个 token 起算的前缀匹配，**不存在模糊匹配**。第 N 个字节一变，N 之后全部失效。

- Anthropic 渲染顺序固定为 `tools → system → messages`，与请求体 JSON 的键顺序无关
- 缓存作用域绑定 **组织 + 具体模型**，换 key / 换模型 = 换缓存
- Anthropic 每个请求最多 4 个 `cache_control` 断点，自动前缀回溯 20 个 content block
- OpenAI 路由哈希只看请求**前约 256 个 token**（二手源，待验证）——这意味着头部的动态字段会连「路由到哪台机器」都改变，双杀

### 1.2 动态字段位置对照

| 位置 | 后果 | 说明 |
|---|---|---|
| **开头**（第 0 字节附近） | **完全不命中，且比不开缓存更贵** | 每次都是 Miss，还要付 1.25× 写入费，净亏 25% |
| **中间** | 变动点**之前**可命中，之后全废 | 命中前提是之前的长度超过最小可缓存长度，且那里有断点 |
| **末尾** | 几乎全部命中 | 只重算动态那几十个 token |

### 1.3 最小可缓存长度（低于此值静默不缓存，不报错）

| 厂商 | 阈值 |
|---|---|
| Anthropic | 512 / 1024 / 2048 / 4096，按模型而定 |
| OpenAI GPT-5.6+ | 1,024 可见输入 token（hidden token 不计），命中边界向下取整到 128 的倍数 |
| OpenAI GPT-5.6 之前 | 2,048 |
| Gemini 2.5 | 2,048；Gemini 3.x 4,096 |

### 1.4 单位价格（多家二手源交叉一致，官方站点本次被区域限制未能直连）

| 厂商 | 读 | 写 | TTL |
|---|---|---|---|
| Anthropic | **0.1×** 基准输入 | 1.25×（5 分钟）/ 2×（1 小时） | 5 分钟 / 1 小时 |
| OpenAI GPT-5.6+ | 0.1× | 1.25× | `30m`（当前唯一支持值），≤4 个显式断点 |
| OpenAI GPT-5.6 之前 | 模型相关（5–9 折） | 无写费 | 5–10 分钟，或 24h 保留期 |
| Gemini 2.5+ | 隐式缓存约 9 折端的幅度（约 0.1×） | — | 显式缓存另按小时收存储费 |
| DeepSeek | 约 0.1×，无写费（首次命中就省钱） | — | 自动开启 |

**回本点**：Anthropic 与 OpenAI GPT-5.6+ 都是写 1.25× + 读 0.1×，**第 2 次读到才回本**（1.35× vs 不缓存的 2×）；1 小时 TTL 需第 3 次。DeepSeek 无写费，第 1 次命中就赚。

### 1.5 「降到 10%」的判定：不成立

端到端成本模型（输入 I，其中稳定前缀占比 α，命中率 h，输出 O，输出单价为输入的 β 倍，β≈5）：

```
有效输入倍率 m = α·h·0.1 + α·(1−h)·1.25 + (1−α)·1
端到端比 = (m·I + β·O) / (I + β·O)
```

取 `O = 0.1·I`（每轮 1 万进、1 千出，典型 Agent）：

| 场景 | α（前缀占比） | h（命中率） | 端到端降幅 | 输入侧降幅 |
|---|---|---|---|---|
| 一般优化后 | 0.80 | 0.90 | **41.9%** | 62.8% |
| 优化良好 | 0.95 | 0.98 | **55.5%** | 83.3% |
| 理论极限 | 1.00 | 1.00 | **60.0%** | 90.0% |

**「降到 10%」仅在「输入侧口径 + α=1 + h=1 + 忽略写放大」时成立**——要求缓不住的尾部为零、输出 token 为零。Agent 循环每轮都有新用户消息、新工具返回、以及不打折且单价约 5 倍的输出 token，这三个条件同时成立是不可能的。

可对照的公开实测：

| 来源 | 数字 |
|---|---|
| LMCache 对 Claude Code 的 trace 分析 | 一次任务 200 万 token，$6.00 → **$1.152（降 81%，输入侧口径）** |
| PwC 学术论文 2026.01 | API 成本降 **41–80%**，TTFT 改善 13–31% |
| 典型 Agent 月度成本测算 | 输入侧命中后，总成本降 **77%** |
| Claude Code 长会话 | $50–100 → $10–19（约 **80%**），前提 ~90% 命中率 |

**结论**：写「降到 10%」会被懂行的面试官当场抓住。正确表述是「**命中部分的输入 token 按 1 折计费**」，端到端要说「**整体降约 40%–60%**」。

---

## 二、数值表述：「降低了 18%」是唯一可辩护的读法

### 2.1 数学论证（决定性）

沿用上面的模型。若「端到端降低到 18%」成立，即端到端降幅 82%：

- 即使 α=1、h=1（完美缓存），m = 0.1，端到端比 = (0.1I + 5O)/(I + 5O)
- 代入 O = 0.1I → 0.6I / 1.5I = **0.40，降幅上限 60%**
- 要让降幅到 82%，必须 **O → 0**

**在有输出的 Agent 场景里，单靠缓存不可能达到 82% 降幅。** 除非把输出 token 从统计口径里剔除，而那必须在简历上说清楚「这是输入侧口径」。

反过来，「降低了 18%」（端到端降到 82%）对应的参数很朴素：**α ≈ 0.5、h ≈ 0.8**（m=0.665，端到端降 22.3%）——完全符合「上下文构成重排」这类改造的正常收益量级。

### 2.2 上下文逻辑佐证

- 原始描述是「同一批回归任务上取平均」，且明确说「**不同任务的工具返回长度差别很大，长工具调用多的任务收益会明显更高**」——这是典型的**方差大、均值温和**的上下文改造口径，不是一个数量级级别的胜利
- 若是量级级成果（-82%），正常写法必然附带「命中率 X%」和「输入侧 / 端到端」的限定；原文两样都没有
- 该优化的一半收益来自**把长占位内容外置、按需取回**（这部分是真·减少 token 数），另一半来自**稳定前缀去命中缓存**（这部分不减 token 数，只减单价）。18% 是两者混合后的平均，自洽

### 2.3 ⚠️ 一个必须拆开的口径风险

**Prompt Cache 不改变 token 数量，只改变命中部分的单价。** 若对外说「token 消耗降低 X% 是因为命中了缓存」，懂行的面试官会立刻追问「token 数怎么会减少」。

建议拆成两句：

- 「长内容外置按需取回」→ **token 数**下降
- 「稳定前缀命中厂商 Prompt Cache」→ **命中部分的输入单价**降到 1 折，token 数不变

---

## 三、横向调研：各家怎么处理日期

| 产品 | 做法 | 公开数据 |
|---|---|---|
| **Claude Code** | 系统提示被 `__SYSTEM_PROMPT_DYNAMIC_BOUNDARY__` 切成**静态区 / 动态区**。静态区（指令、身份、工具描述）打 `cache_control` 带 `global`/`org` scope；动态区（当前日期、git 状态、CWD、CLAUDE.md、激活的技能）**不打断点**，故意不缓存。日期通过 `<system-reminder>` 追加到**最新一条 user message** | LMCache trace：预热后共享前缀占比 **92%–98%**，主执行阶段 97.83%；团队把缓存命中率下降当 SEV 处理 |
| **OpenAI Codex CLI** | 把 `cwd / date / shell / OS` 四个易变值做成**尾部 XML 片段**，追加在已接受的历史之后，且**只在这些值真的变了那一轮才发出**；测试同时断言「变了要发、没变不要发」两端。另有 `CurrentTimeProvider`：`Current time: YYYY-MM-DD HH:MM:SS UTC` 以 **developer 角色历史项**注入（不是改 system prompt），可配轮次间隔，压缩后强制刷新 | — |
| **OpenAI 官方 API 指引** | 明文：「If developer instructions ... contain timestamps, user-specific content, or other dynamic content, **place those at the end rather than the beginning**, or move them into later conversation messages」；GPT-5.6+ 提供显式 `prompt_cache_breakpoint` 打在稳定前缀末尾 | 一次写全覆盖复用：1.35× vs 不缓存的 2× |
| **Manus** | 公开踩坑自述：「A common mistake is including a timestamp—especially one precise to the second—at the beginning of the system prompt. Sure, it lets the model tell you the current time, but **it also kills your cache hit rate**」 | 把缓存命中率定义为**最重要的单一指标** |
| **Gemini CLI** | Gemini 2.5+ 隐式缓存默认开启，每轮重建完整历史、由服务端自动复用前缀；另有显式 `CachedContent`（带 TTL，按小时收存储费） | 隐式缓存约 10% 单价量级的折扣；压缩策略隐式自动管理 |
| **Jan（janhq）** | 真实 bug 追踪 #8957：date/cwd 一行闭合了 system block，导致其后序列化的工具 schema 全部失效。引用同类案例 oh-my-pi #7324：**20,968 次请求中 11,239 次 Miss（54%）**，把工具挪出该位置后每轮回收 118 个 token | 单一来源，非厂商公布 |
| **DeepSeek** | 缓存单元必须**整段完全匹配**：先发 A+B 再发 A+C **不命中**（与 OpenAI/Anthropic 的公共前缀部分命中不同），命中量按 **64 token 对齐**，尾部零头不进缓存 | 对固定 ~6.6k token 前缀连续请求，冷启后逐发稳定 **99.0% 命中** |

**跨产品共识（可背的四条）**：稳定内容前置、动态内容后置；工具定义永不增删（用 `allowed_tools` / `defer_loading` 限制可选范围而非改列表）；历史 append-only 不回改；压缩必须 cache-safe。

---

## 四、数据来源

| 内容 | 来源 |
|---|---|
| Anthropic 前缀匹配 / 4 断点 / 0.1× 读 1.25× 写 / TTL | Anthropic Prompt Caching 文档（本次被重定向到 region-unavailable 页面，改用多家二手源交叉验证一致） |
| OpenAI 显式断点 / 最小 1024 / 128 取整 / 30m / 动态内容后置原文 | `developers.openai.com/api/docs/guides/prompt-caching` |
| Claude Code 静态/动态分区、内部函数 `Z57`/`kVY`/`XU`、`__SYSTEM_PROMPT_DYNAMIC_BOUNDARY__`、`defer_loading` 不破缓存 | `cablate/claude-code-research`（DeepWiki 摘要 + GitHub 报告） |
| 25% → 84%+ 命中率提升、五个内部评估器 | 同上，`production-cache-optimization` 报告 |
| Claude Code 92%–98% 前缀复用、$6.00→$1.152（降 81%） | `blog.lmcache.ai` 2025-12-23《Context Engineering & Reuse Pattern Under the Hood of Claude Code》 |
| Manus 时间戳原话 | Manus 官方博客（季逸超），经中文技术博客转引 |
| Jan #8957 / oh-my-pi #7324 的 54% Miss | `github.com/janhq/jan` issue #8957 |
| Codex CLI 时间提醒架构 | Codex CLI 0.151.0 alpha，PR #28822/#28824/#28835/#29011 |
| 多厂商 cache 字段与回本点对照 | `therouter.ai` 跨厂商对比、`prompt-architects.com` 参数对照 |
| Gemini 阈值与双模缓存 | Google Gemini 文档二手转述，各家口径一致 |
| 国产型号价格 | DeepSeek / Kimi 公开定价页二手汇总 |

---

## 五、不确定项与验证方法

| 不确定点 | 为什么 | 怎么验证 |
|---|---|---|
| Anthropic 逐型号的最小可缓存长度、是否有低于 0.1× 的新读价 | 官方定价页本次访问被区域限制，二手源互相转引 | 直接访问 `anthropic.com/pricing`，或发包后读 `usage.cache_creation_input_tokens` / `cache_read_input_tokens` |
| OpenAI 路由哈希「只看前 256 token」 | 二手源，未在官方文档原文见到 | 在无 ENV_CONTEXT 场景下用同一长前缀 + 不同头部几十字节，观察 `cached_tokens` 是否归零 |
| Gemini 各型号阈值 2048 / 4096 | 不同来源口径有出入 | 看 Google 官方 caching 文档的 model 表 |
| 54% Miss（Jan / oh-my-pi） | 单一来源、非厂商数据，属量级参考 | 只能作为「量级参考」引用，不要当厂商事实讲 |
| 2026 年新出现的型号定价（GPT-6 系、Claude Opus 5.5 等） | 型号迭代快 | 面试前一周重新查一次官方定价页 |

### 最省钱的验证办法（< 1 分钱）

发两次请求，唯一差别是日期行放在 system prompt 开头 vs 末尾，读返回的 `cached_tokens`（OpenAI）或 `cache_read_input_tokens`（Anthropic）：

- 开头：两次都应显示 `cached_tokens = 0`，且产生不小的 `cache_write_tokens`
- 末尾：第二次应显示 `cached_tokens` 接近前缀总长

再加一个**跨午夜测试**：固定日期 vs 真实日期各跑一轮，断言序列化后的前缀逐字节相同。这个测试正是 Codex CLI 自己在 assert 的东西，讲出来是有说服力的。
