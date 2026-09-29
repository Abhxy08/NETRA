"""Step 3: fuse FIR / CDR / transaction sources into one provenance-carrying graph."""
from __future__ import annotations

import csv
from pathlib import Path

from .extraction import extract_corpus, norm_phone
from .model import Edge, GraphModel, Node


def _add_node(nodes: dict[str, Node], nid: str, ntype: str, label: str, **props):
    if nid not in nodes:
        nodes[nid] = Node(id=nid, type=ntype, label=label, props=dict(props))
    else:
        nodes[nid].props.update({k: v for k, v in props.items() if v is not None})
    return nodes[nid]


def build_graph(fir_path: str | Path, cdr_path: str | Path,
                txn_path: str | Path) -> tuple[GraphModel, list]:
    nodes: dict[str, Node] = {}
    edges: list[Edge] = []

    # ---------------- FIRs ----------------
    docs, roster = extract_corpus(fir_path)
    for d in docs:
        for e in d.entities:
            _add_node(nodes, e.id, e.type, e.value,
                      first_seen_in=d.doc_id, mention_count=len(e.mentions))
        for l in d.links:
            edges.append(Edge(
                id=f"{l.source}|{l.type}|{l.target}|{d.doc_id}",
                source=l.source, target=l.target, type=l.type,
                props={"confidence": l.confidence},
                source_type="FIR", source_id=d.doc_id, detail=l.evidence))

        # MENTIONED_WITH: every pair of persons named in the same FIR
        persons = sorted({e.id for e in d.entities if e.type == "Person"})
        for i, a in enumerate(persons):
            for b in persons[i + 1:]:
                edges.append(Edge(
                    id=f"{a}|MENTIONED_WITH|{b}|{d.doc_id}",
                    source=a, target=b, type="MENTIONED_WITH",
                    props={"confidence": 0.6},
                    source_type="FIR", source_id=d.doc_id,
                    detail=(f"{nodes[a].label} and {nodes[b].label} are both named "
                            f"in {d.doc_id}")))

    # ---------------- CDR ----------------
    with open(cdr_path, newline="") as fh:
        for row in csv.DictReader(fh):
            a, b = norm_phone(row["caller_number"]), norm_phone(row["receiver_number"])
            for p in (a, b):
                _add_node(nodes, f"phone:{p}", "Phone", p)
            edges.append(Edge(
                id=f"cdr:{row['row_id']}",
                source=f"phone:{a}", target=f"phone:{b}", type="CALLED",
                props={"timestamp": row["timestamp"],
                       "duration_sec": int(row["duration_sec"]),
                       "cell_tower": row.get("cell_tower", "")},
                source_type="CDR", source_id=row["row_id"],
                detail=(f"{a} called {b} on {row['timestamp']} for "
                        f"{row['duration_sec']}s (tower {row.get('cell_tower','n/a')})")))

    # ---------------- transactions ----------------
    with open(txn_path, newline="") as fh:
        for row in csv.DictReader(fh):
            a, b = row["sender_account"], row["receiver_account"]
            for acc in (a, b):
                _add_node(nodes, f"account:{acc}", "Account", acc)
            edges.append(Edge(
                id=f"txn:{row['row_id']}",
                source=f"account:{a}", target=f"account:{b}", type="TRANSFERRED_TO",
                props={"amount_inr": int(row["amount_inr"]),
                       "timestamp": row["timestamp"],
                       "channel": row.get("channel", ""),
                       "reference": row.get("reference", "")},
                source_type="TRANSACTIONS", source_id=row["row_id"],
                detail=(f"INR {int(row['amount_inr']):,} transferred {a} -> {b} "
                        f"on {row['timestamp']} via {row.get('channel','')} "
                        f"({row.get('reference','')})")))

    return GraphModel(nodes=list(nodes.values()), edges=edges), docs
