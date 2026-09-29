import os
from pathlib import Path

# Project root = two levels above this file (backend/app/config.py). Anchoring
# on this means the API works whether you launch from the repo root or backend/.
ROOT = Path(__file__).resolve().parents[2]

NEO4J_URI = os.getenv("NEO4J_URI", "bolt://localhost:7687")
NEO4J_USER = os.getenv("NEO4J_USER", "neo4j")
NEO4J_PASSWORD = os.getenv("NEO4J_PASSWORD", "sihdemo123")

# "auto" -> use Neo4j if reachable, else the in-process NetworkX store.
# Force one with GRAPH_BACKEND=neo4j | networkx.
GRAPH_BACKEND = os.getenv("GRAPH_BACKEND", "auto")

DATA_RAW = Path(os.getenv("DATA_RAW", ROOT / "data" / "raw"))
DATA_PROCESSED = Path(os.getenv("DATA_PROCESSED", ROOT / "data" / "processed"))
# one directory per user-created investigation; the demo lives in DATA_RAW
DATA_CASES = Path(os.getenv("DATA_CASES", ROOT / "data" / "cases"))
