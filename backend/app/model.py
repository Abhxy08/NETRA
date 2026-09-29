"""Backend-neutral graph model. Both the Neo4j and NetworkX stores load this."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict


@dataclass
class Node:
    id: str
    type: str                      # Person | Phone | Account | Location | Vehicle | Organization
    label: str
    props: dict = field(default_factory=dict)


@dataclass
class Edge:
    id: str
    source: str
    target: str
    type: str                      # CALLED | TRANSFERRED_TO | MENTIONED_WITH | USES_PHONE | ...
    props: dict = field(default_factory=dict)
    # Provenance is the whole point of this project: every edge must be able to
    # name the exact row or document it came from.
    source_type: str = ""          # FIR | CDR | TRANSACTIONS
    source_id: str = ""            # FIR-2025-0431 | CDR-017 | TXN-004
    detail: str = ""               # human-readable justification


@dataclass
class GraphModel:
    nodes: list[Node] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {"nodes": [asdict(n) for n in self.nodes],
                "edges": [asdict(e) for e in self.edges]}

    def node_map(self) -> dict[str, Node]:
        return {n.id: n for n in self.nodes}
