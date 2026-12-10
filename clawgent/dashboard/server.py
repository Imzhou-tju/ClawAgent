"""本地只读 Dashboard HTTP 服务（stdlib 实现，无外部依赖）。

只读：不修改 Research State，不写 JSONL；查询异常返回 500 但不影响调研主流程。
启动：python -m entry.dashboard 或 DashboardServer(...).serve_forever()
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from ..core import config
from .indexer import AuditIndexer

_STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")


def _json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False).encode("utf-8")


class DashboardHandler(BaseHTTPRequestHandler):
    indexer: AuditIndexer | None = None  # 由 server 注入

    def log_message(self, *args: Any) -> None:
        pass  # 静默，避免刷屏

    def _send(self, code: int, data: Any, ctype: str = "application/json; charset=utf-8") -> None:
        body = data if isinstance(data, bytes) else _json(data)
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        try:
            self._route()
        except Exception as e:  # 查询异常不影响调研，只返回 500
            self._send(500, {"error": f"Dashboard 查询异常: {e}"})

    def _route(self) -> None:
        path = self.path.split("?", 1)[0].rstrip("/") or "/"
        qs = self._query()

        if path == "/" or path == "/index.html":
            return self._serve_static("index.html")
        if path.startswith("/fonts/"):
            return self._serve_font(path[len("/fonts/"):])
        if path.startswith("/api/runs") and "/" not in path[len("/api/runs"):]:
            return self._api_runs(qs)
        if path.startswith("/api/runs/"):
            tail = path[len("/api/runs/"):]
            if tail == "list":
                return self._api_runs(qs)
            if tail.endswith("/dag"):
                run_id = tail[:-4].rstrip("/")
                return self._api_run_dag(run_id, qs)
            return self._api_run_detail(tail, qs)
        if path == "/api/refresh":
            return self._api_refresh()
        if path == "/api/dualkb/overview":
            return self._api_dualkb_overview()
        return self._send(404, {"error": "not found"})

    def _query(self) -> dict:
        q = {}
        if "?" in self.path:
            for kv in self.path.split("?", 1)[1].split("&"):
                if "=" in kv:
                    k, v = kv.split("=", 1)
                    q[k] = v
        return q

    def _serve_static(self, name: str) -> None:
        fp = os.path.join(_STATIC_DIR, name)
        if not os.path.exists(fp):
            return self._send(404, {"error": "static not found"})
        with open(fp, "r", encoding="utf-8") as f:
            self._send(200, f.read().encode("utf-8"), "text/html; charset=utf-8")

    def _serve_font(self, raw_name: str) -> None:
        """只读托管静态目录内的自托管 WOFF2 字体文件，严格拦截路径穿越。"""
        name = os.path.basename(raw_name)
        if not name or name != raw_name or not name.endswith(".woff2"):
            return self._send(404, {"error": "font not found"})
        fp = os.path.join(_STATIC_DIR, "fonts", name)
        if not os.path.isfile(fp):
            return self._send(404, {"error": "font not found"})
        with open(fp, "rb") as f:
            self._send(200, f.read(), "font/woff2")

    def _api_runs(self, qs: dict) -> None:
        if self.indexer is None:
            return self._send(500, {"error": "indexer not ready"})
        self.indexer.refresh()
        runs = self.indexer.list_runs(
            status=qs.get("status") or None,
            before=qs.get("before") or None,
            after=qs.get("after") or None,
        )
        self._send(200, {"runs": runs})

    def _api_run_detail(self, run_id: str, qs: dict) -> None:
        if self.indexer is None:
            return self._send(500, {"error": "indexer not ready"})
        self.indexer.refresh()
        detail = self.indexer.run_detail(run_id)
        if detail is None:
            return self._send(404, {"error": f"run {run_id} 不存在"})
        self._send(200, detail)

    def _api_run_dag(self, run_id: str, qs: dict) -> None:
        if self.indexer is None:
            return self._send(500, {"error": "indexer not ready"})
        self.indexer.refresh()
        dag_data = self.indexer.task_dag_graph(run_id)
        self._send(200, dag_data)

    def _api_refresh(self) -> None:
        if self.indexer is None:
            return self._send(500, {"error": "indexer not ready"})
        result = self.indexer.refresh()
        self._send(200, result)

    def _api_dualkb_overview(self) -> None:
        """只读返回冷热双库卡片总览、晋升候选、冲突队列、别名映射与 1-hop 邻接关系。"""
        try:
            from ..core.dualkb.store import get_card_store

            store = get_card_store()
            stats = store.stats()
            cards = store.list_cards(limit=100)
            for c in cards:
                for col in ("domain_tags", "boundary_conditions"):
                    raw = c.get(col)
                    if isinstance(raw, str):
                        try:
                            c[col] = json.loads(raw)
                        except (TypeError, ValueError):
                            c[col] = []
                c["linked_cards"] = [
                    {
                        "card_id": lk.get("card_id", ""),
                        "standardized_query": lk.get("standardized_query", ""),
                        "shared_key": lk.get("shared_key", ""),
                        "status": lk.get("status", ""),
                    }
                    for lk in store.get_linked_cards([c.get("card_id", "")], limit=4)
                ]
            candidates = store.promotion_candidates(
                min_hits=config.DUAL_KB_PROMOTE_MIN_HITS,
                min_sources=config.DUAL_KB_PROMOTE_MIN_SOURCES,
            )
            conflicts = store.pending_conflicts()
            aliases = store.list_aliases(limit=30)
            self._send(200, {
                "enabled": config.DUAL_KB_ENABLED,
                "stats": stats,
                "thresholds": {
                    "min_hits": config.DUAL_KB_PROMOTE_MIN_HITS,
                    "min_sources": config.DUAL_KB_PROMOTE_MIN_SOURCES,
                    "min_confidence": config.DUAL_KB_MIN_CONFIDENCE,
                    "golden_cover": config.DUAL_KB_GOLDEN_COVER_THRESHOLD,
                    "staging_dedup": config.DUAL_KB_STAGING_DEDUP_THRESHOLD,
                    "source_sim": config.DUAL_KB_SOURCE_SIM_THRESHOLD,
                    "ttl_days": config.DUAL_KB_TTL_DAYS,
                },
                "cards": cards,
                "promotion_candidates": candidates,
                "pending_conflicts": conflicts,
                "aliases": aliases,
            })
        except Exception as e:
            self._send(200, {
                "enabled": config.DUAL_KB_ENABLED,
                "error": str(e),
                "stats": {"cards_by_status": {}, "total_cards": 0, "pending_conflicts": 0},
                "thresholds": {},
                "cards": [],
                "promotion_candidates": [],
                "pending_conflicts": [],
                "aliases": [],
            })


class DashboardServer:
    """包装 indexer + HTTP server 的启动入口。"""

    def __init__(self, host: str | None = None, port: int | None = None,
                 log_dir: str | None = None, db_path: str | None = None) -> None:
        self.host = host or config.DASHBOARD_HOST
        self.port = config.DASHBOARD_PORT if port is None else port
        self.indexer = AuditIndexer(log_dir=log_dir, db_path=db_path)
        DashboardHandler.indexer = self.indexer
        self.httpd = ThreadingHTTPServer((self.host, self.port), DashboardHandler)

    def serve_forever(self) -> None:
        print(f"[Dashboard] 服务已启动: http://{self.host}:{self.port}")
        print(f"[Dashboard] 审计日志目录: {self.indexer.log_dir}")
        print(f"[Dashboard] 索引库: {self.indexer.db_path}")
        try:
            self.httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n[Dashboard] 已停止")
        finally:
            self.close()

    def close(self) -> None:
        self.indexer.close()
        self.httpd.server_close()


def main() -> None:
    server = DashboardServer()
    server.serve_forever()


if __name__ == "__main__":
    main()
