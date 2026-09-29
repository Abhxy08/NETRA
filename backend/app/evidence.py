"""Step 5: the evidence chain - why is this person flagged?

Every number this system produces must be traceable back to a source row. For
a given person we return:

  1. identity evidence  - why we believe this phone/account is theirs, quoting
                          the FIR sentence that says so
  2. contribution items - each call / transfer / co-mention that fed their
                          centrality score, naming the exact CDR or TXN row
  3. a plain-English narrative an investigator can read aloud

Nothing here is inferred at read time; it is all provenance recorded during
loading and projection.
"""
from __future__ import annotations

from .analytics import WEIGHTS, project_person_network, rank_influencers
from .model import GraphModel

_TYPE_LABEL = {"CALLED": "call", "TRANSFERRED_TO": "transaction",
               "MENTIONED_WITH": "fir_mention"}


def build_evidence(g: GraphModel, person_id: str, top_n: int = 100) -> dict:
    labels = {n.id: n.label for n in g.nodes}
    types = {n.id: n.type for n in g.nodes}
    if person_id not in labels or types.get(person_id) != "Person":
        raise KeyError(person_id)

    linked = project_person_network(g)
    ranked = rank_influencers(g, top_n=10_000)
    me = next((r for r in ranked if r["person_id"] == person_id), None)

    # ---- 1. identity evidence: person -> phone / account / vehicle --------
    identity = []
    owned: dict[str, str] = {}
    for e in g.edges:
        if e.source == person_id and e.type in (
                "USES_PHONE", "OWNS_ACCOUNT", "USES_VEHICLE"):
            kind = {"USES_PHONE": "phone", "OWNS_ACCOUNT": "account",
                    "USES_VEHICLE": "vehicle"}[e.type]
            owned[e.target] = kind
            identity.append({
                "type": f"identity_{kind}",
                "detail": (f"{labels[person_id]} is linked to {kind} "
                           f"{labels.get(e.target, e.target)}"),
                "quote": e.detail,
                "source": f"{e.source_id} ({e.source_type})",
                "confidence": e.props.get("confidence"),
            })

    # ---- 2. scoring contributions ---------------------------------------
    contributions = []
    for edge in linked:
        if person_id not in (edge.source, edge.target):
            continue
        other = edge.target if edge.source == person_id else edge.source
        direction = "outgoing" if edge.source == person_id else "incoming"
        for c in edge.props["contributions"]:
            if c["edge_type"] == "MENTIONED_WITH" and direction == "incoming":
                continue        # symmetric edge: count each FIR co-mention once
            contributions.append({
                "type": _TYPE_LABEL.get(c["edge_type"], c["edge_type"].lower()),
                "direction": direction,
                "counterparty": labels.get(other, other),
                "counterparty_id": other,
                "detail": c["detail"],
                "source": f"{c['source_id']} ({c['source_type']})",
                "source_id": c["source_id"],
                "source_type": c["source_type"],
                "weight": c["weight"],
                "resolved_via": [f"{labels.get(v, v)}" for v in c["via"]],
            })
    contributions.sort(key=lambda c: (-c["weight"], c["source_id"]))

    counts: dict[str, int] = {}
    for c in contributions:
        counts[c["type"]] = counts.get(c["type"], 0) + 1

    # ---- 3. narrative ----------------------------------------------------
    partners: dict[str, float] = {}
    for c in contributions:
        partners[c["counterparty"]] = partners.get(c["counterparty"], 0) + c["weight"]
    top_partners = sorted(partners.items(), key=lambda kv: -kv[1])[:3]
    firs = sorted({c["source_id"] for c in contributions if c["source_type"] == "FIR"})

    narrative = (
        f"{labels[person_id]} is ranked #{me['rank']} of {len(ranked)} by composite "
        f"centrality (PageRank {me['pagerank']}, betweenness {me['betweenness']}). "
        f"The score is supported by {len(contributions)} source records: "
        + ", ".join(f"{v} {k.replace('_', ' ')}(s)" for k, v in sorted(counts.items()))
        + ". Strongest associations: "
        + ", ".join(f"{n} (weight {w:.1f})" for n, w in top_partners)
        + (f". Named in {', '.join(firs)}." if firs else ".")
    )

    return {
        "person": labels[person_id],
        "person_id": person_id,
        "rank": me["rank"],
        "score": me["composite_score"],
        "scores": {"pagerank": me["pagerank"], "betweenness": me["betweenness"],
                   "degree": me["degree"], "composite": me["composite_score"]},
        "narrative": narrative,
        "summary": {"total_records": len(contributions), "by_type": counts,
                    "identity_links": len(identity)},
        "identity_evidence": identity,
        "evidence": contributions[:top_n],
        "scoring_weights": WEIGHTS,
    }
