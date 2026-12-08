import os
from dotenv import load_dotenv

load_dotenv()

CORE_DIR = os.path.dirname(os.path.abspath(__file__))
PACKAGE_DIR = os.path.dirname(CORE_DIR)
PROJECT_ROOT = os.path.dirname(PACKAGE_DIR)

WORKSPACE_DIR = os.getenv("CLAWGENT_WORKSPACE", os.path.join(PROJECT_ROOT, "workspace"))


DB_PATH = os.path.join(WORKSPACE_DIR, "state.sqlite3")     # 状态机：潜意识与短期记忆
MEMORY_DIR = os.path.join(WORKSPACE_DIR, "memory")         # 显性记忆：Markdown 画像
PERSONAS_DIR = os.path.join(WORKSPACE_DIR, "personas")     # 人设区：系统 Prompt
SCRIPTS_DIR = os.path.join(WORKSPACE_DIR, "scripts")       # 脚本区：自动化武器库
OFFICE_DIR = os.path.join(WORKSPACE_DIR, "office")         # 沙盒工位 唯一被允许执行文件与shell操作的空间
SKILLS_DIR = os.path.join(OFFICE_DIR, "skills")            # 技能卡槽
TASKS_FILE = os.path.join(WORKSPACE_DIR, "tasks.json")

# ==================== RAG 知识库 ====================
KB_UPLOAD_DIR = os.path.join(WORKSPACE_DIR, "knowledge_base")   # 语料底库：放入待检索的 txt/md/pdf
KB_INDEX_DIR = os.path.join(WORKSPACE_DIR, "kb_index")          # Chroma 向量索引持久化目录

# 检索用远程 API（OpenAI 兼容）。缺省值指向 SiliconFlow，key 由 .env 注入。
RAG_EMBEDDING_MODEL = os.getenv("RAG_EMBEDDING_MODEL", "BAAI/bge-large-zh-v1.5")
RAG_EMBEDDING_API_KEY = os.getenv("RAG_EMBEDDING_API_KEY", "")
RAG_EMBEDDING_BASE_URL = os.getenv("RAG_EMBEDDING_BASE_URL", "https://api.siliconflow.cn/v1")

RAG_RERANKER_MODEL = os.getenv("RAG_RERANKER_MODEL", "BAAI/bge-reranker-v2-m3")
RAG_RERANKER_API_KEY = os.getenv("RAG_RERANKER_API_KEY", "")
RAG_RERANKER_BASE_URL = os.getenv("RAG_RERANKER_BASE_URL", "https://api.siliconflow.cn/v1/rerank")

# 多查询扩写用的 chat 模型（OpenAI 兼容）。留空则复用 ANTHROPIC/OPENAI 主配置由 service 侧回退。
RAG_LLM_MODEL = os.getenv("RAG_LLM_MODEL", "DeepSeek-V4-Flash")
RAG_LLM_API_KEY = os.getenv("RAG_LLM_API_KEY", os.getenv("ANTHROPIC_API_KEY", ""))
RAG_LLM_BASE_URL = os.getenv("RAG_LLM_BASE_URL", "https://www.sophnet.com/api/open-apis/v1")
RAG_LLM_TEMPERATURE = float(os.getenv("RAG_LLM_TEMPERATURE", "0.7"))
RAG_LLM_FORCE_JSON = os.getenv("RAG_LLM_FORCE_JSON", "true").lower() == "true"
RAG_LLM_ESCALATION_MODEL = os.getenv("RAG_LLM_ESCALATION_MODEL", "")
RAG_LLM_ESCALATION_API_KEY = os.getenv("RAG_LLM_ESCALATION_API_KEY", RAG_LLM_API_KEY)
RAG_LLM_ESCALATION_BASE_URL = os.getenv("RAG_LLM_ESCALATION_BASE_URL", RAG_LLM_BASE_URL)
RAG_LLM_ESCALATION_TEMPERATURE = float(os.getenv("RAG_LLM_ESCALATION_TEMPERATURE", "0"))

# 父块→子切片两级分层切分
RAG_PARENT_CHUNK_SIZE = int(os.getenv("RAG_PARENT_CHUNK_SIZE", "512"))
RAG_PARENT_CHUNK_OVERLAP = int(os.getenv("RAG_PARENT_CHUNK_OVERLAP", "64"))
RAG_CHILD_CHUNK_SIZE = int(os.getenv("RAG_CHILD_CHUNK_SIZE", "128"))
RAG_CHILD_CHUNK_OVERLAP = int(os.getenv("RAG_CHILD_CHUNK_OVERLAP", "16"))
# 是否先按 markdown 标题分节再切父块。关掉就退回按字符硬切（老口径，用于 A/B 对比）
RAG_STRUCTURED_CHUNKING = os.getenv("RAG_STRUCTURED_CHUNKING", "true").lower() == "true"
# 父块里是否带上章节标题路径。带上之后单独一块也能讲清自己属于哪一节
RAG_HEADING_CONTEXT = os.getenv("RAG_HEADING_CONTEXT", "true").lower() == "true"

# RRF 融合时两路的权重。默认等权；某一条路召回质量明显较差时可以把它调低
RAG_RRF_WEIGHT_VECTOR = float(os.getenv("RAG_RRF_WEIGHT_VECTOR", "1.0"))
RAG_RRF_WEIGHT_BM25 = float(os.getenv("RAG_RRF_WEIGHT_BM25", "1.0"))
# 单路排进前 N 名的额外加成（0 表示不加）。用来抵消「只在单路排第一被双路命中压掉」
RAG_RRF_TOP_N_BOOST = int(os.getenv("RAG_RRF_TOP_N_BOOST", "0"))
RAG_RRF_BOOST_VALUE = float(os.getenv("RAG_RRF_BOOST_VALUE", "0.0"))
# 四级降级文档切片尺寸（解析异常时逐级 fallback）
RAG_CHUNK_FALLBACK_SIZES = [128, 256, 512, 1024]
# 向后兼容保留（rerank 等处引用）
RAG_CHUNK_SIZE = int(os.getenv("RAG_CHUNK_SIZE", "250"))
RAG_CHUNK_OVERLAP = int(os.getenv("RAG_CHUNK_OVERLAP", "50"))
RAG_INITIAL_TOP_K = int(os.getenv("RAG_INITIAL_TOP_K", "15"))
RAG_TOP_K = int(os.getenv("RAG_TOP_K", "4"))
# 多轮推理 RAG（IRCoT 式 retrieve-reason 循环）最大迭代轮数
RAG_MAX_ITERS = int(os.getenv("RAG_MAX_ITERS", "4"))

# PDF 解析后端：pypdf2（默认/离线）| mineru（MinerU 官方 API，解析质量高）
RAG_PDF_BACKEND = os.getenv("RAG_PDF_BACKEND", "pypdf2").lower()
# Contextual Retrieval：为子切片前置文档/章节与父块关键工况约束；LLM 摘要默认关闭（零额外成本）
RAG_CONTEXTUAL_RETRIEVAL_ENABLED = os.getenv("RAG_CONTEXTUAL_RETRIEVAL_ENABLED", "true").lower() == "true"
RAG_CONTEXTUAL_LLM_ENABLED = os.getenv("RAG_CONTEXTUAL_LLM_ENABLED", "false").lower() == "true"
MINERU_API_KEY = os.getenv("MINERU_API_KEY", "")
MINERU_API_BASE = os.getenv("MINERU_API_BASE", "https://mineru.net/api/v4")
# MinerU 异步任务轮询上限（秒）
MINERU_POLL_TIMEOUT = int(os.getenv("MINERU_POLL_TIMEOUT", "180"))

# Research (Multi-Agent 调研系统)
TAVILY_API_KEY = os.getenv("TAVILY_API_KEY", "")
RESEARCH_MAX_CONCURRENT = int(os.getenv("RESEARCH_MAX_CONCURRENT", "5"))

# ==================== 冷热双库（领域专家智能体）====================
# Golden KB = 现有 clawgent_knowledge 集合（只读）；Staging KB = clawgent_staging
# 集合（读写），卡片元数据落 workspace/knowledge_cards.sqlite3。
DUAL_KB_ENABLED = os.getenv("DUAL_KB_ENABLED", "true").lower() == "true"
DUAL_KB_STAGING_COLLECTION = os.getenv("DUAL_KB_STAGING_COLLECTION", "clawgent_staging")
DUAL_KB_CARD_DB_PATH = os.getenv(
    "DUAL_KB_CARD_DB_PATH", os.path.join(WORKSPACE_DIR, "knowledge_cards.sqlite3"))
# 人工审核单导出目录（晋升候选 / 冲突裁决）
DUAL_KB_REVIEW_DIR = os.getenv("DUAL_KB_REVIEW_DIR", os.path.join(WORKSPACE_DIR, "review"))

# 三级准入漏斗（写路径）
DUAL_KB_MIN_INDEPENDENT_SOURCES = int(os.getenv("DUAL_KB_MIN_INDEPENDENT_SOURCES", "2"))
# 内容指纹聚类（防多站转载同源错文伪造多域名穿透 Stage 1）
DUAL_KB_SOURCE_SIM_THRESHOLD = float(os.getenv("DUAL_KB_SOURCE_SIM_THRESHOLD", "0.75"))
DUAL_KB_FINGERPRINT_MIN_CHARS = int(os.getenv("DUAL_KB_FINGERPRINT_MIN_CHARS", "15"))
# 信源权威加权最低分（权威/学术 1.5、厂商手册 1.2、常规网页 1.0、转载自媒体/文库 0.5）
DUAL_KB_MIN_WEIGHTED_SOURCES = float(os.getenv("DUAL_KB_MIN_WEIGHTED_SOURCES", "2.0"))
DUAL_KB_MIN_CONFIDENCE = float(os.getenv("DUAL_KB_MIN_CONFIDENCE", "0.85"))
# 工科场景强制要求工况边界条件；关掉后非工科领域也可入库
DUAL_KB_REQUIRE_BOUNDARY = os.getenv("DUAL_KB_REQUIRE_BOUNDARY", "true").lower() == "true"
DUAL_KB_GOLDEN_COVER_THRESHOLD = float(os.getenv("DUAL_KB_GOLDEN_COVER_THRESHOLD", "0.88"))
DUAL_KB_STAGING_DEDUP_THRESHOLD = float(os.getenv("DUAL_KB_STAGING_DEDUP_THRESHOLD", "0.90"))
DUAL_KB_TTL_DAYS = int(os.getenv("DUAL_KB_TTL_DAYS", "60"))
DUAL_KB_TTL_EXTEND_DAYS = int(os.getenv("DUAL_KB_TTL_EXTEND_DAYS", "30"))

# 读路径：权威度、时间衰减与工况硬过滤
DUAL_KB_ALPHA_STAGING = float(os.getenv("DUAL_KB_ALPHA_STAGING", "0.85"))
DUAL_KB_DECAY_LAMBDA = float(os.getenv("DUAL_KB_DECAY_LAMBDA", "0.01"))
DUAL_KB_RETRIEVE_TOP_K = int(os.getenv("DUAL_KB_RETRIEVE_TOP_K", "3"))
DUAL_KB_RRF_K = int(os.getenv("DUAL_KB_RRF_K", "60"))
# 已晋升黄金卡快筛阈值（相似度 >= 阈值且工况硬校验通过时可直接复用）
DUAL_KB_FAST_MATCH_THRESHOLD = float(os.getenv("DUAL_KB_FAST_MATCH_THRESHOLD", "0.93"))
# 工况边界读前硬过滤：drop（直接剔除越界卡片）| downgrade（大幅降权并显式标越界警告）
DUAL_KB_BOUNDARY_FILTER_ENABLED = os.getenv("DUAL_KB_BOUNDARY_FILTER_ENABLED", "true").lower() == "true"
DUAL_KB_BOUNDARY_MISMATCH_MODE = os.getenv("DUAL_KB_BOUNDARY_MISMATCH_MODE", "drop").lower()
DUAL_KB_BOUNDARY_MISMATCH_PENALTY = float(os.getenv("DUAL_KB_BOUNDARY_MISMATCH_PENALTY", "0.3"))

# 生命周期治理
DUAL_KB_PROMOTE_MIN_HITS = int(os.getenv("DUAL_KB_PROMOTE_MIN_HITS", "5"))
DUAL_KB_PROMOTE_MIN_SOURCES = int(os.getenv("DUAL_KB_PROMOTE_MIN_SOURCES", "3"))
DUAL_KB_EVICT_MAX_HITS = int(os.getenv("DUAL_KB_EVICT_MAX_HITS", "2"))

# 旁路回写：并发与墙钟上限（毫秒不计，秒计）
DUAL_KB_MAX_WRITEBACK_WORKERS = int(os.getenv("DUAL_KB_MAX_WRITEBACK_WORKERS", "2"))
DUAL_KB_WRITEBACK_TIMEOUT = float(os.getenv("DUAL_KB_WRITEBACK_TIMEOUT", "300"))
DUAL_KB_LLM_TIMEOUT = float(os.getenv("DUAL_KB_LLM_TIMEOUT", "60"))

# ==================== 审计与可观测性 ====================
# 审计总开关：关闭后不写任何审计事件（业务行为不变）
AUDIT_ENABLED = os.getenv("AUDIT_ENABLED", "true").lower() == "true"
# 审计日志目录：与现有行为审计日志一致，JSONL 按 thread_id 分文件
AUDIT_LOG_DIR = os.getenv("AUDIT_LOG_DIR", os.path.join(PROJECT_ROOT, "logs"))
# Dashboard 只读索引（SQLite，仅用于查询加速；不是业务状态源）
AUDIT_INDEX_PATH = os.getenv("AUDIT_INDEX_PATH", os.path.join(AUDIT_LOG_DIR, "audit_index.sqlite"))
# 本地 Dashboard 服务
DASHBOARD_HOST = os.getenv("DASHBOARD_HOST", "127.0.0.1")
DASHBOARD_PORT = int(os.getenv("DASHBOARD_PORT", "8765"))

# 学术检索 MCP servers（原生 MCP 接入）。为空则退化为无学术源。
# 配置示例见 .env.example；键为 server 名，值为 langchain-mcp-adapters 的 connection dict。
ACADEMIC_MCP_ENABLED = os.getenv("ACADEMIC_MCP_ENABLED", "false").lower() == "true"
SEMANTIC_SCHOLAR_API_KEY = os.getenv("SEMANTIC_SCHOLAR_API_KEY", "")
PUBMED_API_KEY = os.getenv("PUBMED_API_KEY", "")

for d in [WORKSPACE_DIR, MEMORY_DIR, PERSONAS_DIR, SCRIPTS_DIR, OFFICE_DIR, SKILLS_DIR, KB_UPLOAD_DIR, KB_INDEX_DIR, AUDIT_LOG_DIR, DUAL_KB_REVIEW_DIR]:
    os.makedirs(d, exist_ok=True)

print(f"[Config] Workspace ready: {WORKSPACE_DIR}")