"""The 'normal person' view of the network.

Everything else in this package speaks in PageRank, betweenness and edge
weights. This module turns that into people, plain sentences and rupees, so
someone who has never heard the word "centrality" can still read the graph and
reach the same conclusion an analyst would.

Two rules kept it honest:
  * no new inference happens here - it only re-describes what analytics.py and
    evidence.py already computed
  * every plain sentence stays traceable; the underlying records are still
    attached so a sceptical reader can drill down
"""
from __future__ import annotations

from .analytics import project_person_network, rank_influencers
from .model import GraphModel

# score -> word. Thresholds are on the composite (0-1, top scorer = 1.0).
IMPORTANCE = [(0.60, "Very high", "key"), (0.30, "High", "high"),
              (0.15, "Medium", "medium"), (0.0, "Low", "low")]
# link weight -> word
STRENGTH = [(6.0, "Very strong"), (3.0, "Strong"), (1.5, "Moderate"), (0.0, "Weak")]


KIND = {"CALLED": "call", "TRANSFERRED_TO": "transaction",
        "MENTIONED_WITH": "fir_mention"}


def _band(value: float, table):
    for threshold, *rest in table:
        if value >= threshold:
            return rest
    return list(table[-1][1:])


def rupees(n: float) -> str:
    """Indian-style short form: 12,50,000 reads as 12.5 lakh."""
    n = float(n)
    if n >= 1e7:
        return f"Rs {n/1e7:.2f} crore".replace(".00", "")
    if n >= 1e5:
        return f"Rs {n/1e5:.2f} lakh".replace(".00", "")
    return f"Rs {n:,.0f}"


def _tally(contributions: list[dict]) -> dict:
    """Counts and totals for one bundle of underlying records."""
    t = {"calls": 0, "seconds": 0, "transfers": 0, "amount": 0.0, "reports": set()}
    for c in contributions:
        if c["edge_type"] == "CALLED":
            t["calls"] += 1
            t["seconds"] += c.get("duration_sec") or 0
        elif c["edge_type"] == "TRANSFERRED_TO":
            t["transfers"] += 1
            t["amount"] += c.get("amount_inr") or 0
        elif c["edge_type"] == "MENTIONED_WITH":
            t["reports"].add(c["source_id"])
    t["reports"] = sorted(t["reports"])
    return t


def _phrases(t: dict) -> list[str]:
    out = []
    if t["calls"]:
        mins = round(t["seconds"] / 60)
        out.append(f"{t['calls']} phone call{'s' if t['calls'] != 1 else ''}"
                   + (f" ({mins} min)" if mins else ""))
    if t["transfers"]:
        out.append(f"{t['transfers']} money transfer"
                   f"{'s' if t['transfers'] != 1 else ''} worth {rupees(t['amount'])}")
    if t["reports"]:
        n = len(t["reports"])
        out.append(f"named together in {n} police report{'s' if n != 1 else ''}")
    return out


def people_view(g: GraphModel) -> dict:
    """People, the links between them, and a sentence explaining each one."""
    ranked = rank_influencers(g, top_n=10_000)
    label = {n.id: n.label for n in g.nodes}
    derived = project_person_network(g)

    # A -> B and B -> A describe one relationship; merge them.
    pairs: dict[tuple[str, str], list[dict]] = {}
    for e in derived:
        key = tuple(sorted((e.source, e.target)))
        pairs.setdefault(key, []).extend(e.props["contributions"])

    links = []
    for (a, b), contribs in pairs.items():
        # MENTIONED_WITH was added in both directions; count each report once
        seen, uniq = set(), []
        for c in contribs:
            k = (c["edge_type"], c["source_id"])
            if c["edge_type"] == "MENTIONED_WITH" and k in seen:
                continue
            seen.add(k)
            uniq.append(c)
        t = _tally(uniq)
        weight = sum(c["weight"] for c in uniq)
        phrases = _phrases(t)
        # the individual records behind this one line, so clicking it can show
        # its working rather than just a summary
        evidence = sorted(
            ({"type": KIND.get(c["edge_type"], c["edge_type"]),
              "detail": c["detail"], "source": c["source_id"],
              "amount_inr": c.get("amount_inr"),
              "duration_sec": c.get("duration_sec")} for c in uniq),
            key=lambda r: (r["type"], r["source"]))
        links.append({
            "source": a, "target": b,
            "source_name": label.get(a, a), "target_name": label.get(b, b),
            "strength": _band(weight, STRENGTH)[0],
            "weight": round(weight, 2),
            "records": len(uniq),
            "summary": " · ".join(phrases) if phrases else "linked",
            "sentence": (f"{label.get(a, a)} and {label.get(b, b)} are connected by "
                         + _join(phrases) + ".") if phrases else "",
            "calls": t["calls"], "transfers": t["transfers"],
            "amount_inr": t["amount"], "reports": t["reports"],
            "by_type": {k: sum(1 for r in evidence if r["type"] == k)
                        for k in sorted({r["type"] for r in evidence})},
            "evidence": evidence,
        })
    links.sort(key=lambda l: -l["weight"])

    by_person: dict[str, list[dict]] = {}
    for l in links:
        by_person.setdefault(l["source"], []).append(l)
        by_person.setdefault(l["target"], []).append(l)

    people = []
    for r in ranked:
        pid = r["person_id"]
        mine = by_person.get(pid, [])
        t = {"calls": sum(l["calls"] for l in mine),
             "transfers": sum(l["transfers"] for l in mine),
             "amount": sum(l["amount_inr"] for l in mine),
             "reports": sorted({rep for l in mine for rep in l["reports"]})}
        word, tier = _band(r["composite_score"], IMPORTANCE)
        strongest = sorted(mine, key=lambda l: -l["weight"])[:3]
        people.append({
            "id": pid, "name": r["name"], "rank": r["rank"],
            "importance": word, "tier": tier,
            "score": r["composite_score"],
            "connections": len(mine),
            "headline": " · ".join(_headline(t, len(mine))),
            "why": _why(r, t, mine, label),
            "closest": [{"id": (l["target"] if l["source"] == pid else l["source"]),
                         "name": (l["target_name"] if l["source"] == pid
                                  else l["source_name"]),
                         "strength": l["strength"], "summary": l["summary"]}
                        for l in strongest],
        })
    return {"people": people, "links": links}


def _join(parts: list[str]) -> str:
    if len(parts) == 1:
        return parts[0]
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def _headline(t: dict, n_links: int) -> list[str]:
    out = [f"connected to {n_links} " + ("person" if n_links == 1 else "people")]
    if t["calls"]:
        out.append(f"{t['calls']} calls")
    if t["transfers"]:
        out.append(rupees(t["amount"]) + " moved")
    if t["reports"]:
        out.append(f"{len(t['reports'])} police reports")
    return out


def _why(r: dict, t: dict, mine: list[dict], label: dict) -> str:
    """One paragraph, no jargon, explaining the ranking."""
    name = r["name"]
    bits = []
    if mine:
        bits.append(f"is directly connected to {len(mine)} other "
                    + ("person" if len(mine) == 1 else "people") + " in this network")
    if t["calls"]:
        bits.append(f"took part in {t['calls']} phone calls")
    if t["transfers"]:
        bits.append(f"is involved in {t['transfers']} money transfers "
                    f"totalling {rupees(t['amount'])}")
    if t["reports"]:
        bits.append(f"is named in {len(t['reports'])} police reports "
                    f"({', '.join(t['reports'])})")
    lead = f"{name} {_join(bits)}." if bits else f"{name} has no recorded links."

    # betweenness is the interesting one: it means "removing them splits the group"
    if r["betweenness"] >= 0.15:
        lead += (f" More importantly, {name} sits on the path between groups that "
                 f"otherwise have little contact — messages and money pass through "
                 f"{name.split()[0]} to get from one side of this network to the "
                 f"other. That is what makes this person hard to replace.")
    elif r["rank"] == 1:
        lead += f" No one else in this network is connected to as many people."
    return lead
