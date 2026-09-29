"""Investigations (cases): several independent datasets side by side.

Each case owns a directory holding the same three source files the demo uses,
so a case is just another corpus — nothing about extraction, graph building or
scoring changes. A new case starts empty and fills up as files are uploaded.

    data/raw/                the built-in demo corpus (case id "demo")
    data/cases/<id>/         meta.json + firs.json + cdr.csv + transactions.csv

Pipelines are cached per case, so switching back to a case you already opened
does not recompute it.
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime, timezone
from pathlib import Path

from . import config
from .pipeline import CDR_HEADER, TXN_HEADER, Pipeline

DEMO_ID = "demo"
DEMO_NAME = "Demo — synthetic SIH dataset"


def slug(name: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    return s[:48] or "case"


class CaseRegistry:
    def __init__(self, root: Path | None = None):
        self.root = Path(root or config.DATA_CASES)
        self.root.mkdir(parents=True, exist_ok=True)
        self._pipelines: dict[str, Pipeline] = {}
        # Which case the graph store currently holds. Only matters for Neo4j,
        # where every Pipeline talks to the same database and a rebuild wipes
        # whatever was there; the in-process NetworkX store is per-pipeline.
        self._loaded: str | None = None

    # ------------------------------------------------------------------ paths
    def dir_for(self, case_id: str) -> Path:
        return config.DATA_RAW if case_id == DEMO_ID else self.root / case_id

    def meta_path(self, case_id: str) -> Path:
        return self.dir_for(case_id) / "meta.json"

    def exists(self, case_id: str) -> bool:
        if case_id == DEMO_ID:
            return True
        d = self.dir_for(case_id)
        return d.is_dir() and (d / "firs.json").exists()

    # ------------------------------------------------------------------ CRUD
    def meta(self, case_id: str) -> dict:
        if case_id == DEMO_ID:
            return {"id": DEMO_ID, "name": DEMO_NAME, "builtin": True,
                    "created": "", "description":
                    "The four synthetic FIRs, 45 call records and 26 transfers "
                    "this prototype ships with."}
        p = self.meta_path(case_id)
        m = json.loads(p.read_text()) if p.exists() else {"id": case_id, "name": case_id}
        m["builtin"] = False
        return m

    def list(self) -> list[dict]:
        out = [self._with_counts(DEMO_ID)]
        for d in sorted(self.root.iterdir() if self.root.exists() else []):
            if d.is_dir() and (d / "firs.json").exists():
                out.append(self._with_counts(d.name))
        return out

    def _with_counts(self, case_id: str) -> dict:
        m = dict(self.meta(case_id))
        d = self.dir_for(case_id)
        try:
            firs = len(json.loads((d / "firs.json").read_text())["documents"])
        except Exception:
            firs = 0
        m["files"] = {"firs": firs,
                      "cdr": self._rows(d / "cdr.csv"),
                      "transactions": self._rows(d / "transactions.csv")}
        m["empty"] = not any(m["files"].values())
        return m

    @staticmethod
    def _rows(path: Path) -> int:
        if not path.exists():
            return 0
        lines = [l for l in path.read_text().splitlines() if l.strip()]
        return max(0, len(lines) - 1)   # minus the header

    def create(self, name: str, description: str = "") -> dict:
        name = (name or "").strip()
        if not name:
            raise ValueError("an investigation needs a name")
        base = slug(name)
        case_id, i = base, 2
        while self.exists(case_id):
            case_id, i = f"{base}-{i}", i + 1

        d = self.dir_for(case_id)
        d.mkdir(parents=True, exist_ok=True)
        # an investigation starts genuinely empty - headers only, no rows
        (d / "firs.json").write_text(json.dumps(
            {"_disclaimer": "Working corpus for one investigation.",
             "documents": []}, indent=2))
        (d / "cdr.csv").write_text(CDR_HEADER)
        (d / "transactions.csv").write_text(TXN_HEADER)
        meta = {"id": case_id, "name": name, "description": description.strip(),
                "created": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        (d / "meta.json").write_text(json.dumps(meta, indent=2))
        return self._with_counts(case_id)

    def delete(self, case_id: str) -> None:
        if case_id == DEMO_ID:
            raise ValueError("the demo dataset cannot be deleted")
        if not self.exists(case_id):
            raise KeyError(case_id)
        shutil.rmtree(self.dir_for(case_id))
        self._pipelines.pop(case_id, None)
        if self._loaded == case_id:
            self._loaded = None

    def rename(self, case_id: str, name: str) -> dict:
        if case_id == DEMO_ID:
            raise ValueError("the demo dataset cannot be renamed")
        if not self.exists(case_id):
            raise KeyError(case_id)
        m = self.meta(case_id)
        m["name"] = (name or "").strip() or m["name"]
        m.pop("builtin", None)
        self.meta_path(case_id).write_text(json.dumps(m, indent=2))
        return self._with_counts(case_id)

    # ------------------------------------------------------------- pipelines
    def pipeline(self, case_id: str) -> Pipeline:
        if not self.exists(case_id):
            raise KeyError(case_id)
        p = self._pipelines.get(case_id)
        if p is None:
            p = Pipeline(self.dir_for(case_id))
            p.rebuild()
            self._pipelines[case_id] = p
            self._loaded = case_id
            return p
        # With Neo4j every pipeline writes to the same database, so a case that
        # was loaded earlier is no longer in the store. Reload it on switch.
        if p.store.backend == "neo4j" and self._loaded != case_id:
            p.rebuild()
            self._loaded = case_id
        return p
