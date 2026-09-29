"""End-to-end test of the whole pipeline through the HTTP surface.

Run:  .venv/bin/python tests/test_api.py
"""
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient          # noqa: E402
from app.main import app                            # noqa: E402

PASS, FAIL = [], []


def _make_pdf(text: str) -> bytes | None:
    """A real PDF to read back, so the PDF path is tested on an actual PDF."""
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas
    except ImportError:
        return None
    import io
    buf = io.BytesIO()
    cv = canvas.Canvas(buf, pagesize=A4)
    cv.setFont("Helvetica", 11)
    y = 270 * mm
    for line in text.split("\n"):
        cv.drawString(20 * mm, y, line)
        y -= 6 * mm
    cv.save()
    return buf.getvalue()


def check(name, cond, extra=""):
    (PASS if cond else FAIL).append(name)
    print(f"  {'PASS' if cond else 'FAIL'}  {name}" + (f"  -- {extra}" if extra else ""))


with TestClient(app) as c:
    print("\n[1] /health")
    h = c.get("/health").json()
    check("200 + backend reported", h["status"] == "ok", f"backend={h['backend']}")
    check("38 nodes loaded", h["nodes"] == 38, f"got {h['nodes']}")
    check("146 edges loaded", h["edges"] == 146, f"got {h['edges']}")
    check("all 6 node types present", len(h["node_types"]) == 6, str(h["node_types"]))

    print("\n[2] /entities  (step 2 extraction)")
    ents = c.get("/entities").json()["documents"]
    check("4 FIRs extracted", len(ents) == 4)
    persons = {e["value"] for d in ents for e in d["entities"] if e["type"] == "Person"}
    expected = {"Rakesh Sharma", "Imran Qureshi", "Vikram Deshmukh", "Sanjay Patil",
                "Farhan Sheikh", "Meena Kulkarni", "Devendra Rao", "Anil Kamble",
                "Priya Nair"}
    check("all 9 suspects extracted", persons == expected, str(expected ^ persons))
    orgs = {e["value"] for d in ents for e in d["entities"] if e["type"] == "Organization"}
    check("firm classified as Organization not Person",
          orgs == {"Kulkarni Trading Company"}, str(orgs))

    print("\n[3] /graph")
    g = c.get("/graph").json()
    check("nodes + edges returned", len(g["nodes"]) == 38 and len(g["edges"]) == 146)
    pnodes = [n for n in g["nodes"] if n["type"] == "Person"]
    check("every Person node carries a score",
          all("score" in n and "pagerank" in n for n in pnodes))
    check("every edge carries provenance",
          all(e.get("source_id") for e in g["edges"]))
    gd = c.get("/graph?include_derived=true").json()
    check("derived LINKED_TO edges available",
          len([e for e in gd["edges"] if e["type"] == "LINKED_TO"]) == 37,
          str(len([e for e in gd["edges"] if e["type"] == "LINKED_TO"])))

    print("\n[4] /influencers  (step 4)")
    inf = c.get("/influencers?top_n=5").json()
    names = [r["name"] for r in inf["influencers"]]
    check("returns exactly 5", len(names) == 5, str(names))
    check("Rakesh Sharma ranked #1 (the designed broker)", names[0] == "Rakesh Sharma")
    check("scores strictly ranked",
          all(inf["influencers"][i]["composite_score"] >= inf["influencers"][i + 1]["composite_score"]
              for i in range(4)))
    check("Rakesh has top betweenness (bridges the two clusters)",
          inf["influencers"][0]["betweenness"] > inf["influencers"][1]["betweenness"])
    check("scoring weights disclosed", inf["scoring_weights"] == {
        "TRANSFERRED_TO": 1.5, "CALLED": 1.0, "MENTIONED_WITH": 0.5})

    print("\n[5] /evidence/{person_id}  (step 5)")
    ev = c.get("/evidence/rakesh_sharma").json()
    check("rank + score present", ev["rank"] == 1 and ev["score"] == 1.0)
    check("35 evidence records", ev["summary"]["total_records"] == 35,
          str(ev["summary"]))
    check("all three source types represented",
          set(ev["summary"]["by_type"]) == {"call", "transaction", "fir_mention"})
    check("every evidence item names a source row",
          all(e["source_id"] and e["source_type"] for e in ev["evidence"]))
    check("identity evidence quotes the FIR sentence",
          all(i["quote"] for i in ev["identity_evidence"]))
    check("narrative generated", len(ev["narrative"]) > 100)
    cdr_ids = {e["source_id"] for e in ev["evidence"] if e["source_type"] == "CDR"}
    check("CDR rows are real row ids", all(i.startswith("CDR-") for i in cdr_ids))
    check("accepts prefixed id too",
          c.get("/evidence/person:rakesh_sharma").json()["rank"] == 1)
    check("404 on unknown person", c.get("/evidence/nobody_here").status_code == 404)

    # conservation: every person's evidence must reconcile with the raw rows
    print("\n[6] evidence conservation vs raw sources")
    allinf = c.get("/influencers?top_n=100").json()["influencers"]
    tot = {"call": 0, "transaction": 0, "fir_mention": 0}
    for r in allinf:
        s = c.get(f"/evidence/{r['person_id']}").json()["summary"]["by_type"]
        for k, v in s.items():
            tot[k] += v
    # 38 of 45 CDR rows have BOTH ends attributed to a person -> 76 person-records
    check("call records reconcile (38 attributable calls x2)", tot["call"] == 76, str(tot))
    check("transaction records reconcile (14 attributable x2)", tot["transaction"] == 28, str(tot))
    check("fir co-mentions reconcile (18 pairs x2)", tot["fir_mention"] == 36, str(tot))

    print("\n[7] /network  (plain-language view)")
    net = c.get("/network").json()
    check("people returned", len(net["people"]) == 9, len(net["people"]))
    top = net["people"][0]
    check("ranked, top is Rakesh Sharma", top["name"] == "Rakesh Sharma", top["name"])
    check("importance is a word, not a number",
          top["importance"] == "Very high", top["importance"])
    check("headline reads as English", "connected to 8 people" in top["headline"],
          top["headline"])
    check("explanation names the bridging role",
          "path between groups" in top["why"], top["why"][:80])
    check("explanation carries no jargon",
          not any(w in top["why"].lower()
                  for w in ("pagerank", "betweenness", "centrality", "weight",
                            "node", "edge")), top["why"][:120])
    check("amounts formatted in lakh/crore", "lakh" in top["headline"], top["headline"])
    check("closest connections listed", len(top["closest"]) == 3, len(top["closest"]))
    check("link summaries are sentences",
          all("phone call" in l["summary"] or "transfer" in l["summary"]
              or "police report" in l["summary"] for l in net["links"]),
          [l["summary"] for l in net["links"][:2]])
    check("strength is a word", net["links"][0]["strength"] in
          ("Very strong", "Strong", "Moderate", "Weak"), net["links"][0]["strength"])
    # the simple view must not invent or drop relationships
    pairs = {tuple(sorted((l["source"], l["target"]))) for l in net["links"]}
    check("one link per pair, both directions merged",
          len(pairs) == len(net["links"]), (len(pairs), len(net["links"])))
    check("every link carries its own records",
          all(len(l["evidence"]) == l["records"] for l in net["links"]),
          [(l["records"], len(l["evidence"])) for l in net["links"][:3]])
    check("link records name a real source row",
          all(r["source"].startswith(("CDR-", "TXN-", "FIR-"))
              for l in net["links"] for r in l["evidence"])) 
    ev_total = sum(c.get("/evidence/" + p["id"]).json()["summary"]["total_records"]
                   for p in net["people"])
    link_total = sum(l["records"] for l in net["links"])
    # every record joins exactly two people, so the per-person evidence totals
    # must come to twice the per-link totals — nothing invented, nothing dropped
    check("plain view conserves the evidence (each record seen by 2 people)",
          ev_total == link_total * 2, (ev_total, link_total))

    print("\n[8] investigations (cases)")
    listing = c.get("/cases").json()
    ids = [x["id"] for x in listing["cases"]]
    # the user may have investigations of their own on disk; only require ours
    check("demo case is listed first", ids[0] == "demo", ids)
    check("demo reports its file counts",
          listing["cases"][0]["files"] == {"firs": 4, "cdr": 45, "transactions": 26},
          listing["cases"][0]["files"])

    made = c.post("/cases", json={"name": "Test Case One"})
    check("case created", made.status_code == 201, made.status_code)
    cid = made.json()["id"]
    check("id is slugged from the name", cid == "test-case-one", cid)
    check("a new case starts genuinely empty", made.json()["empty"] is True,
          made.json()["files"])
    try:
        check("empty case serves an empty network",
              c.get(f"/network?case={cid}").json()["people"] == [])
        check("empty case does not crash /graph",
              c.get(f"/graph?case={cid}").json()["stats"]["nodes"] == 0)
        check("unknown case is a 404", c.get("/network?case=nope").status_code == 404)
        check("the demo cannot be deleted", c.delete("/cases/demo").status_code == 400)

        fir = {"documents": [{"fir_id": "FIR-T-1", "date": "2025-03-01",
                              "police_station": "X", "district": "Pune",
                              "sections": "IPC 420",
                              "text": "SYNTHETIC RECORD. One Arjun Mehta, who uses "
                                      "9812345678, met one Ravi Kumar at Pune."}]}
        up = c.post(f"/upload?case={cid}",
                    files={"file": ("t.json", json.dumps(fir), "application/json")})
        check("upload into a case succeeds", up.status_code == 200, up.text[:120])
        names = [p["name"] for p in c.get(f"/network?case={cid}").json()["people"]]
        check("people from the uploaded file appear",
              sorted(names) == ["Arjun Mehta", "Ravi Kumar"], names)
        # the point of cases: they must not leak into each other
        demo_names = [p["name"] for p in c.get("/network?case=demo").json()["people"]]
        check("the demo is untouched by another case's upload",
              len(demo_names) == 9 and "Arjun Mehta" not in demo_names, demo_names)
        check("case data does not leak into the demo graph",
              c.get("/graph?case=demo").json()["stats"]["nodes"] == 38)

        # re-uploading the same file must not duplicate anything
        again = c.post(f"/upload?case={cid}",
                       files={"file": ("t.json", json.dumps(fir), "application/json")})
        check("re-uploading a FIR adds nothing", again.json()["records_added"] == 0,
              again.json())
        csv = ("row_id,caller_number,receiver_number,timestamp,duration_sec,cell_tower\n"
               "CDR-T1,9812345678,9823456789,2025-03-02T10:00:00,60,Pune-01\n")
        c.post(f"/upload?case={cid}", files={"file": ("c.csv", csv, "text/csv")})
        dup = c.post(f"/upload?case={cid}", files={"file": ("c.csv", csv, "text/csv")})
        check("re-uploading a CSV adds no duplicate rows",
              dup.json()["records_added"] == 0, dup.json())
    finally:
        c.delete(f"/cases/{cid}")
    check("case deleted", cid not in [x["id"] for x in c.get("/cases").json()["cases"]],
          cid)

    print("\n[9] FIRs as PDF / text, not just JSON")
    from app import documents

    pdf_bytes = _make_pdf(
        "FIRST INFORMATION REPORT\n\nFIR No.: 0731/2025\n"
        "Date of Registration: 14/03/2025\nPolice Station: Shivajinagar\n"
        "District: Pune\nU/S: IPC 420, 120B\n\n"
        "SYNTHETIC RECORD. Enquiry revealed that the scheme is run by one "
        "Nikhil Bhosale, who uses mobile number 9765004411 and maintains "
        "account 77700112233445 in his own name. Collections were handed to "
        "one Sunita Rane, who was contacted on 9822776655.")
    if pdf_bytes:
        doc = documents.from_upload("fir_0731.pdf", pdf_bytes)[0]
        check("PDF header: fir number", doc["fir_id"] == "0731/2025", doc["fir_id"])
        check("PDF header: date normalised", doc["date"] == "2025-03-14", doc["date"])
        check("PDF header: station", doc["police_station"] == "Shivajinagar",
              doc["police_station"])
        check("PDF header: district not bled into the next field",
              doc["district"] == "Pune", doc["district"])
        check("PDF header: sections", doc["sections"] == "IPC 420, 120B", doc["sections"])
    else:
        print("  skip  reportlab not installed; PDF generation unavailable")

    txt = (b"Crime No. 145/2025\nDated: 2025-05-09\nThana: Andheri East\n"
           b"District: Mumbai Suburban\nUnder Sections: IPC 384, 506\n\n"
           b"SYNTHETIC RECORD. One Deepak Salvi, who uses 9700112233, demanded "
           b"money and operates account 99900011122233.")
    t = documents.from_upload("note.txt", txt)[0]
    check("text file: 'Crime No.' recognised", t["fir_id"] == "145/2025", t["fir_id"])
    check("text file: all header fields found",
          len(t["parsed_fields"]) == 5, t["parsed_fields"])

    bare = documents.from_upload(
        "tip.txt", b"SYNTHETIC RECORD. An informant reported that one Ganesh Pawar, "
                   b"who uses 9811223344, collects cash every week at Thane.")[0]
    check("a file with no header still works", bare["fir_id"] == "tip", bare["fir_id"])
    check("missing fields are left empty, not invented",
          bare["police_station"] == "" and bare["parsed_fields"] == [],
          (bare["police_station"], bare["parsed_fields"]))

    scanned = b"%PDF-1.4\n%fake\n"
    try:
        documents.from_upload("scan.pdf", scanned)
        check("a scanned PDF is rejected with advice", False, "no error raised")
    except ValueError as exc:
        check("a scanned PDF is rejected with advice",
              "scan" in str(exc).lower() or "could not read" in str(exc).lower(), str(exc))

    # end to end: a PDF must produce people in a real case
    cid2 = c.post("/cases", json={"name": "Pdf Intake"}).json()["id"]
    try:
        if pdf_bytes:
            r = c.post(f"/upload?case={cid2}",
                       files={"file": ("fir_0731.pdf", pdf_bytes, "application/pdf")})
            check("PDF upload is detected as a FIR",
                  r.status_code == 200 and r.json()["source_type"] == "FIR", r.text[:120])
            got = sorted(p["name"] for p in c.get(f"/network?case={cid2}").json()["people"])
            check("people are extracted straight from the PDF",
                  got == ["Nikhil Bhosale", "Sunita Rane"], got)
    finally:
        c.delete(f"/cases/{cid2}")

    print("\n[10] POST /upload")
    tmp = Path(tempfile.mkdtemp())
    backup = {f: (ROOT / "data/raw" / f).read_bytes()
              for f in ("firs.json", "cdr.csv", "transactions.csv")}
    try:
        new_cdr = "row_id,caller_number,receiver_number,timestamp,duration_sec,cell_tower\n" \
                  "CDR-901,9822041567,9632044811,2025-03-01T10:00:00,300,Pune-Kothrud-04\n"
        r = c.post("/upload", files={"file": ("more_cdr.csv", new_cdr, "text/csv")},
                   data={"source_type": "CDR"})
        check("CDR upload accepted", r.status_code == 200, r.text[:120])
        check("1 record added", r.json()["records_added"] == 1)
        check("graph grew", r.json()["graph"]["edges"] == 147, str(r.json()["graph"]["edges"]))
        check("new row reachable in evidence",
              any(e["source_id"] == "CDR-901"
                  for e in c.get("/evidence/rakesh_sharma").json()["evidence"]))

        new_fir = json.dumps({"documents": [{
            "fir_id": "FIR-2025-0999", "date": "2025-03-02", "district": "Pune",
            "text": "SYNTHETIC RECORD. A complaint names one Kiran Joshi who is "
                    "reachable on 9812345678 and who met Rakesh Sharma in Pune."}]})
        r = c.post("/upload", files={"file": ("new_fir.json", new_fir, "application/json")},
                   data={"source_type": "FIR"})
        check("FIR upload accepted", r.status_code == 200, r.text[:120])
        check("new suspect entered the graph",
              any(n["label"] == "Kiran Joshi"
                  for n in c.get("/graph").json()["nodes"]), "")
        r = c.post("/upload", files={"file": ("junk.bin", b"\x00nonsense")},
                   data={"source_type": "BOGUS"})
        check("bad source_type rejected with 400", r.status_code == 400, str(r.status_code))
    finally:
        for f, b in backup.items():
            (ROOT / "data/raw" / f).write_bytes(b)
        shutil.rmtree(tmp, ignore_errors=True)

print(f"\n{'='*60}\n  {len(PASS)} passed, {len(FAIL)} failed")
if FAIL:
    print("  FAILED:", ", ".join(FAIL))
print("="*60)
sys.exit(1 if FAIL else 0)
