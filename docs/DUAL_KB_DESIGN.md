# 冷热双库设计（专用领域智能体知识治理）

## 1. 业务背景

ClawAgent 原有知识库只有一层：`workspace/knowledge_base/` 里的文档经离线重建进入 Chroma `clawgent_knowledge` 集合，Agent 进程对它只读。这层库的写入依赖人工放文档 + 执行「重建知识库索引」，适合放国标、行标、内部手册。

转型专用领域（传统工科）智能体后，调研链路（`deep_research`）会大量消费外部信源：Tavily 网页、arXiv/Semantic Scholar/PubMed 学术源。这些结论有两类去向，原架构都覆盖不到：

- 直接丢弃：下次同一个问题重新调研一遍，成本重复花，且历史调研里已经过多源交叉验证的结论没有沉淀；
- 直接写进权威库：外部网页的质量不可控，一个未经人工审核的数值结论会长期污染后续所有回答，工科场景下脱离工况前提的数值等于错误知识。

冷热双库解决的就是这两类去向之间的缺口：外部调研结论先进入一个可读写的动态池（Staging KB），按确定性命中规则决定谁能晋升、谁被淘汰；晋升的唯一入口是人工确认。核心权威库（Golden KB）对 Agent 进程保持只读，与改动前一致。

## 2. 架构拓扑

```
                      ┌──────────────────────────────────────────┐
                      │   调研子图（deep_research，8 节点）        │
                      │   researcher → ... → judge → compiler     │
                      └───────┬──────────────────────┬───────────┘
                              │ 读：hybrid_search 加一路       │ 写：judge 终局派发
                              ▼                              ▼
                  ┌───────────────────────┐    ┌─────────────────────────┐
                  │ Golden KB（只读）      │    │ WriteBackWorker         │
                  │ Chroma clawgent_       │    │ 有界线程池(2) + 独立     │
                  │ knowledge（原有集合）   │    │ 事件循环 + 300s 墙钟     │
                  └───────────────────────┘    └───────────┬─────────────┘
                  ┌───────────────────────┐                │ 三级准入漏斗
                  │ Staging KB（读写）     │◄───────────────┤ Stage1 硬规则
                  │ Chroma clawgent_       │   插入/续期/    │ Stage2 反覆盖
                  │ staging（新集合）       │   熔断          │ Stage3 幂等合并
                  └───────────────────────┘                ▼
                  ┌───────────────────────┐    ┌─────────────────────────┐
                  │ knowledge_cards.       │◄───│ 治理 CLI（人工确认）      │
                  │ sqlite3（卡片元数据）    │    │ scan/promote/resolve/   │
                  └───────────────────────┘    │ evict                   │
                                               └─────────────────────────┘
```

两条工程约束：

1. **双库隔离**。Golden KB 复用现有 `clawgent_knowledge` 集合（`rag/vector_store.py`），不新建集合、不改动重建链路；Staging KB 是同一 `persist_directory`（`workspace/kb_index/`）下的新集合 `clawgent_staging`。卡片元数据（TTL、hit_count、信源、冲突）落 `workspace/knowledge_cards.sqlite3`，两边以 `card_id` 关联。
2. **读写解耦**。回写不在 judge 的同步链路上。judge 是同步确定性节点，调研子图由 `asyncio.run(graph.ainvoke(...))` 驱动（`tools/research_tool.py`），回写派发用 `ThreadPoolExecutor(max_workers=2)` + 每个任务自己 `asyncio.run`，对 judge 的耗时增量为一次候选构建的确定性计算（毫秒级），对用户端 TTFT 无影响。

## 3. 数据模型：知识卡片

回写单元是原子知识卡片，不是原始检索文本。外部网页含大量冗余铺垫，直接切片会稀释向量精度；工科场景下数值结论脱离工况前提（温度、压力、介质、标准号）就是危险知识。卡片 Schema 见 `clawgent/core/dualkb/cards.py`：

```python
class KnowledgeCard(BaseModel):
    standardized_query: str        # 消岐后的工程子问题（向量化检索用）
    atomic_conclusion: str         # 无歧义结论
    boundary_conditions: List[BoundaryCondition]   # 工况前提，工科必填
    citations: List[CitationSource]                # 独立信源（domain 去重）
    confidence_score: float        # 证据逐字校验通过率，非模型自评
    status: Literal[...]           # STAGING / PROMOTED / CONFLICT_PENDING / EXPIRED / DISCARDED
    hit_count: int                 # 被报告实际引用的次数
    expires_at: datetime           # TTL，默认 60 天
```

入库文本由 `render_card_text()` 生成，工况必须出现在文本里，检索命中的卡片才自带边界：

```
问题: 316L 在氯离子环境中的点蚀倾向
适用工况: 介质=含氯离子水溶液; 温度=20°C ~ 80°C
结论: ...
```

`confidence_score` 的口径需要说明：research 子图删过启发式打分（`research/state.py` 文件头有记录：`0.5 + 0.1*证据数 - 0.2*问题数`），本模块沿用同一立场，用「该 claim 的证据链中通过逐字校验（VERIFIED）的比例」由程序计算（`dualkb/writeback.py: build_candidate_cards`），不用模型自评。

## 4. 写路径：三级准入漏斗

入口是 `judge_node` 的两个终局分支（`research/nodes.py`，判 COMPILE / COMPILE_WITH_LIMITATIONS / ABORT_WITH_LIMITATIONS 时）：

```python
_submit_write_back(state)   # 旁路派发，不等结果
```

候选卡片由 `build_candidate_cards(state)` 从 state 确定性推导：每条 SUPPORTED / PARTIALLY_SUPPORTED 的 claim，取其证据链上的外部来源（`source_type` 为 web / academic）作为引用信源；纯本地库得出的 claim 不生成候选——那正是 Golden KB 的职责。

三级准入在 `dualkb/dual_store.py: async_write_back_pipeline`，任何一级不通过即整张卡片丢弃，只落审计不落库：

| 级 | 检查 | 不通过时 |
|---|---|---|
| Stage 1 硬规则（零 LLM） | 独立信源数 ≥ 2（按 domain 去重）；confidence ≥ 0.85；has_conflict == False；boundary_conditions 非空 | REJECTED，不调提炼模型 |
| Stage 2 反覆盖 | 卡片文本在 Golden KB 检索 Top-1 相似度 > 0.88 | SKIPPED，只写 `query_aliases` 术语映射日志 |
| Stage 3 幂等合并 / 冲突熔断 | 卡片问题在 Staging 检索 Top-1 相似度 > 0.90 | 见下 |

Stage 3 的三个分支（存量卡片判定由 LLM 比对结论，判定失败按冲突处理——暂停一张卡片等人裁决是可逆的，放一组相互矛盾的结论进检索池不可逆）：

- **分支 A（无存量相似）**：插入 Staging，`card_id = md5(standardized_query)[:12]`，TTL 60 天；
- **分支 B（结论一致）**：不新增卡片，`merge_citations_and_extend_ttl` 合并信源（按 source_id 幂等）并把 `expires_at` 顺延 30 天，续期基准取 `max(now, 原到期)`；
- **分支 C（结论冲突）**：存量卡片状态改 `CONFLICT_PENDING`（SQL 与向量集合两侧同步），写入 `conflict_audit` 队列等人工裁决；新卡片不写入。

## 5. 读路径：降权混合检索与信任分级

`research/search.py: hybrid_search` 在原有三路（学术 MCP / Tavily / 本地 RAG）之外增加 Staging 一路，由 `staging_search()` 调用，双库关闭或召回失败时返回空列表，不影响其余通道。Staging 候选的排序分：

```
final = similarity × α_source × exp(-λ × age_days / (1 + ln(1 + hit_count)))
```

Golden 侧 `α=1.0`、`λ=0`；Staging 侧 `α=0.85`、`λ=0.01`，命中越多衰减越慢。已过期的卡片在这一步被滤掉（按 metadata `expires_at_ts` 判断），不进召回。

读路径没有接 Cross-Encoder 重排：研究链路的 Golden 候选经 `rag_search` 进来时已带 `rerank_score`（`rag/service.py: rerank` 走远程 bge-reranker），Staging 候选用向量相似度；在读路径再加一次远程重排等于给每次检索加一个网络依赖。

进 Prompt 前显式打信任标签（`research/nodes.py: researcher_node`），Tier-2 内容不允许和权威来源混在一起喂模型：

```
[1] 标题: xxx [Tier-2: 历史调研沉淀-待人工复核 | 卡片ID: 7f7768a02fa8]
```

researcher 的抽取 prompt 里对应两条硬规则：与权威来源冲突时以权威来源为准，不得引用 Tier-2 的矛盾内容；仅引用 Tier-2 时，claim 的 conditions 必须注明「外部调研沉淀，建议结合最新规范复核」。

## 6. 生命周期治理

| 动作 | 触发 | 实现 |
|---|---|---|
| 晋升扫描 | 定时（建议每日） | `governance.run_promotion_scan`：STAGING + hit_count ≥ 5 + 独立信源 ≥ 3 + 无未决冲突 + 无点踩，导出 Markdown 审核单到 `workspace/review/` |
| 晋升执行 | 人工确认 | `dual_store.promote_card(card_id, reviewer)`：写 Golden KB（父块 + 子切片两个集合）→ 状态置 PROMOTED → 删 Staging。Golden 写失败时卡片留在动态池，状态不动 |
| 冲突裁决 | 人工 | `governance.resolve_conflict(id, keep, note)`：keep 恢复 STAGING，discard 标记 DISCARDED 并移出向量索引 |
| TTL 淘汰 | 定时 | `governance.run_ttl_eviction`：到期且 hit_count < 2 的长尾卡片归档 EXPIRED 并移出向量索引；高命中的到期卡片留给晋升流水线 |
| 命中统计 | 每次成文 | `compiler_node` 用引用校验结果里的 `used_source_ids` 反查 `local://card:<id>` 来源，旁路 `hit_count + 1`；检索过但没被报告采用的不计 |

治理命令（`scripts/dual_kb_governance.py`）：

```bash
python scripts/dual_kb_governance.py stats       # 卡片状态总览
python scripts/dual_kb_governance.py scan        # 扫描晋升候选，导出审核单
python scripts/dual_kb_governance.py promote 7f7768a02fa8 --reviewer 张三
python scripts/dual_kb_governance.py conflicts   # 待裁决冲突
python scripts/dual_kb_governance.py resolve 3 --keep --note "已核对 GB/T 150.3"
python scripts/dual_kb_governance.py evict       # 淘汰到期低命中卡片
```

晋升是 Golden KB 的唯一写入口，没有任何自动晋升路径。

## 7. 与代码现状的适配点

| 方案原文 | 落地形态 | 原因 |
|---|---|---|
| Judge 的 confidence_score | 程序计算的证据逐字校验通过率 | 本项目 judge 是确定性节点，模型自评打分已被 `research/state.py` 显式删除 |
| Milvus / Qdrant 双 Collection | Chroma 双 Collection（复用现有 `kb_index` 目录） | 项目已依赖 langchain-chroma，不引入新存储 |
| Cross-Encoder 统一重排 | Golden 侧沿用 `rag_search` 的远程 rerank，Staging 侧用向量相似度 | 避免读路径新增网络依赖；降级路径与现有 rerank 一致 |
| `asyncio.create_task` 挂 judge | `ThreadPoolExecutor(2)` + 每任务 `asyncio.run` | judge 是同步节点，且调用方可能不在事件循环里 |
| 独立信源按根域名去重 | `extract_domain()` 取 netloc 去 `www.` | 域名去重防不住同源不同站的转载，更严的做法是按标题+摘要指纹归并（未实现，见下） |

## 8. 已知边界

- **独立信源去重的口径**：按根域名归并，同一篇标准被多个网站转载仍会被计为多个独立信源。更严格的做法是按「标题 + 摘要前缀」指纹二次归并，未实现。
- **BM25 不同步**：晋升写进 Golden KB 的两个 Chroma 集合后，向量检索立即可用，但 `SimpleVectorStore` 的 BM25 语料是进程内建的，要等下次重建索引或重启才纳入晋升卡片。
- **negative_feedback 无写入方**：晋升扫描要求该字段为 0，但目前没有 UI 写入点踩，等于恒为 0。字段与查询已就位，接入反馈入口后才生效。
- **阈值是经验值**：0.85 / 0.88 / 0.90 / TTL 60 天 / 晋升 5 次命中 3 信源均为初始值，全部走 `DUAL_KB_*` 环境变量，没有经过真实语料校准。校准方法：用 `tests/eval/` 的召回黄金集对比双库开启前后的检索指标。
- **Chroma 分数口径**：`similarity_search_with_score` 返回距离分，换算用 `1 - distance`（与 `vector_store.py` 的降级路径一致）。若后续换用内积或余弦相似度的集合，需要同步改 `_to_similarity`。

## 9. 测试与验证

```bash
python -m pytest tests/test_dual_kb.py -q     # 37 个用例，全离线（fake 向量集合 + fake 提炼器）
```

覆盖：三级准入的每个拒绝分支与 Stage 3 的 A/B/C、衰减打分数学（单调性 + 命中阻尼）、过期卡片过滤、Tier 标签渲染、SQLite 元数据往返（合并续期 / 命中只计 STAGING / 晋升候选阈值 / 冲突裁决）、治理闭环（审核单导出 / 晋升写 Golden / 淘汰移向量）、候选构建（信源过滤 / 置信度计算 / 冲突标记）、后台回写端到端。

全量回归（`pytest tests/ -q --ignore=tests/test_two_phase_skills.py`）失败集合与改动前逐条一致：34 个既有失败均为环境问题（Docker 沙盒未起、需 LLM/联网的调研流用例）；`test_two_phase_skills.py` 在基线提交的全量运行中即报 langchain_core 收集错误，与本次改动无关。
