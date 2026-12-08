"""知识卡片的 SQLite 元数据存储（冷热双库的关系型一侧）。

选型与 research/store.py 一致：SQLite + WAL + 可重入锁串行化写，零新依赖。
存的是卡片元数据、信源列表、术语映射与冲突裁决队列；向量本身在 Chroma
Staging 集合，两边以 card_id 关联。

失败策略：所有写操作失败只打印，不抛异常。元数据库是旁路，
向量集合写入失败时由调用方回滚卡片状态（见 dual_store 的补偿逻辑）。
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Iterable

from .. import config
from .cards import (
    STATUS_CONFLICT_PENDING,
    STATUS_DISCARDED,
    STATUS_EXPIRED,
    STATUS_PROMOTED,
    STATUS_STAGING,
    CitationSource,
    KnowledgeCard,
)
from .source_dedup import evaluate_independent_sources

SCHEMA = """
CREATE TABLE IF NOT EXISTS knowledge_cards (
    card_id                TEXT PRIMARY KEY,
    standardized_query     TEXT NOT NULL,
    atomic_conclusion      TEXT,
    domain_tags            TEXT,
    boundary_conditions    TEXT,
    status                 TEXT DEFAULT 'STAGING',
    confidence_score       REAL DEFAULT 0.0,
    independent_source_count INTEGER DEFAULT 0,
    hit_count              INTEGER DEFAULT 0,
    negative_feedback      INTEGER DEFAULT 0,
    origin_run_id          TEXT,
    origin_claim_id        TEXT,
    created_at             TEXT,
    expires_at             TEXT,
    promoted_at            TEXT,
    promoted_by            TEXT,
    updated_at             TEXT
);

CREATE TABLE IF NOT EXISTS card_citations (
    card_id        TEXT NOT NULL,
    source_id      TEXT NOT NULL,
    domain         TEXT,
    snippet        TEXT,
    published_date TEXT,
    source_type    TEXT DEFAULT 'web',
    PRIMARY KEY (card_id, source_id)
);

CREATE TABLE IF NOT EXISTS query_aliases (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    alias_query    TEXT NOT NULL,
    golden_doc_id  TEXT,
    created_at     TEXT
);

CREATE TABLE IF NOT EXISTS conflict_audit (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    card_id      TEXT NOT NULL,
    new_card_id  TEXT,
    reason       TEXT,
    status       TEXT DEFAULT 'pending',
    resolution   TEXT,
    created_at   TEXT,
    resolved_at  TEXT
);

CREATE INDEX IF NOT EXISTS idx_cards_status   ON knowledge_cards (status, expires_at);
CREATE INDEX IF NOT EXISTS idx_cards_hits     ON knowledge_cards (status, hit_count);
CREATE INDEX IF NOT EXISTS idx_conflict_state ON conflict_audit (status);
"""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _iso(value: Any) -> str:
    """datetime → ISO 字符串；naive 按 UTC 处理；其余原样转字符串。"""
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.isoformat()
    return str(value or "")


def _json(value: Any, default: Any) -> str:
    if value in (None, "", [], {}):
        return json.dumps(default, ensure_ascii=False)
    if isinstance(value, (list, dict)):
        return json.dumps(value, ensure_ascii=False)
    return str(value)


class KnowledgeCardStore:
    """卡片元数据读写。用法：

        store = KnowledgeCardStore()          # 默认 workspace/knowledge_cards.sqlite3
        store.insert_card(card)
        store.merge_citations_and_extend_ttl(card_id, citations, extra_days=30)
    """

    def __init__(self, db_path: str | None = None, enabled: bool | None = None):
        self._db_path = db_path or config.DUAL_KB_CARD_DB_PATH
        self._enabled = True if enabled is None else enabled
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._last_error = ""

    @property
    def db_path(self) -> str:
        return self._db_path

    @property
    def enabled(self) -> bool:
        return self._enabled

    def _connect(self) -> sqlite3.Connection | None:
        if not self._enabled:
            return None
        if self._conn is not None:
            return self._conn
        try:
            os.makedirs(os.path.dirname(self._db_path), exist_ok=True)
            conn = sqlite3.connect(self._db_path, timeout=15.0, check_same_thread=False)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA busy_timeout=15000")
            conn.executescript(SCHEMA)
            # 兼容历史 SQLite 库：补齐 card_citations.source_type 列
            cols = {
                r[1] for r in conn.execute("PRAGMA table_info(card_citations)").fetchall()
            }
            if "source_type" not in cols:
                conn.execute(
                    "ALTER TABLE card_citations ADD COLUMN source_type TEXT DEFAULT 'web'"
                )
            conn.commit()
            self._conn = conn
            return conn
        except Exception as e:
            self._last_error = f"建库失败: {e}"
            print(f"[KnowledgeCardStore] {self._last_error}")
            self._enabled = False
            return None

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None

    def _execute(self, sql: str, params: tuple = ()) -> int:
        conn = self._connect()
        if conn is None:
            return 0
        with self._lock:
            try:
                cur = conn.execute(sql, params)
                conn.commit()
                return cur.rowcount or 0
            except Exception as e:
                self._last_error = f"执行失败: {e}"
                print(f"[KnowledgeCardStore] {self._last_error}")
                return 0

    def _query(self, sql: str, params: tuple = ()) -> list[dict]:
        conn = self._connect()
        if conn is None:
            return []
        try:
            conn.row_factory = sqlite3.Row
            cur = conn.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]
        except Exception as e:
            print(f"[KnowledgeCardStore] 查询失败: {e}")
            return []

    # ---- 写：卡片 ----

    def insert_card(self, card: KnowledgeCard) -> bool:
        """插入或更新卡片本体（citations 由 replace_citations 单独维护）。"""
        ok = self._execute(
            "INSERT INTO knowledge_cards (card_id, standardized_query, atomic_conclusion,"
            " domain_tags, boundary_conditions, status, confidence_score,"
            " independent_source_count, hit_count, negative_feedback, origin_run_id,"
            " origin_claim_id, created_at, expires_at, promoted_at, promoted_by, updated_at)"
            " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(card_id) DO UPDATE SET "
            "standardized_query=excluded.standardized_query,"
            "atomic_conclusion=excluded.atomic_conclusion,"
            "domain_tags=excluded.domain_tags,"
            "boundary_conditions=excluded.boundary_conditions,"
            "status=excluded.status, confidence_score=excluded.confidence_score,"
            "independent_source_count=excluded.independent_source_count,"
            "hit_count=excluded.hit_count, negative_feedback=excluded.negative_feedback,"
            "origin_run_id=excluded.origin_run_id, origin_claim_id=excluded.origin_claim_id,"
            "created_at=excluded.created_at, expires_at=excluded.expires_at,"
            "promoted_at=excluded.promoted_at, promoted_by=excluded.promoted_by,"
            "updated_at=excluded.updated_at",
            (
                card.card_id, card.standardized_query, card.atomic_conclusion,
                _json(card.domain_tags, []), _json(
                    [b.model_dump() for b in card.boundary_conditions], []),
                card.status, card.confidence_score, card.independent_source_count,
                card.hit_count, card.negative_feedback, card.origin_run_id,
                card.origin_claim_id, _iso(card.created_at), _iso(card.expires_at),
                _iso(card.promoted_at), card.promoted_by, _now_iso(),
            ),
        )
        if ok:
            self.replace_citations(card.card_id, card.citations)
        return bool(ok)

    def replace_citations(self, card_id: str, citations: Iterable[CitationSource]) -> None:
        rows = [
            (card_id, c.source_id or "", c.domain or "", c.snippet or "",
             c.published_date or "", c.source_type or "web")
            for c in citations
        ]
        conn = self._connect()
        if conn is None or not rows:
            return
        with self._lock:
            try:
                conn.execute("DELETE FROM card_citations WHERE card_id=?", (card_id,))
                conn.executemany(
                    "INSERT OR REPLACE INTO card_citations (card_id, source_id, domain,"
                    " snippet, published_date, source_type) VALUES (?,?,?,?,?,?)", rows)
                conn.commit()
            except Exception as e:
                print(f"[KnowledgeCardStore] 写 citations 失败: {e}")

    def merge_citations_and_extend_ttl(self, card_id: str,
                                       citations: Iterable[CitationSource],
                                       extra_days: int) -> bool:
        """分支 B：结论一致的存量卡片 —— 合并信源 + 重算独立信源数 + TTL 续期。

        续期基准取 max(现在, 当前 expires_at)，避免给已过期的卡片续出一段
        过去的有效期；信源按 (card_id, source_id) 幂等合并，再按内容指纹归并
        刷新 independent_source_count。
        """
        rows = [
            (card_id, c.source_id or "", c.domain or "", c.snippet or "",
             c.published_date or "", c.source_type or "web")
            for c in citations if (c.source_id or "").strip()
        ]
        conn = self._connect()
        if conn is None:
            return False
        with self._lock:
            try:
                if rows:
                    conn.executemany(
                        "INSERT OR IGNORE INTO card_citations (card_id, source_id, domain,"
                        " snippet, published_date, source_type) VALUES (?,?,?,?,?,?)", rows)
                current = conn.execute(
                    "SELECT expires_at FROM knowledge_cards WHERE card_id=?",
                    (card_id,)).fetchone()
                all_cits = conn.execute(
                    "SELECT domain, snippet, source_type FROM card_citations WHERE card_id=?",
                    (card_id,)).fetchall()
                cit_dicts = [
                    {"domain": r[0] or "", "snippet": r[1] or "", "source_type": r[2] or "web"}
                    for r in all_cits
                ]
                merged_count = evaluate_independent_sources(cit_dicts).cluster_count
                now = datetime.now(timezone.utc)
                base = now
                if current and current[0]:
                    try:
                        existing = datetime.fromisoformat(current[0])
                        if existing.tzinfo is None:
                            existing = existing.replace(tzinfo=timezone.utc)
                        base = max(now, existing)
                    except ValueError:
                        base = now
                new_expiry = base + timedelta(days=extra_days)
                conn.execute(
                    "UPDATE knowledge_cards SET expires_at=?, independent_source_count=?,"
                    " updated_at=? WHERE card_id=?",
                    (_iso(new_expiry), merged_count, _now_iso(), card_id))
                conn.commit()
                return True
            except Exception as e:
                self._last_error = f"合并续期失败: {e}"
                print(f"[KnowledgeCardStore] {self._last_error}")
                return False

    def update_card_status(self, card_id: str, status: str) -> bool:
        return bool(self._execute(
            "UPDATE knowledge_cards SET status=?, updated_at=? WHERE card_id=?",
            (status, _now_iso(), card_id)))

    def increment_hit_counts(self, card_ids: Iterable[str]) -> int:
        ids = [c for c in {str(c).strip() for c in card_ids} if c]
        if not ids:
            return 0
        conn = self._connect()
        if conn is None:
            return 0
        with self._lock:
            try:
                conn.executemany(
                    "UPDATE knowledge_cards SET hit_count = hit_count + 1,"
                    " updated_at=? WHERE card_id=? AND status=?",
                    [(_now_iso(), cid, STATUS_STAGING) for cid in ids])
                conn.commit()
                return len(ids)
            except Exception as e:
                print(f"[KnowledgeCardStore] 命中计数失败: {e}")
                return 0

    def add_negative_feedback(self, card_id: str) -> None:
        self._execute(
            "UPDATE knowledge_cards SET negative_feedback = negative_feedback + 1,"
            " updated_at=? WHERE card_id=?", (_now_iso(), card_id))

    # ---- 写：术语映射 / 冲突裁决 ----

    def log_query_alias(self, alias_query: str, golden_doc_id: str) -> None:
        self._execute(
            "INSERT INTO query_aliases (alias_query, golden_doc_id, created_at)"
            " VALUES (?,?,?)", (alias_query, golden_doc_id, _now_iso()))

    def log_conflict(self, card_id: str, new_card_id: str, reason: str) -> int:
        """存量卡片与新调研结论冲突：记审计队列，返回冲突记录 id。"""
        conn = self._connect()
        if conn is None:
            return 0
        with self._lock:
            try:
                cur = conn.execute(
                    "INSERT INTO conflict_audit (card_id, new_card_id, reason,"
                    " created_at) VALUES (?,?,?,?)",
                    (card_id, new_card_id, reason[:500], _now_iso()))
                conn.commit()
                return int(cur.lastrowid or 0)
            except Exception as e:
                print(f"[KnowledgeCardStore] 冲突入队失败: {e}")
                return 0

    def resolve_conflict(self, conflict_id: int, resolution: str,
                         keep_card: bool) -> bool:
        """人工裁决冲突。keep=True 恢复存量卡片为 STAGING；否则标记 DISCARDED。"""
        rows = self._query("SELECT card_id FROM conflict_audit WHERE id=?",
                           (conflict_id,))
        if not rows:
            return False
        card_id = rows[0]["card_id"]
        new_status = STATUS_STAGING if keep_card else STATUS_DISCARDED
        ok = self.update_card_status(card_id, new_status)
        self._execute(
            "UPDATE conflict_audit SET status='resolved', resolution=?, resolved_at=? "
            "WHERE id=?", (resolution[:500], _now_iso(), conflict_id))
        return ok

    def pending_conflicts(self) -> list[dict]:
        return self._query(
            "SELECT ca.*, kc.standardized_query, kc.atomic_conclusion"
            " FROM conflict_audit ca LEFT JOIN knowledge_cards kc"
            " ON kc.card_id = ca.card_id WHERE ca.status='pending'"
            " ORDER BY ca.id DESC")

    def get_conflict(self, conflict_id: int) -> dict | None:
        rows = self._query("SELECT * FROM conflict_audit WHERE id=?", (conflict_id,))
        return rows[0] if rows else None

    # ---- 读：卡片 ----

    def get_card(self, card_id: str) -> dict | None:
        rows = self._query("SELECT * FROM knowledge_cards WHERE card_id=?", (card_id,))
        if not rows:
            return None
        card = rows[0]
        card["citations"] = self._query(
            "SELECT * FROM card_citations WHERE card_id=?", (card_id,))
        return card

    def list_cards(self, status: str | None = None, limit: int = 100) -> list[dict]:
        if status:
            rows = self._query(
                "SELECT * FROM knowledge_cards WHERE status=? ORDER BY updated_at DESC"
                " LIMIT ?", (status, limit))
        else:
            rows = self._query(
                "SELECT * FROM knowledge_cards ORDER BY updated_at DESC LIMIT ?",
                (limit,))
        for card in rows:
            card["citations"] = self._query(
                "SELECT * FROM card_citations WHERE card_id=?", (card["card_id"],))
        return rows

    def promotion_candidates(self, min_hits: int, min_sources: int) -> list[dict]:
        """准金牌卡片：STAGING + 命中达标 + 独立信源达标 + 无未决冲突 + 无点踩。

        未决冲突用 NOT EXISTS 子查询排除，避免把正在熔断裁决的卡片推进晋升。
        """
        return self._query(
            "SELECT kc.* FROM knowledge_cards kc WHERE kc.status=? "
            "AND kc.hit_count >= ? AND kc.independent_source_count >= ? "
            "AND kc.negative_feedback = 0 "
            "AND NOT EXISTS (SELECT 1 FROM conflict_audit ca"
            " WHERE ca.card_id = kc.card_id AND ca.status='pending') "
            "ORDER BY kc.hit_count DESC, kc.independent_source_count DESC",
            (STATUS_STAGING, min_hits, min_sources))

    def expired_low_hit_cards(self, max_hits: int) -> list[dict]:
        """到期且低命中的长尾卡片：命中数低于阈值的才淘汰，高命中的留给晋升。"""
        return self._query(
            "SELECT * FROM knowledge_cards WHERE status=? AND expires_at < ?"
            " AND hit_count < ? ORDER BY expires_at",
            (STATUS_STAGING, _now_iso(), max_hits))

    def list_aliases(self, limit: int = 50) -> list[dict]:
        return self._query(
            "SELECT * FROM query_aliases ORDER BY id DESC LIMIT ?", (limit,))

    # ---- 写：生命周期终态 ----

    def mark_promoted(self, card_id: str, reviewer: str) -> bool:
        return bool(self._execute(
            "UPDATE knowledge_cards SET status=?, promoted_at=?, promoted_by=?,"
            " updated_at=? WHERE card_id=?",
            (STATUS_PROMOTED, _now_iso(), reviewer, _now_iso(), card_id)))

    def mark_expired(self, card_id: str) -> bool:
        return bool(self._execute(
            "UPDATE knowledge_cards SET status=?, updated_at=? WHERE card_id=?",
            (STATUS_EXPIRED, _now_iso(), card_id)))

    def stats(self) -> dict:
        rows = self._query(
            "SELECT status, COUNT(*) AS cnt FROM knowledge_cards GROUP BY status")
        by_status = {r["status"]: r["cnt"] for r in rows}
        conflicts = self._query(
            "SELECT COUNT(*) AS cnt FROM conflict_audit WHERE status='pending'")
        return {
            "cards_by_status": by_status,
            "total_cards": sum(by_status.values()),
            "pending_conflicts": conflicts[0]["cnt"] if conflicts else 0,
            "db_path": self._db_path,
        }


# 全局单例：judge / compiler 旁路与治理 CLI 共用一条连接，写入由 _lock 串行化
_store: KnowledgeCardStore | None = None
_store_lock = threading.Lock()


def get_card_store(db_path: str | None = None) -> KnowledgeCardStore:
    global _store
    with _store_lock:
        if _store is None:
            _store = KnowledgeCardStore(db_path=db_path)
        return _store
