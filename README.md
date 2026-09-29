---
title: NETRA
emoji: 🕸️
colorFrom: red
colorTo: gray
sdk: docker
app_port: 7860
pinned: false
license: mit
short_description: Criminal network analysis with an explainable evidence trail
---

# NETRA — Criminal Network Analysis

> **All data in this repository is synthetic and fictional.** Names, phone
> numbers, bank accounts, vehicle registrations and addresses were invented for
> this demo. They do not refer to any real person, account or case.

Ingests FIR text, call detail records and financial transactions; extracts
entities; fuses them into a single relationship graph; ranks the most central
people; and — the differentiator — returns a **complete evidence chain** for
every score, tracing each point back to the exact source row that produced it.

Everything runs locally and free. No paid APIs.

---

## Quick start

### 0. Prerequisites
Python 3.11+ (developed on 3.14). Docker is optional — see *Graph backend*.

### 1. Install
```bash
python -m venv .venv
.venv/bin/pip install -r backend/requirements.txt
.venv/bin/python -m spacy download en_core_web_sm
```

### 2. (Optional) Start Neo4j
```bash
docker compose up -d          # Neo4j 5.26 + GDS, browser at http://localhost:7474
```
Credentials: `neo4j` / `sihdemo123`. Wait for the healthcheck to go green
(~30 s) before starting the backend. **If you skip this, everything still
works** — the app falls back to an in-process NetworkX store automatically.

### 3. Run the pipeline (steps 1–5, no server needed)
```bash
.venv/bin/python scripts/run_pipeline.py
```
Prints a report and writes `data/processed/{entities,graph,influencers,evidence}.json`
for direct inspection.

### 4. Run the backend (steps 6–7)
```bash
./run.sh
```
That is the whole thing — it creates the virtualenv on first run if it is
missing, then serves the API *and* the UI on one port. Equivalent long form:
```bash
.venv/bin/python -m uvicorn app.main:app --app-dir backend --host 127.0.0.1 --port 8000
```
Set `PORT=8080 ./run.sh` to use a different port. `Ctrl+C` stops it; closing the
terminal also stops it.

### 5. Open the frontend
<http://localhost:8000/app> — the React + Cytoscape.js UI is served by the
backend itself, so there is no separate frontend build or dev server.

React, ReactDOM, Babel and Cytoscape are vendored into `frontend/vendor/`
(~3.4 MB) so the demo works with **no internet** — important if the venue wifi
is unreliable. If a local file is missing the page falls back to cdnjs.

**Two views.** The app opens in **Simple view**: people only, sized and coloured
by importance, with every number said out loud — "connected to 8 people · 20
calls · Rs 18.50 lakh moved · 3 police reports" instead of "composite 1.000".
Clicking a **line** answers *what connects these two?* — the relationship in one
sentence, a count of calls / transfers / reports, and every underlying record.
Clicking a **person** answers *why this person?* in a paragraph with no jargon in it,
lists their closest connections as sentences ("3 phone calls (13 min), 4 money
transfers worth Rs 11.45 lakh and named together in 1 police report"), and hides
the raw records behind one button. **Analyst view** (top right) restores the
full technical graph — every entity type, every identifier, PageRank and
betweenness as numbers.

Simple view is a *reduction*, not a different answer: `/network` draws the same
Person-to-Person projection that the centrality is actually computed on, so
nothing is distorted by simplifying the picture. `tests/test_api.py` asserts the
plain view conserves evidence exactly (per-person totals = 2 x per-link totals)
and that the generated explanations contain none of the words *pagerank*,
*betweenness*, *centrality*, *weight*, *node* or *edge*.

**The analyst layout.** A force layout has nothing to work with here — phones
and accounts carry one edge each, so they collapse into a ball in the middle.
The structure is already known, though: every identifier belongs to exactly one
person. So the analyst view places it deterministically instead, in columns —
places · people (by rank) · phones · accounts · vehicles — with **each person's
identifiers on that person's own row**, identifiers nobody owns grouped apart at
the bottom, and calls/transfers drawn as arcs within their column (a straight
line there would run through the nodes in between). Measured in the browser:
0 overlapping node pairs against 4–5 for the force layout. Untick *tidy layout*
for the force version.

**Reading the analyst graph.** Location, vehicle and firm nodes are hidden by default:
everyone is "seen at" Mumbai or Nagpur, so those hubs connect everything to
everything and bury the finding that matters — Rakesh Sharma is the only bridge
between the Nagpur narcotics cluster and the Mumbai money cluster. The checkbox
brings them back. Parallel edges are collapsed to one line per
(source, type, target), thickened by how many records it carries, so 146 source
records draw as 74 readable links; the evidence panel still lists every
individual record. Phone and account nodes are labelled with their last 4
digits, with the full identifier in the evidence panel. Nodes left with no edges
are not drawn.

Verified in headless Chromium (both views): the page renders, the console is
clean, clicking a person loads their explanation and full evidence chain, the
record list expands to 37 cards with plain-language labels, clicking a line
opens the relationship panel with all of its source records (both views), and
the analyst toggle behaves (26 nodes / 74 links with context off, 36 / 112 on).

## Deploying it (Hugging Face Spaces)

The app is one container serving both the API and the UI, so a deploy is one
push. Spaces is free, needs no card, and only sleeps after 48 hours idle — so
judges opening the link during a demo will not hit a cold start.

```bash
# one-time: this project is not a git repo yet
git init && git add -A && git commit -m "NETRA"

# create a Space at huggingface.co/new-space  ->  SDK: Docker, Blank template
git remote add space https://huggingface.co/spaces/<your-username>/netra
git push space main
```

The build takes a few minutes (spaCy and scipy are large). When it finishes the
Space URL opens straight into the UI — `/` redirects to `/app/`, and the API
stays available at `/api`, `/docs`, `/network` and the rest.

`Dockerfile` pins the spaCy model at build time so nothing is downloaded at
boot, forces `GRAPH_BACKEND=networkx` (no Neo4j to connect to, and skipping the
attempt removes a startup delay), and runs a single worker on purpose — the
graph and the per-case pipelines are held in memory, so a second worker would
serve a different copy of the state. Cold start is about 3 seconds.

**What does not survive a restart.** The Spaces disk is ephemeral: the demo
dataset ships in the image and reloads every boot, but investigations created
through the UI and files uploaded into them are wiped when the Space rebuilds
or wakes from sleep. That is fine for a demo. Making uploads permanent needs
somewhere durable to put them — a free Postgres (Supabase, Neon) or object
storage holding the case files instead of the local filesystem. Nothing in the
project uses a database today.

It is a plain container, so any process host works the same way:

```bash
docker build -t netra . && docker run -p 7860:7860 netra
```

Render, Railway and Fly.io all take the same Dockerfile. Vercel does not: its
serverless functions cap at 250 MB (these dependencies are ~560 MB) and its
filesystem is read-only, so uploads would silently fail.

### 6. Run the tests
```bash
.venv/bin/python tests/test_api.py          # 77 assertions, end-to-end
.venv/bin/python tests/test_neo4j_store.py  # 15 assertions, Neo4j code path
```

---

## API

| Endpoint | Purpose |
|---|---|
| `GET  /health` | backend in use, node/edge counts |
| `GET  /graph` | full graph as `{nodes, edges}` for Cytoscape |
| `GET  /network` | **plain-language people-only view** — what the default UI draws |
| `GET  /influencers?top_n=5` | ranked central people with scores |
| `GET  /evidence/{person_id}` | **the evidence chain** (see below) |
| `GET  /entities` | per-document extraction output (step 2) |
| `GET  /cases` | every investigation and how many records each holds |
| `POST /cases` | start a new, empty investigation |
| `PATCH/DELETE /cases/{id}` | rename or remove one (the demo is protected) |
| `POST /upload?case=<id>` | ingest a new FIR JSON / CDR CSV / transactions CSV and rebuild |

Every read endpoint takes `?case=<id>`, defaulting to `demo`.

**Investigations.** The picker in the top bar switches between datasets, and
**+ New investigation** starts an empty one. Each investigation is its own
corpus on disk (`data/cases/<id>/`) with its own three source files, so what you
upload into one is invisible to the others — the test suite asserts that a file
added to a new case leaves the demo at exactly 9 people and 38 nodes. A fresh
case is genuinely empty: no demo records are copied in, and the UI shows a start
screen until you add the first file. The demo dataset cannot be deleted or
renamed. Note the synthetic-data banner changes on a case you created — your own
files are not fictional, so it warns that findings are automated inferences to
verify instead.

**FIRs as PDF or text.** A real FIR is a PDF export or a text dump, not the
JSON this project's own corpus happens to use, so `/upload` accepts `.pdf`,
`.txt` and `.json`. `documents.py` pulls the text layer out of a PDF (pypdf),
undoes the line-wrapping — carefully, because an identifier is only attributed
to a person named in the *same sentence*, so a stray newline would break the
link — and reads `FIR No. / Crime No.`, date, police station, district and
sections out of the header. Fields it cannot find are left **empty rather than
invented**, and `parsed_fields` records what was actually read. A scanned PDF
with no text layer is refused with an instruction to OCR it first, not silently
ingested as an empty document.

Sample files to try the upload with live in `data/samples/` — two FIR PDFs, three
text FIRs in different header styles (one with no header at all), and matching
CDR / transaction CSVs. Regenerate them with
`.venv/bin/python scripts/make_samples.py`.

**Adding data from the UI.** The **+ Add data** button (top right) takes a new
police report (.json), call-record export (.csv) or bank-transfer file (.csv) by
drag-and-drop or file picker. The file type is auto-detected from its header,
or you can say which it is. On upload the whole pipeline re-runs — names and
numbers are re-extracted, links rebuilt, centrality recalculated — and the view
refreshes. New people enter the ranking on their own: uploading a report naming
"Kiran Joshi", a name that appears nowhere in the code or the seed data, adds
them to the network and the list grows from 9 people to 10.

`person_id` accepts `rakesh_sharma`, `person:rakesh_sharma` or the URL-encoded
`person%3Arakesh_sharma`.

### Evidence chain
```json
{
  "person": "Rakesh Sharma",
  "score": 1.0,
  "scores": {"pagerank": 0.23914, "betweenness": 0.625, "degree": 16},
  "narrative": "...plain-English summary...",
  "summary": {"total_records": 35,
              "by_type": {"call": 20, "transaction": 7, "fir_mention": 8}},
  "identity_evidence": [{"type": "identity_phone",
                         "detail": "Rakesh Sharma is linked to phone 9822041567",
                         "quote": "Rakesh Sharma is reportedly reachable on 9822041567.",
                         "source": "FIR-2025-0431 (FIR)", "confidence": 0.95}],
  "evidence": [{"type": "transaction", "direction": "incoming",
                "counterparty": "Meena Kulkarni",
                "detail": "INR 220,000 transferred 40400556677889 -> 50100234567891 ...",
                "source": "TXN-003 (TRANSACTIONS)", "source_id": "TXN-003",
                "weight": 1.5, "resolved_via": ["40400556677889", "50100234567891"]}]
}
```
Every element of every score is attributable. The test suite proves this by
**conservation**: 38 attributable CDR rows × 2 endpoints = 76 call records
across all people, and the API returns exactly 76. Same for transactions
(14 × 2 = 28) and FIR co-mentions (18 pairs × 2 = 36).

---

## Current results

| # | Person | PageRank | Betweenness | Composite |
|---|---|---|---|---|
| 1 | Rakesh Sharma | 0.23914 | 0.6250 | 1.000 |
| 2 | Meena Kulkarni | 0.13701 | 0.2500 | 0.486 |
| 3 | Farhan Sheikh | 0.11653 | 0.0536 | 0.287 |
| 4 | Vikram Deshmukh | 0.11795 | 0.0000 | 0.247 |
| 5 | Imran Qureshi | 0.09615 | 0.0000 | 0.201 |

Rakesh Sharma is the designed answer: he appears in three of the four FIRs and
is the only bridge between the Nagpur narcotics cluster and the Mumbai money
cluster. Betweenness (0.625, far ahead of everything else) is what surfaces
that — PageRank alone would understate it.

---

## Project structure

```
data/raw/           firs.json (4 FIRs), cdr.csv (45 rows), transactions.csv (26 rows)
data/samples/       sample uploads: FIR PDFs, text FIRs, CDR/transaction CSVs
data/cases/<id>/    one user-created investigation (meta.json + its 3 sources)
data/processed/     pipeline output, safe to delete and regenerate
backend/app/
  extraction.py     step 2 — six-layer entity extraction
  loader.py         step 3 — fuses all three sources into one GraphModel
  graph_store.py    Neo4j / NetworkX behind one interface, auto-selected
  analytics.py      step 4 — Person↔Person projection + PageRank/betweenness
  evidence.py       step 5 — the evidence chain
  pipeline.py       orchestration, ingest, caching
  plain.py          the non-specialist view: people, sentences and rupees
  cases.py          investigations: one corpus + one pipeline each
  documents.py      PDF / text FIR intake: text layer, header fields
  main.py           step 6 — FastAPI
  model.py          Node / Edge / GraphModel
frontend/index.html step 7 — single-file React + Cytoscape.js, no build step
frontend/vendor/     React/ReactDOM/Babel/Cytoscape, vendored for offline use
scripts/run_pipeline.py   CLI for steps 2–5
scripts/make_samples.py   regenerates data/samples/
tests/              test_api.py (77), test_neo4j_store.py (15)
docker-compose.yml  Neo4j 5.26 Community + Graph Data Science
```

---

## How it works

**Extraction (step 2).** spaCy `en_core_web_sm` alone recalled only 79 % of the
people in these FIRs — it missed *Rakesh Sharma* and *Vikram Deshmukh*, and
misfiled *Nagpur* as a PERSON. That is a known weakness on Indian proper nouns.
So extraction is layered: spaCy NER, plus role-cue patterns
(`named X`, `the accused X`, `belonging to X`), plus a **corpus roster** — a
name confirmed in any document is matched back across all documents — plus
regex for phones, accounts and vehicle plates. Result on this corpus: **100 %
person recall, 13/13 identifier attributions correct, 0 wrong**.

**Linking identifiers to people.** A phone or account is attributed only to a
person named in the *same sentence*, and the regex cue must sit adjacent to the
person side of the gap. That constraint is what stops `9765410298` (Farhan's)
from being attributed to Rakesh when both are named in one paragraph.

**Graph (step 3).** Heterogeneous: `Person`, `Phone`, `Account`, `Location`,
`Vehicle`, `Organization`, joined by `CALLED`, `TRANSFERRED_TO`,
`MENTIONED_WITH`, `USES_PHONE`, `OWNS_ACCOUNT`, `USES_VEHICLE`, `SEEN_AT`,
`REGISTERED_TO`. **Every edge carries `source_type`, `source_id` and a
human-readable `detail`** — that provenance triple is what makes step 5
possible at all, and it is written at ingest time, never reconstructed later.

**Analytics (step 4).** Calls happen between phones and money between accounts,
but centrality is a question about *people*. So the graph is projected down to a
homogeneous Person↔Person `LINKED_TO` network, each derived edge carrying the
list of original edges that produced it. PageRank runs directed and weighted;
betweenness runs undirected with `distance = 1/weight`.

**Evidence (step 5).** Reading those contribution lists back out is the whole
feature. Nothing is recomputed or inferred at query time.

---

## Graph backend

`GRAPH_BACKEND` (env var) is `auto` by default:

- **`auto`** — try Neo4j, fall back to NetworkX with a printed notice
- **`neo4j`** — require Neo4j, fail loudly if unreachable
- **`networkx`** — never touch Neo4j

Analytics results are **identical either way**. NetworkX computes PageRank and
betweenness directly; when Neo4j is up, the derived `LINKED_TO` edges are also
persisted so GDS can project them natively (`gds.pageRank`, `gds.betweenness`).
The brief allowed falling back to NetworkX, so NetworkX is the guaranteed path
and Neo4j is the upgrade.

### Status of the Neo4j path — read this
The Neo4j path has **never been executed against a live server**, because Docker
is not installed on the machine this was built on (`docker` is not on `PATH` and
`localhost:7687` refuses connections). It is written, syntax-checked, and
covered by `tests/test_neo4j_store.py`, which drives the real store code against
a fake driver and asserts that every property it sends is a type Neo4j can
actually store. That test caught a genuine bug — the derived `LINKED_TO` edges
carry a list of dicts, which the driver cannot store, so `load()` would have
crashed on first contact with a real instance; properties are now JSON-encoded
on write and decoded on read.

Cypher syntax and GDS behaviour are still unverified. Run `docker compose up -d`
and then the test suite to close that gap. If anything fails there, set
`GRAPH_BACKEND=networkx` — the demo is unaffected.

---

## Assumptions made

Flagged deliberately, as requested. Each is a judgement call, not a fact from
the data.

1. **Phone/account ownership** is inferred from same-sentence proximity to a
   role cue. Confidence `0.95` when a cue anchors the link
   (*"belonging to Farhan Sheikh"*), `0.55` on the sentence-scoped fallback.
   Both enter the graph; the confidence is exposed in the evidence chain so a
   reviewer can discount the weak ones.
2. **Edge weights** are `TRANSFERRED_TO 1.5`, `CALLED 1.0`, `MENTIONED_WITH 0.5`
   — money weighted above contact, contact above mere co-mention. Chosen for
   plausibility, not calibrated against outcomes. Change them in
   `analytics.py:WEIGHTS`.
3. **Composite score** = mean of PageRank and betweenness, each min-max
   normalised to the top scorer. Equal weighting is a choice; it is what lets a
   bridge like Rakesh Sharma outrank a merely busy node.
4. **`MENTIONED_WITH` means co-occurrence in the same FIR — not a proven
   association.** Two people named in one FIR get an edge even if the FIR
   describes them as unconnected. This is the weakest inference in the system,
   which is why it carries the lowest weight and is labelled `fir_mention`
   rather than something stronger in the evidence output.
5. **Unattributed identifiers are excluded from centrality.** Two phone numbers
   (`9812377654`, `7045891230`) and two accounts (`60200987654321`,
   `20200334455667`) appear in the CDR/transaction files but are never tied to a
   person in any FIR. The 19 CDR/transaction rows involving them (7 calls,
   12 transfers) are carried in the graph but contribute to nobody's centrality,
   rather than being guessed at. This is why Anil Kamble ranks low despite being an accused —
   his phone is never stated in a FIR. In a real deployment this list is the
   investigator's work queue.
6. **Two vehicles** (`MH31CD7890`, `MH04GH5678`) stay unattributed for the same
   reason: no person is named in their sentence.
7. **CSV schemas are assumed fixed** — CDR as
   `row_id,caller_number,receiver_number,timestamp,duration_sec,cell_tower`,
   transactions as
   `row_id,sender_account,receiver_account,amount_inr,timestamp,channel,reference`.
   `POST /upload` sniffs headers to tell the two apart but does not adapt to
   different column names.
8. **Phone numbers are normalised to 10 digits**, stripping `+91`/`0` prefixes,
   so the same subscriber written three ways collapses to one node.
9. **Names are matched case-insensitively after normalisation, with unambiguous
   first-name aliasing** — a bare "Farhan" resolves to "Farhan Sheikh" only when
   exactly one roster name starts with it. Genuine namesakes would merge
   incorrectly; real systems disambiguate on an ID number.

---

## Known limitations

- Single-process, in-memory pipeline; a rebuild re-reads all source files.
- Investigations are separate on disk and in memory, but with the Neo4j backend
  they share one database, so switching case reloads it. NetworkX keeps a store
  per case and needs no reload.
- Uploads are deduplicated — FIRs by `fir_id`, CSV rows by `row_id` — so the same
  file can be added twice without duplicating records.
- No authentication on the API. Demo only.
- Betweenness is exact, not sampled — fine at this scale, quadratic beyond a
  few thousand nodes.
- Two vehicles are never drawn because nothing links them to a person; they
  are reported as unattributed in the pipeline output instead.
- Scanned FIRs need OCR first; no OCR engine is bundled.
- `en_core_web_sm` is the smallest spaCy model; `md`/`lg` would improve NER, but
  the layered extractor was the higher-leverage fix.
