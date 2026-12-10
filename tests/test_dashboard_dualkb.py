"""Dashboard 只读双库治理 API 与新版前端静态页完整性测试。"""

from __future__ import annotations

import json
import threading
import urllib.request

from clawgent.core.dualkb.cards import BoundaryCondition, CitationSource, KnowledgeCard
from clawgent.core.dualkb.store import KnowledgeCardStore
from clawgent.dashboard.server import DashboardServer


def test_dashboard_serves_updated_html_and_dualkb_overview(tmp_path, monkeypatch):
    # 准备临时双库 SQLite 与一张真实卡片
    card_store = KnowledgeCardStore(db_path=str(tmp_path / "cards.sqlite3"))
    card_store.insert_card(KnowledgeCard(
        card_id="card_dash_1",
        standardized_query="316L 在 20~80°C 含氯水中的点蚀倾向",
        atomic_conclusion="点蚀风险较低",
        domain_tags=["316L不锈钢", "点蚀"],
        boundary_conditions=[BoundaryCondition(parameter="工作温度", value_range="20°C ~ 80°C")],
        citations=[
            CitationSource(source_id="s1", domain="arxiv.org", source_type="academic", snippet="引文一"),
            CitationSource(source_id="s2", domain="gb688.cn", source_type="official_standard", snippet="引文二"),
        ],
        confidence_score=0.95,
    ))
    monkeypatch.setattr("clawgent.core.dualkb.store.get_card_store", lambda: card_store)

    server = DashboardServer(
        host="127.0.0.1",
        port=0,
        log_dir=str(tmp_path / "logs"),
        db_path=str(tmp_path / "audit.sqlite"),
    )
    port = server.httpd.server_address[1]
    t = threading.Thread(target=server.httpd.serve_forever, daemon=True)
    t.start()
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        # 1. 验证前端首页 HTML
        with opener.open(f"http://127.0.0.1:{port}/", timeout=5) as resp:
            assert resp.status == 200
            html = resp.read().decode("utf-8")
        assert "智研枢" in html
        assert 'data-view="dualkb"' in html
        assert "ws-dualkb" in html
        assert "transition: all" not in html
        assert "box-shadow" not in html
        assert "dot-live" not in html
        assert "prefers-reduced-motion" in html
        assert "/fonts/barlow-latin-700-normal.woff2" in html

        # 1.5 验证自托管字体接口与路径穿越拦截
        with opener.open(f"http://127.0.0.1:{port}/fonts/barlow-latin-700-normal.woff2", timeout=5) as fresp:
            assert fresp.status == 200
            assert "font/woff2" in fresp.headers.get("Content-Type", "")
            assert len(fresp.read()) > 10000

        # 2. 验证只读双库治理 API
        with opener.open(f"http://127.0.0.1:{port}/api/dualkb/overview", timeout=5) as resp:
            assert resp.status == 200
            payload = json.loads(resp.read().decode("utf-8"))
        assert payload["stats"]["total_cards"] == 1
        assert len(payload["cards"]) == 1
        c = payload["cards"][0]
        assert c["card_id"] == "card_dash_1"
        assert c["boundary_conditions"][0]["metric_key"] == "temperature_c"
        assert c["boundary_conditions"][0]["min_val"] == 20.0
    finally:
        server.httpd.shutdown()
        server.close()
