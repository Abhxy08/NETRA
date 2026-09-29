"""Step 4: centrality over a Person-Person projection.

Calls happen between PHONES and money moves between ACCOUNTS, so centrality
cannot be computed on Person nodes directly. We first project the
heterogeneous graph down to a Person-Person network via the ownership edges
extracted from the FIRs:

    Person -USES_PHONE-> Phone -CALLED->        Phone <-USES_PHONE- Person
    Person -OWNS_ACCOUNT-> Account -TRANSFERRED_TO-> Account <-OWNS_ACCOUNT- Person
    Person -MENTIONED_WITH-> Person                      (same FIR)

Every projected LINKED_TO edge keeps the list of underlying source rows, which
is exactly what the evidence chain (step 5) reads back.

WEIGHTS - deliberately simple so an investigator can defend them in court:
    a money transfer  1.5   (strongest signal of coordination)
    a phone call      1.0
    a FIR co-mention  0.5   (weakest: proximity in a narrative, not an act)
"""
from __future__ import annotations

import networkx as nx

from .model import Edge, GraphModel

WEIGHTS = {"TRANSFERRED_TO": 1.5, "CALLED": 1.0, "MENTIONED_WITH": 0.5}


def project_person_network(g: GraphModel) -> list[Edge]:
    """Collapse phone/account activity onto the people who own them."""
    owner: dict[str, str] = {}          # phone/account id -> person id
    best_conf: dict[str, float] = {}
    for e in g.edges:
        if e.type in ("USES_PHONE", "OWNS_ACCOUNT"):
            c = e.props.get("confidence", 0.5)
            if c > best_conf.get(e.target, -1):
                owner[e.target] = e.source
                best_conf[e.target] = c

    agg: dict[tuple[str, str], dict] = {}

    def contribute(a: str, b: str, weight: float, e: Edge):
        if a == b:
            return
        rec = agg.setdefault((a, b), {"weight": 0.0, "contributions": []})
        rec["weight"] += weight
        rec["contributions"].append({
            "edge_type": e.type, "source_type": e.source_type,
            "source_id": e.source_id, "detail": e.detail, "weight": weight,
            "via": [e.source, e.target],
            # carried through so a summary can say "3 calls, 12 minutes" or
            # "2 transfers, 650,000" without re-parsing the detail string
            "amount_inr": e.props.get("amount_inr"),
            "duration_sec": e.props.get("duration_sec"),
        })

    for e in g.edges:
        if e.type == "CALLED":
            a, b = owner.get(e.source), owner.get(e.target)
            if a and b:
                contribute(a, b, WEIGHTS["CALLED"], e)
        elif e.type == "TRANSFERRED_TO":
            a, b = owner.get(e.source), owner.get(e.target)
            if a and b:
                contribute(a, b, WEIGHTS["TRANSFERRED_TO"], e)
        elif e.type == "MENTIONED_WITH":
            # symmetric: co-mention implies no direction
            contribute(e.source, e.target, WEIGHTS["MENTIONED_WITH"], e)
            contribute(e.target, e.source, WEIGHTS["MENTIONED_WITH"], e)

    return [
        Edge(id=f"linked:{a}->{b}", source=a, target=b, type="LINKED_TO",
             props={"weight": round(rec["weight"], 3),
                    "contributions": rec["contributions"],
                    "n_contributions": len(rec["contributions"])},
             source_type="DERIVED", source_id="projection",
             detail=f"{len(rec['contributions'])} underlying records, "
                    f"total weight {rec['weight']:.1f}")
        for (a, b), rec in agg.items()
    ]


def _nx_from(edges: list[Edge]) -> nx.DiGraph:
    G = nx.DiGraph()
    for e in edges:
        G.add_edge(e.source, e.target, weight=e.props["weight"])
    return G


def compute_centrality(g: GraphModel, linked: list[Edge] | None = None) -> dict:
    """PageRank (directed, weighted) + betweenness (undirected)."""
    linked = linked if linked is not None else project_person_network(g)
    G = _nx_from(linked)
    if G.number_of_nodes() == 0:
        return {"pagerank": {}, "betweenness": {}, "degree": {}, "engine": "networkx"}

    pagerank = nx.pagerank(G, alpha=0.85, weight="weight")
    # Betweenness answers "who is the broker between clusters", which is the
    # question that matters here. Distance = 1/weight: a heavier link is a
    # SHORTER path, so strongly-connected pairs are treated as closer.
    U = nx.Graph()
    for u, v, d in G.edges(data=True):
        w = d["weight"]
        if U.has_edge(u, v):
            w += U[u][v]["weight"]
        U.add_edge(u, v, weight=w, distance=1.0 / max(w, 1e-6))
    betweenness = nx.betweenness_centrality(U, weight="distance", normalized=True)
    degree = {n: G.in_degree(n) + G.out_degree(n) for n in G.nodes}
    return {"pagerank": pagerank, "betweenness": betweenness,
            "degree": degree, "engine": "networkx"}


def rank_influencers(g: GraphModel, top_n: int = 5) -> list[dict]:
    linked = project_person_network(g)
    c = compute_centrality(g, linked)
    labels = {n.id: n.label for n in g.nodes}

    pr, bt = c["pagerank"], c["betweenness"]
    pr_max = max(pr.values()) if pr else 1.0
    bt_max = max(bt.values()) if bt else 1.0

    rows = []
    for pid in pr:
        # Composite: PageRank = "who receives the most flow", betweenness =
        # "who bridges otherwise separate clusters". Both normalised to 0-1
        # and averaged, so neither dominates on scale alone.
        npr = pr[pid] / pr_max if pr_max else 0.0
        nbt = bt.get(pid, 0.0) / bt_max if bt_max else 0.0
        rows.append({
            "person_id": pid,
            "name": labels.get(pid, pid),
            "pagerank": round(pr[pid], 5),
            "betweenness": round(bt.get(pid, 0.0), 5),
            "degree": c["degree"].get(pid, 0),
            "composite_score": round(0.5 * npr + 0.5 * nbt, 5),
        })
    rows.sort(key=lambda r: r["composite_score"], reverse=True)
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return rows[:top_n]
