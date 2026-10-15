"""融合层召回评测（规划文档里 pending 的 test_recall_eval.py）。

两种跑法，指标函数（recall_at_k / mrr）共用，跑哪种都不用改：

1. 默认：用 tests/eval/retrieval_golden.json 里的合成语料，两条召回路由替代实现打分。
   测得到：双路召回之后「RRF 融合 + 去重 + top-k 截断」这一段的真实代码逻辑。
   测不到：真实召回率。

2. --real：读 workspace/knowledge_base/ 的真实文档灌进 Chroma，用真实的
   SimpleVectorStore 打分。先得满足三件事，缺哪件 checklist 会直接指出来：
     a. 依赖装齐：langchain-openai / langchain-chroma / chromadb / jieba / rank-bm25
     b. 配好 RAG_EMBEDDING_API_KEY（config.py:27，通常写在项目根目录 .env）
     c. 语料够大：文档至少 3 份，且切出来的父块数要明显多于 top-k，
        否则 Recall@k 恒等于 1.0，这张表读不出差别
   另外 cases 里的 gold 要换成真实文档产出的 chunk_id，
   用 `python tests/test_recall_eval.py ids` 可以列出来抄。
"""

import importlib.util
import json
import os
import re
import sys
import unittest
from types import ModuleType

# --- 与 test_rag_badcase.py 相同的最小 stub（service.py 只需要这几个第三方符号）---


class _ScriptedChain:
    def __init__(self, llm):
        self._llm = llm

    def invoke(self, payload):
        return ""


class _ScriptedLLM:
    def next_text(self):
        return ""

    def __or__(self, _o):
        return _ScriptedChain(self)

    def __ror__(self, _o):
        return _ScriptedChain(self)


# --- 真实召回开关：走 --real 时下面的假模块一律不注册，否则 langchain 会拿到 stub ---
REAL = "--real" in sys.argv
if REAL:
    sys.argv.remove("--real")

# --corpus <dir>：评测用哪个目录的语料。不给就用业务的 workspace/knowledge_base
REAL_CORPUS = None
if "--corpus" in sys.argv:
    _i = sys.argv.index("--corpus")
    if _i + 1 < len(sys.argv):
        REAL_CORPUS = sys.argv[_i + 1]
        del sys.argv[_i:_i + 2]
    else:
        print("--corpus 后面要跟目录，例如：--corpus docs")
        raise SystemExit(2)

# --golden <file>：用哪份标注集。默认 retrieval_golden.json（合成语料那一份）
GOLDEN_FILE = None
if "--golden" in sys.argv:
    _i = sys.argv.index("--golden")
    if _i + 1 < len(sys.argv):
        GOLDEN_FILE = sys.argv[_i + 1]
        del sys.argv[_i:_i + 2]
    else:
        print("--golden 后面要跟标注集文件名")
        raise SystemExit(2)

# --offline-embed：用 Chroma 自带的模型，不花一分钱，也不调外部 API
OFFLINE_EMBED = "--offline-embed" in sys.argv
if OFFLINE_EMBED:
    sys.argv.remove("--offline-embed")

# --legacy：退回改动前的口径（旧的 markdown 清洗 + 按字符硬切），用来做 A/B
LEGACY = "--legacy" in sys.argv
if LEGACY:
    sys.argv.remove("--legacy")

LEGACY_LOAD = LEGACY or "--legacy-load" in sys.argv
LEGACY_CHUNK = LEGACY or "--legacy-chunk" in sys.argv
for _f in ("--legacy-load", "--legacy-chunk"):
    if _f in sys.argv:
        sys.argv.remove(_f)

# --wbm25 <float> / --wvec <float>：调 RRF 两路权重
_RRF_OVERRIDE = {}
for _flag, _key in (("--wbm25", "bm25"), ("--wvec", "vector")):
    if _flag in sys.argv:
        _i = sys.argv.index(_flag)
        if _i + 1 >= len(sys.argv):
            print(_flag + " 后面要跟一个数，例如：--wbm25 1.5")
            raise SystemExit(2)
        try:
            _RRF_OVERRIDE[_key] = float(sys.argv[_i + 1])
        except ValueError:
            print(_flag + " 的值得是数字")
            raise SystemExit(2)
        del sys.argv[_i:_i + 2]

REAL_DEPS = [
    ("langchain_openai", "pip install langchain-openai"),
    ("langchain_chroma", "pip install langchain-chroma"),
    ("chromadb", "pip install chromadb"),
    ("jieba", "pip install jieba"),
    ("rank_bm25", "pip install rank-bm25"),
]


def check_real_deps():
    """依赖必须在 import service.py 之前查，否则会在加载期直接 ModuleNotFoundError。"""
    missing = []
    for name, cmd in REAL_DEPS:
        try:
            importlib.import_module(name)
        except Exception:
            missing.append((name, cmd))
    if missing:
        print("=" * 64)
        print("跑不了真实召回，依赖没装齐：")
        print("=" * 64)
        for name, cmd in missing:
            print("   %-16s %s" % (name, cmd))
        print()
        print("只想先看融合层逻辑：python tests/test_recall_eval.py report")
        raise SystemExit(2)


def _mod(name, **attrs):
    m = ModuleType(name)
    for k, v in attrs.items():
        setattr(m, k, v)
    sys.modules[name] = m
    return m


if not REAL:
    _mod("langchain_openai", ChatOpenAI=lambda **_kw: _ScriptedLLM(),
         OpenAIEmbeddings=lambda **_kw: object())
    _mod("langchain_core")
    _mod("langchain_core.documents", Document=object)
    _mod("langchain_core.prompts",
         ChatPromptTemplate=type("T", (), {"from_template": staticmethod(lambda *_a, **_k: object())}))
    _mod("langchain_core.output_parsers", StrOutputParser=lambda *_a: object())
    _mod("langchain_chroma", Chroma=lambda **_kw: object())
    _mod("jieba", cut=lambda s: list(s))
    _mod("rank_bm25", BM25Okapi=lambda *a, **k: object())
    _mod("requests", post=lambda *a, **k: (_ for _ in ()).throw(RuntimeError("down")))
else:
    # 真实模式：先把真包清出 sys.modules 里可能残留的 stub，再让业务代码自己去 import
    for _n in ("langchain_openai", "langchain_core.documents", "langchain_chroma",
               "jieba", "rank_bm25", "requests"):
        sys.modules.pop(_n, None)

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.join(_HERE, "..")
_CORE = os.path.join(_ROOT, "clawgent", "core")
_RAG = os.path.join(_CORE, "rag")


def _load(name, path, parent=None):
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec)
    if parent is not None:
        setattr(parent, name.rsplit(".", 1)[-1], m)
    sys.modules[name] = m
    spec.loader.exec_module(m)
    return m


_cl = ModuleType("clawgent")
_cl.__path__ = [os.path.join(_ROOT, "clawgent")]
sys.modules["clawgent"] = _cl
_co = ModuleType("clawgent.core")
_co.__path__ = [_CORE]
sys.modules["clawgent.core"] = _co
_cl.core = _co
_pkg = ModuleType("clawgent.core.rag")
_pkg.__path__ = [_RAG]
sys.modules["clawgent.core.rag"] = _pkg
_co.rag = _pkg

config = _load("clawgent.core.config", os.path.join(_CORE, "config.py"), _co)

# 拦在加载 service.py 之前：它一上来就 import langchain_openai
if REAL:
    check_real_deps()

_load("clawgent.core.audit", os.path.join(_CORE, "audit.py"), _co)
reliability_mod = _load("clawgent.core.rag.reliability",
                        os.path.join(_RAG, "reliability.py"), _pkg)
_load("clawgent.core.rag.retrieval_decision", os.path.join(_RAG, "retrieval_decision.py"), _pkg)
service_mod = _load("clawgent.core.rag.service", os.path.join(_RAG, "service.py"), _pkg)

# 评测不关心审计：只关掉本文件加载出来的这两个对象的出口，不改全局 audit.emit
_noop = lambda *_a, **_kw: None
reliability_mod._audit = _noop
service_mod.emit = _noop

KnowledgeBaseService = service_mod.KnowledgeBaseService

# ---------------------------------------------------------------------------
# 语料与标注集：都放在数据文件里，换数据不改这个脚本
# ---------------------------------------------------------------------------

EVAL_FILE = GOLDEN_FILE or os.path.join(_HERE, "eval", "retrieval_golden.json")
if GOLDEN_FILE and not os.path.isabs(EVAL_FILE):
    EVAL_FILE = os.path.join(_HERE, "eval", GOLDEN_FILE)


def load_eval_set():
    """从 tests/eval/retrieval_golden.json 读语料与标注。"""
    if not os.path.exists(EVAL_FILE):
        raise SystemExit(
            "找不到标注集：%s\n"
            "语料和标注是这个评测的数据，不在脚本里硬编码。" % EVAL_FILE)
    with open(EVAL_FILE, encoding="utf-8") as f:
        data = json.load(f)
    # --real 模式下语料来自 --corpus 指定的目录，标注集里不需要再带 corpus
    corpus = [(c["id"], c["text"]) for c in data.get("corpus", [])]
    cases = data.get("cases", [])
    if not cases:
        raise SystemExit("标注集 %s 里 cases 是空的" % EVAL_FILE)
    if not corpus and not REAL:
        raise SystemExit("标注集 %s 里 corpus 是空的" % EVAL_FILE)
    # gold 允许两种写法：写死父块 id，或写一段锚点文字（--real 下由 resolve_gold 换算成 id）
    missing = [c["query"] for c in cases
               if "gold" not in c and not c.get("gold_match")]
    if missing:
        raise SystemExit(
            "标注集里有 %d 条既没写 gold 也没写 gold_match：%s"
            % (len(missing), "、".join(missing[:3])))
    known_ids = dict(corpus)
    missing_ids = [c["query"] for c in cases
                   if c.get("gold") and c["gold"] not in known_ids and not REAL]
    if missing_ids:
        raise SystemExit(
            "标注集里有 %d 条 gold 在 corpus 中对不上：%s" % (len(missing_ids), "、".join(missing_ids[:3])))
    return corpus, cases


CORPUS, GOLDEN = load_eval_set()

TOP_K = 5

# service.search() 在第 207 行固定返回 top_k*2 条（留给下游 Self-RAG/CRAG 去筛），
# 所以单路也要取同样多条候选，三者才在同一个候选池里比 Recall@5。
# 只给单路传 top_k 的话，它的候选池正好等于判定窗口，等于白送它一波胜率。
CAND_TOP_K = TOP_K * 2

# ---------------------------------------------------------------------------
# 两条召回路径的替代实现：刻意让它们的失效模式互补
# ---------------------------------------------------------------------------

SYNONYMS = {
    "报销": ["报销", "返还", "花销"],
    "花销": ["花销", "报销", "费用"],
    "出差": ["出差", "差旅", "公差"],
    "差旅": ["差旅", "出差"],
    "查询": ["查询", "查看", "检索"],
    "返还": ["返还", "报销"],
    "调休": ["调休", "补休"],
    "之后": ["之后", "后"],
    "怎么": ["怎么", "如何"],
    "如何": ["如何", "怎么"],
    "交通工具": ["交通工具", "交通"],
}

# 停用词：两条路径都不参与打分（真实分词器也会去掉），否则「怎么/的」到处都能匹配
STOPWORDS = {"怎么", "如何", "的", "了", "是", "需要", "要", "什么", "请", "可以", "选"}

# 分词词表：本机没装 jieba，用一个小词表做最大匹配切分作为替代
VOCAB = set(STOPWORDS)
for _k, _vs in SYNONYMS.items():
    VOCAB.add(_k)
    VOCAB.update(_vs)
VOCAB.update({
    "流程", "员工", "填写", "费用", "附上", "发票", "原件", "签字", "财务", "部门", "负责人",
    "材料", "住宿", "城市", "每晚", "不超过", "高铁", "飞机", "经济舱", "报备", "标准",
    "请假", "提前", "提交", "申请", "三天", "以内", "直属", "主管", "审批", "总监", "权限",
    "开具", "抬头", "使用", "公司", "全称", "税号", "代码", "个人", "受理",
    "异地", "就医", "备案", "编号", "参保", "经办", "机构", "窗口", "办理", "进度",
    "体检", "每年", "十月", "人力资源部", "预约", "承担",
    "加班", "三个月", "逾期", "作废", "办公用品", "领用", "每月", "每人", "额度", "超额",
    "书面", "说明", "合同", "盖章", "法务", "上传", "扫描件", "审批单",
    "门禁卡", "遗失", "报失", "补办", "工本费", "工资", "代扣",
    "借款", "月薪", "还款", "期限", "考勤", "异常", "最后", "工作日", "漏打卡", "申诉",
    "设备型号", "保修期", "三年", "人为损坏", "保修", "范围",
})

_CODE_RE = re.compile(r"^[A-Za-z]*-?\d+$")


def _terms(text):
    """切词：ASCII 编号整体保留；中文串用最大匹配，匹配不上的按单字兜底。"""
    out = []
    for run in re.findall(r"[\u4e00-\u9fff]+|[A-Za-z0-9][A-Za-z0-9-]*", text or ""):
        if re.match(r"^[A-Za-z0-9]", run):
            out.append(run)
            continue
        i = 0
        while i < len(run):
            for L in range(min(6, len(run) - i), 1, -1):
                if run[i:i + L] in VOCAB:
                    out.append(run[i:i + L])
                    i += L
                    break
            else:
                out.append(run[i])
                i += 1
    return [t for t in out if t and t not in STOPWORDS]


class _LexicalPath:
    """模拟词频路（BM25）：只认字面的词是否出现，出现次数越多分越高。"""

    def __init__(self, corpus):
        self.corpus = corpus

    def __call__(self, query, top_k):
        qs = _terms(query)
        scored = []
        for cid, text in self.corpus:
            score = sum(text.count(t) for t in qs)
            if score > 0:
                scored.append((score, cid))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return scored[:top_k]


class _SemanticPath:
    """模拟向量路：认同义词（所以能召回改写过的说法），但对纯编号这类无语义串不敏感。"""

    def __init__(self, corpus):
        self.corpus = corpus

    def __call__(self, query, top_k):
        qs = _terms(query)
        scored = []
        for cid, text in self.corpus:
            score = 0
            for t in qs:
                if _CODE_RE.match(t):
                    continue  # 纯编号/型号：向量模型通常给不出有效语义
                alts = SYNONYMS.get(t, [t])
                if any(a in text for a in alts):
                    score += 1
            if score > 0:
                scored.append((score, cid))
        scored.sort(key=lambda x: (-x[0], x[1]))
        return scored[:top_k]


class _FakeDualStore:
    """把两条替代路径接成 service.search() 期望的 store 接口。"""

    def __init__(self, corpus):
        self.corpus = corpus
        self._lex = _LexicalPath(corpus)
        self._sem = _SemanticPath(corpus)
        self._text = dict(corpus)

    def search(self, query, top_k=None):  # 向量路
        k = top_k or TOP_K
        return [{"chunk_id": cid, "document_name": "制度.txt",
                 "text": self._text[cid], "score": float(sc)}
                for sc, cid in self._sem(query, k)]

    def bm25_search(self, query, top_k=None):  # 词频路
        k = top_k or TOP_K
        return [{"chunk_id": cid, "document_name": "制度.txt",
                 "text": self._text[cid], "score": float(sc)}
                for sc, cid in self._lex(query, k)]


# ---------------------------------------------------------------------------
# 指标
# ---------------------------------------------------------------------------

def ids_of(docs):
    return [d["chunk_id"] for d in docs]


def pad_cjk(s, width):
    """按终端显示宽度补空格：中文一个字占两格，只按字符数补会对不齐。"""
    w = sum(2 if ord(c) > 0x2E7F else 1 for c in s)
    return s + " " * max(0, width - w)


def recall_at_k(retrieved, gold, k):
    return 1.0 if gold in retrieved[:k] else 0.0


def mrr(retrieved, gold):
    for i, cid in enumerate(retrieved):
        if cid == gold:
            return 1.0 / (i + 1)
    return 0.0


# ---------------------------------------------------------------------------
# 真实召回模式（--real）：换成 SimpleVectorStore + 真实 embedding
# ---------------------------------------------------------------------------

# 片段数至少是 top-k 的这么多倍，Recall@k 才读得出差别
MIN_CHUNKS_PER_K = 4


SUPPORTED_SUFFIX = {".txt", ".md", ".markdown", ".pdf"}


def list_corpus_files(upload_dir):
    if not os.path.isdir(upload_dir):
        return []
    return sorted(n for n in os.listdir(upload_dir)
                  if os.path.isfile(os.path.join(upload_dir, n))
                  and os.path.splitext(n)[1].lower() in SUPPORTED_SUFFIX)


def corpus_dir():
    """评测语料目录：--corpus 指定优先，否则用业务的 knowledge_base。"""
    if REAL_CORPUS:
        base = REAL_CORPUS if os.path.isabs(REAL_CORPUS) else os.path.join(_ROOT, REAL_CORPUS)
        return os.path.normpath(base)
    return str(config.KB_UPLOAD_DIR)


def check_embedding_key():
    """Key 光「非空」不够，得真能调通。一个两字的请求探过去，401/402 当场报出来。

    不探的话，缺 Key 的表现是灌了几百个切片之后才在 embed 那一步炸，很难判断是
    Key 的问题还是网络的问题。"""
    from openai import OpenAI
    try:
        client = OpenAI(api_key=config.RAG_EMBEDDING_API_KEY,
                        base_url=config.RAG_EMBEDDING_BASE_URL)
        client.embeddings.create(model=config.RAG_EMBEDDING_MODEL, input=["连通性检查"])
        return None
    except Exception as e:
        msg = str(e)
        low = msg.lower()
        if "402" in msg or "balance" in low or "insufficient" in low:
            return ("embedding 账号余额不足（HTTP 402）。\n"
                    "   Key 本身是配了的（config.py:27），是这个账号没钱了：\n"
                    "   服务端 %s  模型 %s\n"
                    "   充值或更换 Key 之后重跑即可，其余都不缺。"
                    % (config.RAG_EMBEDDING_BASE_URL, config.RAG_EMBEDDING_MODEL))
        if "401" in msg or "unauthorized" in low:
            return ("embedding Key 无效（HTTP 401）：config.py:27 的 "
                    "RAG_EMBEDDING_API_KEY 不对或已过期")
        return "embedding 调不通：%s" % msg[:220]


def check_real_ready():
    """跑真实召回前的自检：依赖之外再查 Key 连通性和语料，缺什么列成清单再退出。"""
    check_real_deps()
    problems = []

    if not OFFLINE_EMBED:
        err = check_embedding_key()
        if err:
            problems.append(err)

    target = corpus_dir()
    if not os.path.isdir(target):
        problems.append("语料目录不存在：%s" % target)
        docs = []
    else:
        docs = list_corpus_files(target)
    if len(docs) < 3:
        problems.append(
            "语料不够：%s 下只有 %d 份可读文档（%s）。\n"
            "   文档太少时切出的父块（每块 512 字）撑不起 Recall@%d，指标会一直是 1.0，读不出差别。"
            % (target, len(docs), "、".join(docs) or "空", TOP_K))

    if problems:
        print("=" * 64)
        print("跑不了真实召回，下面几件事得先办：")
        print("=" * 64)
        for i, p in enumerate(problems, 1):
            print("%d) %s" % (i, p))
            print()
        print("换一批语料试试：python tests/test_recall_eval.py report --real --corpus docs")
        print("只想先看融合层逻辑：python tests/test_recall_eval.py report")
        raise SystemExit(2)
    return docs


class _RankedDualStore:
    """按指定排名喂两路结果，用来验证 RRF 融合的排序性质（不依赖语料和 embedding）。"""

    def __init__(self, vec_ids, bm_ids):
        self._vec = vec_ids
        self._bm = bm_ids

    @staticmethod
    def _pack(ids):
        return [{"chunk_id": i, "text": "", "score": 1.0} for i in ids]

    def search(self, query, top_k=None):
        return self._pack(self._vec[:top_k or CAND_TOP_K])

    def bm25_search(self, query, top_k=None):
        return self._pack(self._bm[:top_k or CAND_TOP_K])


class _RealStoreAdapter:
    """把 SimpleVectorStore 的返回值规整成和 _FakeDualStore 一样的字段。"""

    def __init__(self, store):
        self._store = store

    def search(self, query, top_k=None):
        return self._norm(self._store.search(query, top_k or TOP_K))

    def bm25_search(self, query, top_k=None):
        return self._norm(self._store.bm25_search(query, top_k or TOP_K))

    @staticmethod
    def _norm(docs):
        out = []
        for d in docs or []:
            if not isinstance(d, dict):
                continue
            item = dict(d)
            item["chunk_id"] = d.get("chunk_id") or d.get("parent_chunk_id") or d.get("source") or ""
            out.append(item)
        return out


class _FnEmbeddings:
    """把 chromadb 自带的 embedding 函数包一层，接成 LangChain 的 Embeddings 接口。"""

    def __init__(self, fn):
        self._fn = fn

    def embed_documents(self, texts):
        return self._fn(list(texts))

    def embed_query(self, text):
        return self._fn([text])[0]


def _swap_offline_embeddings(vs, store):
    """换成 Chroma 自带的 DefaultEmbeddingFunction（all-MiniLM-L6-v2，本机已缓存）。

    它是英文模型，跑中文语义质量明显低于 bge-large-zh，所以只用来验证整条链路
    通不通（切块 → 灌 Chroma → 向量路 + BM25 → RRF 融合），不能当成系统真实召回率。
    """
    from chromadb.utils import embedding_functions
    ef = _FnEmbeddings(embedding_functions.DefaultEmbeddingFunction())
    store.embeddings = ef
    store.vector_store = vs.Chroma(collection_name="clawgent_knowledge",
                                   embedding_function=ef,
                                   persist_directory=str(store.index_dir))
    store._parent_store = vs.Chroma(collection_name="clawgent_parents",
                                    embedding_function=ef,
                                    persist_directory=str(store.index_dir))


def _apply_eval_config():
    """把命令行给的口径落到 config 模块对象上（只影响本文件加载出来的那份 config）。"""
    if _RRF_OVERRIDE.get("bm25") is not None:
        config.RAG_RRF_WEIGHT_BM25 = _RRF_OVERRIDE["bm25"]
    if _RRF_OVERRIDE.get("vector") is not None:
        config.RAG_RRF_WEIGHT_VECTOR = _RRF_OVERRIDE["vector"]
    return config


def _install_legacy_loader(loader_mod):
    """还原改动前的 markdown 清洗：不开 tables 扩展，DOM 全部用 '\n' 分隔。

    行内代码会被拆到单独一行、表格单元格各占一行、代码块缩进被压掉，
    三个坏处都是这套写法带来的；留着它才能做干净的 A/B。
    """
    def _old_normalize(text):
        text = text.replace('　', ' ')
        text = re.sub(r'\r\n?', '\n', text)
        text = re.sub(r'\n{3,}', '\n\n', text)
        text = re.sub(r'[ \t]{2,}', ' ', text)
        return text.strip()

    def _legacy_load_markdown(self, path):
        from bs4 import BeautifulSoup as _BS
        import markdown as _md
        from pathlib import Path as _Path
        raw = _Path(path).read_text(encoding='utf-8', errors='ignore')
        html = _md.markdown(raw)
        return _old_normalize(_BS(html, 'html.parser').get_text(separator='\n'))

    loader_mod.DocumentLoader._load_markdown = _legacy_load_markdown


def build_real_store():
    """灌库：把 corpus_dir() 下的文档切块写进 Chroma，返回 store 与其统计。"""
    vs = _load("clawgent.core.rag.vector_store",
               os.path.join(_RAG, "vector_store.py"), _pkg)
    _apply_eval_config()
    if LEGACY_CHUNK:
        config.RAG_STRUCTURED_CHUNKING = False
        config.RAG_HEADING_CONTEXT = False
    if LEGACY_LOAD:
        loader_mod = _load("clawgent.core.rag.loader",
                           os.path.join(_RAG, "loader.py"), _pkg)
        _install_legacy_loader(loader_mod)
    store = vs.SimpleVectorStore()
    if OFFLINE_EMBED:
        _swap_offline_embeddings(vs, store)
    store.add_documents_from_folder(corpus_dir())
    return _RealStoreAdapter(store), store.stats()


def parent_texts(store):
    """取出所有父块的正文，用来把标注集里的文字锚点换算成父块 id。"""
    inner = getattr(store, "_store", store)
    collection = inner._parent_store._collection
    data = collection.get(include=["metadatas"])
    out = {}
    for cid, meta in zip(data.get("ids", []), data.get("metadatas", []) or []):
        out[cid] = (meta or {}).get("raw_text", "")
    return out


def resolve_gold(cases, store):
    """标注集支持两种 gold：写死父块 id，或写一段锚点文字 gold_match。

    用锚点的好处是重切 Mission 一次的责任不受影响 —— 改切片策略之后不用重新对编号。
    锚点在多个父块都出现时会报错，避免糊弄过去。
    """
    texts = parent_texts(store)
    out, bad = [], []
    for c in cases:
        if c.get("gold") and c["gold"] in texts:
            out.append(c)
            continue
        anchor = c.get("gold_match")
        if not anchor:
            bad.append("%s（既没有可用 gold，也没有 gold_match）" % c["query"])
            continue
        hit = sorted(k for k, v in texts.items() if anchor in v)
        if len(hit) > 1:
            bad.append("%s（锚点 `%s` 命中 %d 个父块，换个更细的锚点）" % (c["query"], anchor, len(hit)))
            continue
        if not hit:
            bad.append("%s（锚点 `%s` 在任何父块里都没找到）" % (c["query"], anchor))
            continue
        nc = dict(c)
        nc["gold"] = hit[0]
        out.append(nc)
    if bad:
        raise SystemExit("标注集里 %d 条对不上，先修：\n  %s" % (len(bad), "\n  ".join(bad)))
    for i, c in enumerate(cases):
        c.pop("gold", None)
        c.update({"gold": out[i]["gold"]})
    return cases


def check_discrimination(stats):
    """片段少到 Recall@k 必然为 1 时把话说破，别让人误读这张表。"""
    n = int(stats.get("total_parent_chunks") or 0)
    need = TOP_K * MIN_CHUNKS_PER_K
    if n <= TOP_K:
        print("停一下：父块只有 %d 个，比 top-k=%d 还少。Recall@%d 必然是 1.0，这张表没有意义。"
              % (n, TOP_K, TOP_K))
        raise SystemExit(3)
    if n < need:
        print("警告：父块 %d 个，少于 top-k 的 %d 倍（%d）。Recall@%d 会偏高，区分度不足。\n"
              % (n, MIN_CHUNKS_PER_K, need, TOP_K))
    return n


def _svc(corpus=CORPUS, real=False):
    if real:
        store, stats = build_real_store()
        resolve_gold(GOLDEN, store)
    else:
        store, stats = _FakeDualStore(corpus), None
    svc = object.__new__(KnowledgeBaseService)
    svc.store = store
    svc.synonyms = {}
    # 策略评估不参与：评测只跑融合层，直接给「不扩写不分解」
    svc._assess_query = lambda q: {"expand": False, "decompose": False, "sub_queries": []}
    svc.eval_stats = stats
    return svc


class TestFusionRecall(unittest.TestCase):

    def setUp(self):
        self.svc = _svc(real=REAL)
        self.store = self.svc.store

    def _fused(self, query, top_k=TOP_K):
        return self.svc.search(query, top_k=top_k)

    def test_fused_result_has_no_duplicate_chunk_ids(self):
        for case in GOLDEN:
            got = ids_of(self._fused(case["query"]))
            self.assertEqual(len(got), len(set(got)), f"ID 重复: {case['query']}")

    def test_fused_recall_is_no_worse_than_either_single_path(self):
        """融合的基础收益：任意一路召回到的，融合结果里必须还在。"""
        for case in GOLDEN:
            q, gold = case["query"], case["gold"]
            vec = ids_of(self.store.search(q, TOP_K))
            bm = ids_of(self.store.bm25_search(q, TOP_K))
            fused = ids_of(self._fused(q))
            if gold in vec or gold in bm:
                self.assertIn(gold, fused,
                              f"「{q}」某单路命中了 {gold}，融合后却丢了")

    def test_paraphrase_query_is_recovered(self):
        """同义改写：词频路直接漏掉，靠语义路补回来——这是必须双路召回的理由。"""
        case = next(c for c in GOLDEN if c["query"] == "出差交通工具怎么选")
        bm = ids_of(self.store.bm25_search(case["query"], TOP_K))
        fused = ids_of(self._fused(case["query"]))
        self.assertNotIn(case["gold"], bm, "前提失效：这次词频路本该漏掉它")
        self.assertIn(case["gold"], fused)

    def test_code_query_is_recovered(self):
        """带编号的查询：语义路会把编号当噪声，靠词频路补回来。"""
        case = next(c for c in GOLDEN if c["query"] == "X-9920")
        vec = ids_of(self.store.search(case["query"], TOP_K))
        fused = ids_of(self._fused(case["query"]))
        self.assertNotIn(case["gold"], vec, "前提失效：这次语义路本该漏掉它")
        self.assertIn(case["gold"], fused)

    def test_topk_is_bounded(self):
        got = ids_of(self._fused("报销 流程", top_k=3))
        self.assertLessEqual(len(got), 3 * 2)

    def test_rrf_demotes_single_path_hit(self):
        """RRF 的固有代价：只在一路命中的片段，会被两路都命中的甩到后面。

        跑真实语料时撞到过：有一条查询的正确父块在 BM25 排第 1，融合后掉到第 9，
        因为 1/(60+rank) 是累加的，两路都有分自然压过只有一路有分的。
        这条用例把它变成可执行的事实，见 badcase 文档里「融合压过单路榜首」一类。
        """
        svc = object.__new__(KnowledgeBaseService)
        svc.store = _RankedDualStore(["A", "C", "B"], ["D", "B", "E"])
        svc.synonyms = {}
        svc._assess_query = lambda q: {"expand": False, "decompose": False, "sub_queries": []}
        order = [d["chunk_id"] for d in svc.search("任意查询", top_k=TOP_K)]

        # A 只在向量路排第 1，得分 1/61；B 在两路都排第 3，得分 2/63 —— B 更高
        self.assertLess(order.index("B"), order.index("A"),
                        "两路都命中的 B 排在只在一路命中的 A 之前，这就是单路榜首可能被挤下去的原因")
        self.assertIn("A", order, "被挤到后面不等于丢掉，A 仍在返回结果里")


def report(real=False):
    """跑一遍标注集并打印对比表；`python tests/test_recall_eval.py report` 可直接看。"""
    if real:
        check_real_ready()
    s = _svc(real=real)
    store = s.store
    if real:
        st = s.eval_stats
        check_discrimination(st)
        if OFFLINE_EMBED:
            print("!!! embedding 用的是 all-MiniLM-L6-v2（Chroma 自带，英文模型），\n"
                  "    跑中文语义远不如生产上的 bge-large-zh。这张表只能看链路通不通，\n"
                  "    低端这个数字不代表系统的真实召回率。\n")
        print("语料：%s" % corpus_dir())
        print("文档 %d 份，子切片 %d，父块 %d，标注样例 %d 条\n"
              % (st.get("total_documents", 0), st.get("total_child_chunks", 0),
                 st.get("total_parent_chunks", 0), len(GOLDEN)))
        print(pad_cjk("查询", 30) + pad_cjk("语义路", 10) + pad_cjk("词频路", 10) + "融合")
        print("-" * 60)
    tot = {"vec": 0.0, "bm": 0.0, "fused": 0.0}
    for case in GOLDEN:
        q, gold = case["query"], case["gold"]
        vec = ids_of(store.search(q, CAND_TOP_K))
        bm = ids_of(store.bm25_search(q, CAND_TOP_K))
        fused = ids_of(s.search(q, TOP_K))
        rv, rb, rf = recall_at_k(vec, gold, TOP_K), recall_at_k(bm, gold, TOP_K), recall_at_k(fused, gold, TOP_K)
        tot["vec"] += rv
        tot["bm"] += rb
        tot["fused"] += rf
        print(pad_cjk(q[:14], 30) + pad_cjk("%.2f" % rv, 10) + pad_cjk("%.2f" % rb, 10) + "%.2f" % rf)
    n = len(GOLDEN)
    print("-" * 60)
    print(pad_cjk("Recall@%d 均值" % TOP_K, 30)
          + pad_cjk("%.3f" % (tot["vec"] / n), 10)
          + pad_cjk("%.3f" % (tot["bm"] / n), 10)
          + "%.3f" % (tot["fused"] / n))
    print()
    print(pad_cjk("MRR 均值", 30)
          + pad_cjk("%.3f" % (sum(mrr(ids_of(store.search(c["query"], CAND_TOP_K)), c["gold"]) for c in GOLDEN) / n), 10)
          + pad_cjk("%.3f" % (sum(mrr(ids_of(store.bm25_search(c["query"], CAND_TOP_K)), c["gold"]) for c in GOLDEN) / n), 10)
          + "%.3f" % (sum(mrr(ids_of(s.search(c["query"], TOP_K)), c["gold"]) for c in GOLDEN) / n))
    if tot["fused"] < max(tot["vec"], tot["bm"]):
        print()
        print("注意：融合这一列低于最好的单路，不是评测写错，是 RRF 的固有代价——")
        print("      只在一路排得靠前的片段会被两路都命中的挤到后面。")
        print("      这条性质锁在 test_rrf_demotes_single_path_hit 里。")
    if real:
        print("\n数据来自真实的 Chroma 检索，这个数可以往外说。")
    else:
        print("\n注：两条召回路由替代实现给分（模拟已知失效模式），只用于验证融合层，")
        print("    不能当生产召回率。要真实数字加 --real。")


def show_ids():
    """真实模式下把切出来的片段 id 列出来，好抄进 retrieval_golden.json 的 gold 字段。"""
    check_real_ready()
    store, stats = build_real_store()
    check_discrimination(stats)
    print("文档 %d 份，子切片 %d，父块 %d\n"
          % (stats.get("total_documents", 0),
             stats.get("total_child_chunks", 0),
             stats.get("total_parent_chunks", 0)))
    print("%-36s%-18s%s" % ("chunk_id", "document_name", "内容前 44 字"))
    print("-" * 96)
    col = store._store._parent_store._collection
    res = col.get(include=["documents", "metadatas"])
    metas = res.get("metadatas") or []
    docs = res.get("documents") or []
    for cid, text, meta in zip(res.get("ids") or [], docs, metas):
        name = ((meta or {}).get("document_name") or "")[:16]
        print("%-36s%-18s%s" % (cid, name, (text or "").replace("\n", " ")[:44]))


if __name__ == "__main__":
    args = sys.argv[1:]
    cmd = args[0] if args else ""
    if cmd == "report":
        report(real=REAL)
    elif cmd == "ids":
        show_ids()
    else:
        if REAL:
            check_real_ready()
        unittest.main(verbosity=2)
