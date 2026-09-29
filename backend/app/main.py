"""Step 6: FastAPI surface over the pipeline."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, File, Form, HTTPException, Query, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

from pydantic import BaseModel

from . import config
from .analytics import WEIGHTS
from .cases import DEMO_ID, CaseRegistry

registry = CaseRegistry()


def pipeline_for(case: str):
    """Resolve the ?case= parameter to its pipeline, 404 if there is no such case."""
    try:
        return registry.pipeline(case or DEMO_ID)
    except KeyError:
        raise HTTPException(404, f"no investigation {case!r}")


CASE = Query(DEMO_ID, description="which investigation to read")


@asynccontextmanager
async def lifespan(app: FastAPI):
    registry.pipeline(DEMO_ID)      # warm the demo so the first request is fast
    yield


app = FastAPI(
    title="NETRA - criminal network analysis",
    description="Entity extraction -> graph fusion -> centrality -> evidence chain. "
                "Operates on SYNTHETIC, FICTIONAL data only.",
    version="0.1.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"],
)


# Serve the single-file React UI so there is no build step and no CORS hop.
_FRONTEND = config.ROOT / "frontend"
if _FRONTEND.is_dir():
    app.mount("/app", StaticFiles(directory=str(_FRONTEND), html=True), name="frontend")


@app.get("/")
def root():
    """A judge opening the deployed URL should land on the app, not on JSON."""
    return RedirectResponse(url="/app/")


@app.get("/api")
def api_root():
    return {"service": "netra", "data": "SYNTHETIC/FICTIONAL",
            "endpoints": ["/health", "/cases", "/upload", "/graph", "/network",
                          "/influencers", "/evidence/{person_id}", "/entities",
                          "/docs"],
            **registry.pipeline(DEMO_ID).stats()}


@app.get("/health")
def health(case: str = CASE):
    return {"status": "ok", "case": case, **pipeline_for(case).stats()}


# ----------------------------------------------------------------- cases
class NewCase(BaseModel):
    name: str
    description: str = ""


class RenameCase(BaseModel):
    name: str


@app.get("/cases")
def list_cases():
    """Every investigation, with how many source records each one holds."""
    return {"cases": registry.list(), "demo": DEMO_ID}


@app.post("/cases", status_code=201)
def create_case(body: NewCase):
    """Start a fresh, empty investigation. Upload files into it with ?case=<id>."""
    try:
        return registry.create(body.name, body.description)
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.patch("/cases/{case_id}")
def rename_case(case_id: str, body: RenameCase):
    try:
        return registry.rename(case_id, body.name)
    except KeyError:
        raise HTTPException(404, f"no investigation {case_id!r}")
    except ValueError as exc:
        raise HTTPException(400, str(exc))


@app.delete("/cases/{case_id}")
def delete_case(case_id: str):
    try:
        registry.delete(case_id)
    except KeyError:
        raise HTTPException(404, f"no investigation {case_id!r}")
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"deleted": case_id}


# ----------------------------------------------------------------- data
@app.get("/graph")
def graph(case: str = CASE, include_derived: bool = Query(
        False, description="also return the derived Person-Person LINKED_TO edges")):
    """All nodes and edges. Person nodes carry centrality for node sizing."""
    return pipeline_for(case).graph_json(include_derived=include_derived)


@app.get("/network")
def network(case: str = CASE):
    """People-only view in plain language — what the default UI renders."""
    return pipeline_for(case).people_view()


@app.get("/influencers")
def influencers(case: str = CASE, top_n: int = Query(5, ge=1, le=100)):
    """Ranked key people with PageRank / betweenness / composite scores."""
    rows = pipeline_for(case).influencers(top_n)
    return {"count": len(rows), "scoring_weights": WEIGHTS, "influencers": rows}


@app.get("/evidence/{person_id}")
def evidence(person_id: str, case: str = CASE):
    """Full evidence chain behind one person's score."""
    try:
        return pipeline_for(case).evidence(person_id)
    except KeyError:
        raise HTTPException(404, f"no Person node {person_id!r}")


@app.get("/entities")
def entities(case: str = CASE):
    """Per-document extraction output (step 2), for inspection."""
    return {"documents": [d.to_dict() for d in pipeline_for(case).docs]}


@app.post("/upload")
async def upload(file: UploadFile = File(...),
                 source_type: str | None = Form(None),
                 case: str = Query(DEMO_ID)):
    """Accept a new FIR (JSON) / CDR (CSV) / transactions (CSV) file and reprocess."""
    try:
        return pipeline_for(case).ingest(
            file.filename or "upload", await file.read(), source_type)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except Exception as exc:
        raise HTTPException(500, f"{type(exc).__name__}: {exc}")
