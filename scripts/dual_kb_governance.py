"""冷热双库治理 CLI：晋升审核、冲突裁决、TTL 淘汰、状态查询。

用法：
    python scripts/dual_kb_governance.py stats                  # 卡片状态总览
    python scripts/dual_kb_governance.py scan                   # 扫描晋升候选并导出审核单
    python scripts/dual_kb_governance.py cards [--status STAGING]
    python scripts/dual_kb_governance.py promote <card_id> --reviewer 张三
    python scripts/dual_kb_governance.py conflicts              # 待裁决冲突列表
    python scripts/dual_kb_governance.py resolve <conflict_id> --keep --note "已核对 GB/T 150.3"
    python scripts/dual_kb_governance.py resolve <conflict_id> --discard --note "结论有误"
    python scripts/dual_kb_governance.py evict                  # 淘汰到期低命中长尾卡片
    python scripts/dual_kb_governance.py aliases                # 术语映射日志（Golden 已覆盖的查询）

所有命令只动双库自己的数据（Staging 集合 + knowledge_cards.sqlite3），
唯一会写 Golden KB 的是 promote（人工确认后）。
"""

from __future__ import annotations

import argparse
import json
import os
import sys

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

from clawgent.core.dualkb.governance import (  # noqa: E402
    promote_card,
    resolve_conflict,
    run_promotion_scan,
    run_ttl_eviction,
)
from clawgent.core.dualkb.dual_store import get_dual_store  # noqa: E402
from clawgent.core.dualkb.store import get_card_store  # noqa: E402


def _print_json(data) -> None:
    print(json.dumps(data, ensure_ascii=False, indent=2))


def cmd_stats(_args) -> int:
    _print_json(get_dual_store().stats())
    return 0


def cmd_scan(_args) -> int:
    from clawgent.core import config
    result = run_promotion_scan()
    candidates = result["candidates"]
    print(f"晋升候选 {len(candidates)} 张（阈值: 命中≥{config.DUAL_KB_PROMOTE_MIN_HITS}，"
          f"独立信源≥{config.DUAL_KB_PROMOTE_MIN_SOURCES}，无冲突告警，无点踩）")
    for c in candidates:
        print(f"  - {c['card_id']}  命中 {c['hit_count']}  信源 "
              f"{c['independent_source_count']}  {c['standardized_query'][:50]}")
    if result["review_file"]:
        print(f"审核单已导出: {result['review_file']}")
    else:
        print("无候选或未启用导出")
    return 0


def cmd_cards(args) -> int:
    cards = get_card_store().list_cards(status=args.status, limit=args.limit)
    for c in cards:
        print(f"[{c['status']}] {c['card_id']} 命中 {c['hit_count']} "
              f"信源 {c['independent_source_count']} 到期 {c['expires_at']}")
        print(f"    {c['standardized_query'][:80]}")
        print(f"    → {c['atomic_conclusion'][:100]}")
    print(f"共 {len(cards)} 张")
    return 0


def cmd_promote(args) -> int:
    result = promote_card(args.card_id, args.reviewer)
    _print_json(result)
    return 0 if result.get("ok") else 1


def cmd_conflicts(_args) -> int:
    pending = get_card_store().pending_conflicts()
    for row in pending:
        print(f"#{row['id']} 卡片 {row['card_id']}（新卡片 {row.get('new_card_id') or '-'}）")
        print(f"    问题: {row.get('standardized_query', '')[:80]}")
        print(f"    存量结论: {row.get('atomic_conclusion', '')[:100]}")
        print(f"    冲突原因: {row.get('reason', '')[:120]}")
        print(f"    裁决: python scripts/dual_kb_governance.py resolve {row['id']} "
              f"--keep|--discard --note <理由>")
    print(f"待裁决 {len(pending)} 条")
    return 0


def cmd_resolve(args) -> int:
    result = resolve_conflict(args.conflict_id, keep=args.keep, note=args.note or "")
    _print_json(result)
    return 0 if result.get("ok") else 1


def cmd_evict(_args) -> int:
    result = run_ttl_eviction()
    print(f"已淘汰 {result['count']} 张到期低命中卡片")
    for card_id in result["evicted"]:
        print(f"  - {card_id}")
    return 0


def cmd_aliases(_args) -> int:
    aliases = get_card_store().list_aliases(limit=50)
    for a in aliases:
        print(f"  {a['alias_query'][:60]}  →  {a['golden_doc_id']}")
    print(f"共 {len(aliases)} 条")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="冷热双库治理 CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("stats").set_defaults(func=cmd_stats)
    sub.add_parser("scan").set_defaults(func=cmd_scan)

    p_cards = sub.add_parser("cards")
    p_cards.add_argument("--status", default=None,
                         help="STAGING / PROMOTED / CONFLICT_PENDING / EXPIRED")
    p_cards.add_argument("--limit", type=int, default=50)
    p_cards.set_defaults(func=cmd_cards)

    p_promote = sub.add_parser("promote")
    p_promote.add_argument("card_id")
    p_promote.add_argument("--reviewer", required=True, help="审核人（进审计）")
    p_promote.set_defaults(func=cmd_promote)

    sub.add_parser("conflicts").set_defaults(func=cmd_conflicts)

    p_resolve = sub.add_parser("resolve")
    p_resolve.add_argument("conflict_id", type=int)
    p_resolve.add_argument("--keep", action="store_true", help="保留存量卡片，恢复召回")
    p_resolve.add_argument("--discard", action="store_true", help="废弃存量卡片")
    p_resolve.add_argument("--note", default="", help="裁决理由")
    p_resolve.set_defaults(func=cmd_resolve)

    sub.add_parser("evict").set_defaults(func=cmd_evict)
    sub.add_parser("aliases").set_defaults(func=cmd_aliases)

    args = parser.parse_args()
    if args.command == "resolve" and args.keep == args.discard:
        parser.error("resolve 必须且只能指定 --keep 或 --discard 之一")
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
