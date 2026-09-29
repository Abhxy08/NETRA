#!/usr/bin/env python
"""Run steps 1-5 end to end and write inspectable JSON to data/processed/.

    .venv/bin/python scripts/run_pipeline.py
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.analytics import WEIGHTS, project_person_network, rank_influencers  # noqa: E402
from app.evidence import build_evidence                                       # noqa: E402
from app.extraction import extract_corpus                                     # noqa: E402
from app.graph_store import get_store                                         # noqa: E402
from app.loader import build_graph                                            # noqa: E402

BAR = "=" * 74


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--raw", default=str(ROOT / "data/raw"))
    ap.add_argument("--out", default=str(ROOT / "data/processed"))
    ap.add_argument("--top", type=int, default=5)
    a = ap.parse_args()
    raw, out = Path(a.raw), Path(a.out)
    out.mkdir(parents=True, exist_ok=True)

    print(BAR); print("  SYNTHETIC DATA - fictional records, prototype only"); print(BAR)

    # -- step 2 -----------------------------------------------------------
    print("\n[STEP 2] entity extraction")
    docs, roster = extract_corpus(raw / "firs.json")
    (out / "entities.json").write_text(json.dumps(
        {"person_roster": roster, "documents": [d.to_dict() for d in docs]}, indent=2))
    for d in docs:
        by = {}
        for e in d.entities:
            by[e.type] = by.get(e.type, 0) + 1
        print(f"   {d.doc_id}: " + ", ".join(f"{v} {k}" for k, v in sorted(by.items())))
    print(f"   roster ({len(roster)}): {', '.join(roster)}")
    print(f"   -> {out/'entities.json'}")

    # -- step 3 -----------------------------------------------------------
    print("\n[STEP 3] graph construction")
    g, _ = build_graph(raw / "firs.json", raw / "cdr.csv", raw / "transactions.csv")
    store = get_store()
    store.clear(); store.load(g)
    from collections import Counter
    print(f"   backend: {store.backend}")
    print(f"   nodes {len(g.nodes)}: {dict(Counter(n.type for n in g.nodes))}")
    print(f"   edges {len(g.edges)}: {dict(Counter(e.type for e in g.edges))}")
    (out / "graph.json").write_text(json.dumps(g.to_dict(), indent=2))
    print(f"   -> {out/'graph.json'}")

    # -- step 4 -----------------------------------------------------------
    print("\n[STEP 4] centrality")
    linked = project_person_network(g)
    print(f"   Person-Person projection: {len(linked)} LINKED_TO edges from "
          f"{sum(e.props['n_contributions'] for e in linked)} source records")
    print(f"   weights: {WEIGHTS}")
    rows = rank_influencers(g, top_n=a.top)
    print(f"\n   {'#':<3}{'NAME':<20}{'PAGERANK':>10}{'BETWEEN':>10}{'DEG':>5}{'COMPOSITE':>11}")
    print("   " + "-" * 59)
    for r in rows:
        print(f"   {r['rank']:<3}{r['name']:<20}{r['pagerank']:>10.5f}"
              f"{r['betweenness']:>10.5f}{r['degree']:>5}{r['composite_score']:>11.5f}")
    (out / "influencers.json").write_text(json.dumps(
        {"scoring_weights": WEIGHTS,
         "influencers": rank_influencers(g, top_n=10_000)}, indent=2))
    print(f"\n   -> {out/'influencers.json'}")

    # -- step 5 -----------------------------------------------------------
    print("\n[STEP 5] evidence chains")
    all_ev = {}
    for r in rank_influencers(g, top_n=10_000):
        all_ev[r["person_id"]] = build_evidence(g, r["person_id"])
    (out / "evidence.json").write_text(json.dumps(all_ev, indent=2))

    top = all_ev[rows[0]["person_id"]]
    print(f"\n   --- {top['person']} (rank #{top['rank']}) ---")
    print("   " + top["narrative"].replace(". ", ".\n   "))
    print(f"\n   identity evidence ({len(top['identity_evidence'])}):")
    for i in top["identity_evidence"]:
        print(f"     [{i['source']}] {i['detail']}  (confidence {i['confidence']})")
        print(f"        \"{i['quote'][:88]}\"")
    print(f"\n   top contributing records (of {top['summary']['total_records']}):")
    for c in top["evidence"][:5]:
        print(f"     [{c['source']}] {c['type']}/{c['direction']} "
              f"with {c['counterparty']} (w={c['weight']})")
        print(f"        {c['detail'][:88]}")
    print(f"\n   -> {out/'evidence.json'}  (all {len(all_ev)} persons)")

    print(f"\n{BAR}\n  DONE. Inspect: {out}/{{entities,graph,influencers,evidence}}.json\n{BAR}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
