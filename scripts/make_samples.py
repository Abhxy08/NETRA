#!/usr/bin/env python
"""Generate the sample upload files in data/samples/.

These exist so the upload flow can be demonstrated with the kind of file a
police station actually produces — a PDF export and a plain-text dump — rather
than the hand-authored JSON the seed corpus uses. Every one is fictional and
says so in its own text.

    .venv/bin/python scripts/make_samples.py

Needs reportlab for the PDFs (`pip install reportlab`); the text files are
written regardless.
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "data" / "samples"

# Deliberately three different header styles, because real forms differ by
# state and the parser has to cope with more than one layout.
FIR_0731_PDF = """\
FIRST INFORMATION REPORT

FIR No.: 0731/2025
Date of Registration: 14/03/2025
Police Station: Shivajinagar
District: Pune
U/S: IPC 420, 120B

SYNTHETIC RECORD - FICTIONAL. A written complaint was received at this police
station regarding a fraudulent investment scheme operated from a rented office
in Pune. Enquiry revealed that the scheme is run by one Nikhil Bhosale, who
uses mobile number 9765004411 and maintains account 77700112233445 in his own
name. Statements collected from complainants indicate that collections were
handed over to one Sunita Rane, who was contacted on 9822776655. The said
Nikhil Bhosale is known to take instructions from Rakesh Sharma of Pune. A
vehicle bearing registration MH14XY9911 registered to Nikhil Bhosale was used
to transport cash. Investigation is continuing."""

FIR_0802_PDF = """\
FIRST INFORMATION REPORT (FORM IF1)

F.I.R. Number: 0802/2025
Dated: 27/03/2025
P.S.: Vashi
District: Thane
Acts & Sections: IPC 406, 409

SYNTHETIC RECORD - FICTIONAL. The complainant, a transport contractor, reported
that consignments booked through his firm were being diverted. Enquiry revealed
that the bookings were arranged by one Sunita Rane, who uses 9822776655, acting
on behalf of Rakesh Sharma. Payments for the diverted consignments were credited
to account 88811122233344 belonging to Sunita Rane and thereafter moved to
account 50100234567891. A tempo bearing registration MH43PQ2277 was used for the
transfers. One Nikhil Bhosale was also seen at the yard in Thane on two
occasions."""

TIP_TXT = """\
Crime No. 145/2025
Dated: 2025-05-09
Thana: Andheri East
District: Mumbai Suburban
Under Sections: IPC 384, 506

SYNTHETIC RECORD - FICTIONAL. The complainant stated that one Deepak Salvi, who
uses 9700112233, visited his shop and demanded money. Deepak Salvi operates
account 99900011122233. The complainant further stated that Deepak Salvi acts
on the instructions of Sunita Rane and that a second man, identified as Ganesh
Pawar, waited outside in a car bearing registration MH01ZZ4455. Ganesh Pawar is
believed to use 9811223344."""

BARE_TXT = """\
SYNTHETIC RECORD - FICTIONAL. An informant reported that one Ganesh Pawar, who
uses 9811223344, collects cash every week at Thane and hands it to Deepak Salvi.
The informant stated that the money is deposited into account 99900011122233.
No further particulars were furnished."""

SAMPLE_CDR = """\
row_id,caller_number,receiver_number,timestamp,duration_sec,cell_tower
CDR-S01,9765004411,9822776655,2025-03-15T09:20:00,210,Pune-Shivajinagar-02
CDR-S02,9822776655,9822041567,2025-03-15T11:05:00,340,Mumbai-Vashi-06
CDR-S03,9700112233,9822776655,2025-05-10T14:12:00,95,Mumbai-Andheri-03
CDR-S04,9811223344,9700112233,2025-05-11T18:40:00,150,Thane-Wagle-01
CDR-S05,9765004411,9822041567,2025-03-18T08:55:00,275,Pune-Shivajinagar-02
"""

SAMPLE_TXN = """\
row_id,sender_account,receiver_account,amount_inr,timestamp,channel,reference
TXN-S01,77700112233445,88811122233344,320000,2025-03-16T10:30:00,NEFT,consultancy
TXN-S02,88811122233344,50100234567891,290000,2025-03-20T15:10:00,RTGS,settlement
TXN-S03,99900011122233,88811122233344,110000,2025-05-12T12:00:00,IMPS,collection
"""


def write_pdf(path: Path, text: str) -> bool:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.lib.units import mm
        from reportlab.pdfgen import canvas
    except ImportError:
        return False
    cv = canvas.Canvas(str(path), pagesize=A4)
    cv.setFont("Helvetica", 11)
    y = 275 * mm
    for line in text.split("\n"):
        if y < 20 * mm:
            cv.showPage()
            cv.setFont("Helvetica", 11)
            y = 275 * mm
        cv.drawString(20 * mm, y, line)
        y -= 6 * mm
    cv.save()
    return True


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    made: list[str] = []

    for name, body in (("fir_0731_pune_fraud.txt", FIR_0731_PDF),
                       ("fir_0802_thane_diversion.txt", FIR_0802_PDF),
                       ("fir_145_andheri_extortion.txt", TIP_TXT),
                       ("informant_tip_no_header.txt", BARE_TXT)):
        (OUT / name).write_text(body + "\n")
        made.append(name)

    (OUT / "sample_cdr.csv").write_text(SAMPLE_CDR)
    (OUT / "sample_transactions.csv").write_text(SAMPLE_TXN)
    made += ["sample_cdr.csv", "sample_transactions.csv"]

    ok = True
    for name, body in (("fir_0731_pune_fraud.pdf", FIR_0731_PDF),
                       ("fir_0802_thane_diversion.pdf", FIR_0802_PDF)):
        if write_pdf(OUT / name, body):
            made.append(name)
        else:
            ok = False

    print(f"wrote {len(made)} files to {OUT}")
    for m in sorted(made):
        print(f"  {m:34} {(OUT / m).stat().st_size:>7,} bytes")
    if not ok:
        print("\nPDFs skipped: reportlab is not installed "
              "(.venv/bin/pip install reportlab)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
