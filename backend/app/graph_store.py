"""Storage backends. Same interface, two implementations.

Neo4jGraphStore   - real Cypher against Neo4j (docker compose up)
NetworkXGraphStore- in-process, zero infrastructure, always available

`get_store()` picks Neo4j when it is reachable and silently degrades to
NetworkX otherwise, so the API and the pipeline behave identically either way.
"""
from __future__ import annotations

import json

import networkx as nx

from . import config
from .model import Edge, GraphModel, Node

NODE_LABELS = {"Person", "Phone", "Account", "Location", "Vehicle", "Organization"}
REL_TYPES = {"CALLED", "TRANSFERRED_TO", "MENTIONED_WITH", "USES_PHONE",
             "OWNS_ACCOUNT", "USES_VEHICLE", "SEEN_AT", "REGISTERED_TO",
             "LINKED_TO"}


def _neo4j_safe(props: dict) -> dict:
    """Neo4j properties must be primitives or arrays of primitives.

    The derived LINKED_TO edges carry `contributions` (a list of dicts), which
    the driver cannot store. Serialise anything non-primitive to a JSON string;
    `fetch()` parses it back.
    """
    out = {}
    for k, v in props.items():
        if v is None or isinstance(v, (str, bool, int, float)):
            out[k] = v
        elif isinstance(v, (list, tuple)) and all(
                isinstance(x, (str, bool, int, float)) for x in v):
            out[k] = list(v)
        else:
            out[k] = json.dumps(v)
            out.setdefault("_json_fields", [])
            out["_json_fields"] = sorted(set(out.get("_json_fields", []) + [k]))
    return out


def _neo4j_restore(props: dict) -> dict:
    out = dict(props)
    for k in out.pop("_json_fields", []) or []:
        if isinstance(out.get(k), str):
            try:
                out[k] = json.loads(out[k])
            except json.JSONDecodeError:
                pass
    return out


class BaseStore:
    backend = "base"

    def clear(self) -> None: ...
    def load(self, g: GraphModel) -> None: ...
    def fetch(self) -> GraphModel: ...
    def close(self) -> None: ...


# ---------------------------------------------------------------- NetworkX
class NetworkXGraphStore(BaseStore):
    backend = "networkx"

    def __init__(self):
        self._g = GraphModel()

    def clear(self):
        self._g = GraphModel()

    def load(self, g: GraphModel):
        existing = {n.id for n in self._g.nodes}
        self._g.nodes.extend(n for n in g.nodes if n.id not in existing)
        eids = {e.id for e in self._g.edges}
        self._g.edges.extend(e for e in g.edges if e.id not in eids)

    def fetch(self) -> GraphModel:
        return self._g


# ---------------------------------------------------------------- Neo4j
class Neo4jGraphStore(BaseStore):
    backend = "neo4j"

    def __init__(self, uri: str, user: str, password: str):
        from neo4j import GraphDatabase
        self._driver = GraphDatabase.driver(uri, auth=(user, password))
        self._driver.verify_connectivity()

    def close(self):
        self._driver.close()

    def clear(self):
        with self._driver.session() as s:
            s.run("MATCH (n) DETACH DELETE n")

    def load(self, g: GraphModel):
        with self._driver.session() as s:
            s.run("CREATE CONSTRAINT entity_id IF NOT EXISTS "
                  "FOR (n:Entity) REQUIRE n.id IS UNIQUE")
            # Labels cannot be parameterised, so group by type and inline the
            # label from a fixed whitelist.
            by_type: dict[str, list[dict]] = {}
            for n in g.nodes:
                if n.type not in NODE_LABELS:
                    raise ValueError(f"unknown node type {n.type}")
                by_type.setdefault(n.type, []).append(
                    {"id": n.id, "label": n.label, "props": _neo4j_safe(n.props)})
            for ntype, rows in by_type.items():
                s.run(
                    f"UNWIND $rows AS row "
                    f"MERGE (n:Entity:{ntype} {{id: row.id}}) "
                    f"SET n.label = row.label, n += row.props",
                    rows=rows)

            by_rel: dict[str, list[dict]] = {}
            for e in g.edges:
                if e.type not in REL_TYPES:
                    raise ValueError(f"unknown relationship type {e.type}")
                by_rel.setdefault(e.type, []).append({
                    "id": e.id, "src": e.source, "dst": e.target,
                    "props": _neo4j_safe({**e.props,
                                          "source_type": e.source_type,
                                          "source_id": e.source_id,
                                          "detail": e.detail})})
            for rtype, rows in by_rel.items():
                s.run(
                    f"UNWIND $rows AS row "
                    f"MATCH (a:Entity {{id: row.src}}), (b:Entity {{id: row.dst}}) "
                    f"MERGE (a)-[r:{rtype} {{id: row.id}}]->(b) "
                    f"SET r += row.props",
                    rows=rows)

    def fetch(self) -> GraphModel:
        with self._driver.session() as s:
            nodes = [
                Node(id=r["id"], type=r["type"], label=r["label"], props=r["props"])
                for r in s.run(
                    "MATCH (n:Entity) RETURN n.id AS id, n.label AS label, "
                    "[l IN labels(n) WHERE l <> 'Entity'][0] AS type, "
                    "properties(n) AS props")
            ]
            edges = [
                Edge(id=r["id"], source=r["src"], target=r["dst"], type=r["type"],
                     props={k: v for k, v in _neo4j_restore(r["props"] or {}).items()
                            if k not in ("id", "source_type", "source_id", "detail",
                                         "_json_fields")},
                     source_type=(r["props"] or {}).get("source_type", ""),
                     source_id=(r["props"] or {}).get("source_id", ""),
                     detail=(r["props"] or {}).get("detail", ""))
                for r in s.run(
                    "MATCH (a:Entity)-[r]->(b:Entity) RETURN r.id AS id, "
                    "a.id AS src, b.id AS dst, type(r) AS type, "
                    "properties(r) AS props")
            ]
        for n in nodes:
            n.props = _neo4j_restore(n.props)
            for k in ("id", "label", "_json_fields"):
                n.props.pop(k, None)
        return GraphModel(nodes=nodes, edges=edges)

    # -- GDS -------------------------------------------------------------
    def gds_available(self) -> bool:
        try:
            with self._driver.session() as s:
                return s.run("CALL gds.version() YIELD version "
                             "RETURN version").single() is not None
        except Exception:
            return False

    def gds_centrality(self) -> dict[str, dict[str, float]]:
        """PageRank + betweenness over the derived Person-Person LINKED_TO graph."""
        graph_name = "personNet"
        with self._driver.session() as s:
            s.run("CALL gds.graph.drop($n, false) YIELD graphName", n=graph_name)
            # native projection: requires the derived LINKED_TO edges to have
            # been persisted (Pipeline.rebuild does this for the Neo4j backend)
            s.run(
                "CALL gds.graph.project($n, ['Person'], "
                "{LINKED_TO: {properties: ['weight']}}) "
                "YIELD graphName RETURN graphName", n=graph_name)
            pr = {r["id"]: r["score"] for r in s.run(
                "CALL gds.pageRank.stream($n, {relationshipWeightProperty:'weight'}) "
                "YIELD nodeId, score "
                "RETURN gds.util.asNode(nodeId).id AS id, score", n=graph_name)}
            bt = {r["id"]: r["score"] for r in s.run(
                "CALL gds.betweenness.stream($n) YIELD nodeId, score "
                "RETURN gds.util.asNode(nodeId).id AS id, score", n=graph_name)}
            s.run("CALL gds.graph.drop($n, false) YIELD graphName", n=graph_name)
        return {"pagerank": pr, "betweenness": bt}


# ---------------------------------------------------------------- factory
def get_store(backend: str | None = None) -> BaseStore:
    backend = backend or config.GRAPH_BACKEND
    if backend in ("auto", "neo4j"):
        try:
            store = Neo4jGraphStore(config.NEO4J_URI, config.NEO4J_USER,
                                    config.NEO4J_PASSWORD)
            print(f"[graph_store] connected to Neo4j at {config.NEO4J_URI}")
            return store
        except Exception as exc:
            if backend == "neo4j":
                raise
            print(f"[graph_store] Neo4j unavailable ({type(exc).__name__}); "
                  f"using in-process NetworkX store")
    return NetworkXGraphStore()
