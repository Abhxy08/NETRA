"""Shared pipeline state: build the graph once, serve it from the API."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import config, documents
from .plain import people_view
from .analytics import project_person_network, rank_influencers
from .evidence import build_evidence
from .graph_store import get_store
from .loader import build_graph
from .model import GraphModel


# Canonical headers for a freshly created, empty corpus.
CDR_HEADER = "row_id,caller_number,receiver_number,timestamp,duration_sec,cell_tower\n"
TXN_HEADER = ("row_id,sender_account,receiver_account,amount_inr,timestamp,"
              "channel,reference\n")


class Pipeline:
    def __init__(self, raw_dir: str | None = None):
        self.raw = Path(raw_dir or config.DATA_RAW)
        self.store = get_store()
        self.graph = GraphModel()
        self.docs: list = []
        self.sources: list[dict] = []

    # ------------------------------------------------------------------
    def rebuild(self) -> dict:
        self.store.clear()
        self.graph, self.docs = build_graph(
            self.raw / "firs.json", self.raw / "cdr.csv", self.raw / "transactions.csv")
        self.store.load(self.graph)
        # Neo4j additionally gets the derived Person-Person LINKED_TO edges so
        # that GDS can project them natively. They are deliberately NOT added
        # to self.graph, so /graph and the analytics stay backend-independent.
        if self.store.backend == "neo4j":
            self.store.load(GraphModel(nodes=[], edges=project_person_network(self.graph)))
        self.sources = [
            {"name": "firs.json", "type": "FIR", "records": len(self.docs)},
            {"name": "cdr.csv", "type": "CDR",
             "records": sum(1 for e in self.graph.edges if e.type == "CALLED")},
            {"name": "transactions.csv", "type": "TRANSACTIONS",
             "records": sum(1 for e in self.graph.edges if e.type == "TRANSFERRED_TO")},
        ]
        return self.stats()

    def stats(self) -> dict:
        from collections import Counter
        return {
            "backend": self.store.backend,
            "nodes": len(self.graph.nodes),
            "edges": len(self.graph.edges),
            "node_types": dict(Counter(n.type for n in self.graph.nodes)),
            "edge_types": dict(Counter(e.type for e in self.graph.edges)),
            "sources": self.sources,
        }

    # ------------------------------------------------------------------
    def graph_json(self, include_derived: bool = False) -> dict:
        """Nodes + edges for the frontend, with centrality folded into Person nodes."""
        ranked = {r["person_id"]: r for r in rank_influencers(self.graph, top_n=10_000)}
        nodes = []
        for n in self.graph.nodes:
            d = {"id": n.id, "type": n.type, "label": n.label, **n.props}
            if n.id in ranked:
                r = ranked[n.id]
                d.update(pagerank=r["pagerank"], betweenness=r["betweenness"],
                         score=r["composite_score"], rank=r["rank"])
            else:
                d["score"] = 0.0
            nodes.append(d)
        edges = [{"id": e.id, "source": e.source, "target": e.target, "type": e.type,
                  "source_type": e.source_type, "source_id": e.source_id,
                  "detail": e.detail, **e.props} for e in self.graph.edges]
        if include_derived:
            for e in project_person_network(self.graph):
                edges.append({"id": e.id, "source": e.source, "target": e.target,
                              "type": e.type, "weight": e.props["weight"],
                              "n_contributions": e.props["n_contributions"],
                              "source_type": "DERIVED", "source_id": "projection",
                              "detail": e.detail})
        return {"nodes": nodes, "edges": edges, "stats": self.stats()}

    def people_view(self) -> dict:
        """Plain-English, people-only view for the non-specialist UI."""
        v = people_view(self.graph)
        v["stats"] = self.stats()
        return v

    def influencers(self, top_n: int = 5) -> list[dict]:
        return rank_influencers(self.graph, top_n=top_n)

    def evidence(self, person_id: str) -> dict:
        if not person_id.startswith("person:"):
            person_id = f"person:{person_id}"
        return build_evidence(self.graph, person_id)

    # ------------------------------------------------------------------
    def ingest(self, filename: str, content: bytes, source_type: str | None = None) -> dict:
        """POST /upload: merge a new source file into data/raw and rebuild.

        FIR uploads are appended to the existing corpus so the roster keeps
        growing; CDR/transaction rows are appended to their CSVs.
        """
        stype = (source_type or self._sniff(filename, content)).upper()
        if stype == "FIR":
            # Real FIRs arrive as a PDF export or a text dump, not as the JSON
            # this project's own corpus happens to use. Accept all three.
            if filename.lower().endswith((".pdf", ".txt", ".text")):
                docs = documents.from_upload(filename, content)
            else:
                incoming = json.loads(content)
                docs = incoming.get("documents",
                                    incoming if isinstance(incoming, list) else [incoming])
            path = self.raw / "firs.json"
            existing = json.loads(path.read_text())
            have = {d["fir_id"] for d in existing["documents"]}
            added = [d for d in docs if d.get("fir_id") not in have]
            existing["documents"].extend(added)
            path.write_text(json.dumps(existing, indent=2))
            n = len(added)
        elif stype in ("CDR", "TRANSACTIONS"):
            path = self.raw / ("cdr.csv" if stype == "CDR" else "transactions.csv")
            header = (CDR_HEADER if stype == "CDR" else TXN_HEADER)
            if not path.exists():
                path.write_text(header)
            text = content.decode()
            lines = [l for l in text.splitlines() if l.strip()]
            body = lines[1:] if lines and lines[0].lower().startswith(
                ("row_id", "caller", "sender")) else lines
            # Re-uploading a file must not duplicate its rows. FIRs are already
            # deduped by fir_id; do the same for CSV rows by their row_id, and
            # fall back to the whole line when a row has no id.
            existing_lines = [l for l in path.read_text().splitlines() if l.strip()][1:]
            seen = {self._row_key(l) for l in existing_lines}
            fresh = []
            for l in body:
                k = self._row_key(l)
                if k in seen:
                    continue
                seen.add(k)
                fresh.append(l)
            with path.open("a") as fh:
                for l in fresh:
                    fh.write(l + "\n")
            n = len(fresh)
        else:
            raise ValueError(f"unsupported source_type {stype!r}; "
                             "expected FIR, CDR or TRANSACTIONS")
        stats = self.rebuild()
        return {"ingested": filename, "source_type": stype, "records_added": n,
                "graph": stats}

    @staticmethod
    def _row_key(line: str) -> str:
        """Identity of a CSV row: its row_id if it has one, else the whole line."""
        first = line.split(",", 1)[0].strip()
        return first if re.fullmatch(r"(CDR|TXN)-\S+", first, re.I) else line.strip()

    @staticmethod
    def _sniff(filename: str, content: bytes) -> str:
        name = filename.lower()
        if name.endswith((".pdf", ".txt", ".text")) or content[:5] == b"%PDF-":
            return "FIR"
        head = content[:400].decode(errors="ignore").lower()
        if name.endswith(".json") or head.lstrip().startswith(("{", "[")):
            return "FIR"
        if "caller_number" in head:
            return "CDR"
        if "sender_account" in head:
            return "TRANSACTIONS"
        raise ValueError("could not determine source type; pass source_type explicitly")
