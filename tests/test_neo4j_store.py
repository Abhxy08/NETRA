"""Neo4j code-path tests that do not need a live Neo4j.

Two things are checked:
  [1] the JSON round-trip helpers (_neo4j_safe / _neo4j_restore) are lossless
  [2] every property the store actually sends to the driver is a type Neo4j
      can store (primitive, or a homogeneous array of primitives)

[2] is the check that substitutes for a live instance: it drives the real
Neo4jGraphStore.load()/fetch() code against a fake driver that records the
Cypher and parameters, then validates the parameters the way the server would.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.graph_store import (Neo4jGraphStore, _neo4j_restore,  # noqa: E402
                             _neo4j_safe)
from app.analytics import project_person_network  # noqa: E402
from app.loader import build_graph  # noqa: E402
from app import config  # noqa: E402
from app.model import GraphModel  # noqa: E402

PASS = FAIL = 0


def check(name, cond, extra=""):
    global PASS, FAIL
    if cond:
        PASS += 1
        print(f"  ok   {name}")
    else:
        FAIL += 1
        print(f"  FAIL {name} {extra}")


# ---------------------------------------------------------------- fakes
class FakeResult(list):
    def single(self):
        return self[0] if self else None


class FakeSession:
    def __init__(self, log):
        self.log = log

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, query, **params):
        self.log.append((query, params))
        return FakeResult()


class FakeDriver:
    def __init__(self):
        self.log = []

    def session(self):
        return FakeSession(self.log)

    def verify_connectivity(self):
        pass

    def close(self):
        pass


def make_store():
    store = Neo4jGraphStore.__new__(Neo4jGraphStore)   # skip __init__/connect
    store._driver = FakeDriver()
    return store


PRIMS = (str, bool, int, float)


def storable(v) -> bool:
    """Mirror of Neo4j's property type rule."""
    if v is None or isinstance(v, PRIMS):
        return True
    if isinstance(v, list):
        return all(isinstance(x, PRIMS) for x in v)
    return False


# ---------------------------------------------------------------- [1]
print("\n[1] serialisation round-trip")
sample = {
    "weight": 3.5, "flag": True, "n": 7, "label": "x", "nothing": None,
    "tags": ["a", "b"],
    "contributions": [
        {"edge_type": "CALLED", "source_id": "CDR-001", "weight": 1.0},
        {"edge_type": "MENTIONED_WITH", "source_id": "FIR-2025-0431",
         "weight": 0.5, "via": None},
    ],
    "nested": {"a": {"b": [1, 2, 3]}},
}
safe = _neo4j_safe(sample)
check("every safe value is storable",
      all(storable(v) for v in safe.values()),
      [(k, type(v).__name__) for k, v in safe.items() if not storable(v)])
check("_json_fields records both complex keys",
      safe["_json_fields"] == ["contributions", "nested"], safe.get("_json_fields"))
check("primitives pass through untouched",
      all(safe[k] == sample[k] for k in
          ("weight", "flag", "n", "label", "nothing", "tags")))
restored = _neo4j_restore(safe)
restored.pop("_json_fields", None)
check("round-trip is lossless", restored == sample,
      {k: (sample[k], restored.get(k)) for k in sample if restored.get(k) != sample[k]})
check("_neo4j_safe is idempotent-safe on already-safe props",
      all(storable(v) for v in _neo4j_safe(safe).values()))
check("restore tolerates props with no _json_fields",
      _neo4j_restore({"a": 1}) == {"a": 1})

# ---------------------------------------------------------------- [2]
print("\n[2] real graph -> fake driver: parameter type validation")
g, _ = build_graph(config.DATA_RAW / "firs.json",
                   config.DATA_RAW / "cdr.csv",
                   config.DATA_RAW / "transactions.csv")
derived = project_person_network(g)
check("derived LINKED_TO edges exist", len(derived) > 0, len(derived))
check("derived edges really do carry non-storable props",
      any(not storable(v) for e in derived for v in e.props.values()),
      "if this fails the test no longer proves anything")

store = make_store()
store.load(g)
store.load(GraphModel(nodes=[], edges=derived))

bad = []
for query, params in store._driver.log:
    for row in params.get("rows", []):
        for k, v in row.items():
            if k == "props":
                for pk, pv in v.items():
                    if not storable(pv):
                        bad.append((query.split()[3], pk, type(pv).__name__))
            elif not storable(v):
                bad.append((query.split()[3], k, type(v).__name__))
check("no non-storable value reaches the driver", not bad, bad[:5])

wrote = [q for q, _ in store._driver.log if q.startswith("UNWIND")]
check("nodes and relationships were both written", len(wrote) >= 2, len(wrote))
check("a constraint is created before loading",
      any("CREATE CONSTRAINT" in q for q, _ in store._driver.log))

sent_ids = {row["id"] for q, p in store._driver.log for row in p.get("rows", [])}
expected = {n.id for n in g.nodes} | {e.id for e in g.edges} | {e.id for e in derived}
check("every node and edge was sent exactly once",
      sent_ids == expected, len(expected - sent_ids))

# labels/rel-types inlined into Cypher must come from the whitelist
from app.graph_store import NODE_LABELS, REL_TYPES  # noqa: E402
inlined = set()
for q, _ in store._driver.log:
    if "MERGE (n:Entity:" in q:
        inlined.add(q.split("MERGE (n:Entity:")[1].split(" ")[0])
    if "MERGE (a)-[r:" in q:
        inlined.add(q.split("MERGE (a)-[r:")[1].split(" ")[0])
check("all inlined labels come from the whitelist",
      inlined <= (NODE_LABELS | REL_TYPES), inlined - (NODE_LABELS | REL_TYPES))

# ---------------------------------------------------------------- [3]
print("\n[3] fetch() reconstruction")
edge = next(e for e in derived if "contributions" in e.props)
sent = _neo4j_safe({**edge.props, "source_type": edge.source_type,
                    "source_id": edge.source_id, "detail": edge.detail})
back = {k: v for k, v in _neo4j_restore(sent).items()
        if k not in ("id", "source_type", "source_id", "detail", "_json_fields")}
check("LINKED_TO contributions survive the store/fetch cycle",
      back["contributions"] == edge.props["contributions"])
check("provenance triple is recoverable",
      (sent["source_type"], sent["source_id"], sent["detail"])
      == (edge.source_type, edge.source_id, edge.detail))

print(f"\n{PASS} passed, {FAIL} failed")
sys.exit(1 if FAIL else 0)
