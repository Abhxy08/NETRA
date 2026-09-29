"""Entity extraction for FIR narratives and tabular sources (CDR / transactions).

Layered design, because spaCy's en_core_web_sm alone is not good enough on
Indian-language proper nouns. Measured on this corpus it recovers 79% of
PERSON mentions and also emits false positives ("Nagpur" as PERSON).

  L1  spaCy NER                -> PERSON / GPE candidates
  L2  role-cue patterns        -> names in FIR-specific phrasing spaCy missed
                                  ("held by X", "one X", "identified as X")
  L3  corpus roster propagation-> a name found in ANY document is matched back
                                  across ALL documents
  L4  regex identifiers        -> phone / account / vehicle
  L5  precision cleanup        -> resolve PERSON/GPE confusions, canonicalise
  L6  cue-anchored linking     -> attach identifiers to the right person
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Iterable

import spacy

_NLP = None


def nlp():
    global _NLP
    if _NLP is None:
        _NLP = spacy.load("en_core_web_sm")
    return _NLP


# --------------------------------------------------------------------------
# L4: identifier regexes
# --------------------------------------------------------------------------
# Indian mobile: 10 digits starting 6-9, optional +91 / 0 prefix, optional
# separators. Negative lookarounds stop us matching a slice of a longer digit
# run (an account number).
PHONE_RE = re.compile(
    r"(?<![\d])(?:(?:\+?91[\-\s]?)|0)?([6-9]\d{4})[\-\s]?(\d{5})(?![\d])"
)
# Bank account: 11-18 contiguous digits (our synthetic set uses 14).
ACCOUNT_RE = re.compile(r"(?<![\d])(\d{11,18})(?![\d])")
# Indian vehicle plate: MH31CD7890 / MH 31 CD 7890
VEHICLE_RE = re.compile(r"\b([A-Z]{2})[\s\-]?(\d{1,2})[\s\-]?([A-Z]{1,3})[\s\-]?(\d{4})\b")

# --------------------------------------------------------------------------
# L2: role cues. A capitalised name sequence sitting immediately after one of
# these phrases is a person, whatever spaCy thinks.
# --------------------------------------------------------------------------
NAME = r"((?:[A-Z][a-z]+)(?:\s+[A-Z][a-z]+){1,2})"
ROLE_CUE_RES = [
    re.compile(p + r"\s+" + NAME)
    for p in (
        r"\bnamed", r"\bone", r"\bidentified\s+as", r"\bbelonging\s+to",
        r"\bbelongs?\s+to", r"\bheld\s+by", r"\bcontrolled\s+by",
        r"\barranged\s+by", r"\brelayed\s+by", r"\bregistered\s+to",
        r"\bin\s+the\s+name\s+of", r"\bused\s+by", r"\bhanded\s+(?:to|by)",
        r"\bissued\s+to", r"\bthe\s+accused",
        # FIR idiom for naming the person above the accused in the chain. Without
        # these, a handler mentioned only as "instructions from X" is missed
        # whenever spaCy mislabels the name (it calls "Rakesh Sharma" an ORG).
        r"\binstructions\s+(?:from|of)", r"\bat\s+the\s+behest\s+of",
        r"\bdirected\s+by", r"\bon\s+behalf\s+of", r"\borders\s+from",
        r"\bassociate\s+of", r"\bintroduced\s+by",
    )
]

# --------------------------------------------------------------------------
# L6: cue-anchored linking. The cue must sit adjacent to the PERSON side of
# the gap - that is what makes this robust when two persons share a sentence.
# --------------------------------------------------------------------------
FORWARD_GAP_RE = re.compile(   # <Person> [cue ...] <identifier>
    r"[\s,]*(?:who\s+)?(?:uses?|used|maintains?|holds?|operates?|is|was|were|are)\b"
    r"(?:[\s,]+[\w./]+){0,5}[\s,]+",
    re.IGNORECASE,
)
BACKWARD_GAP_RE = re.compile(  # <identifier> [... cue] <Person>
    r"[\s,]*(?:[\w./]+[\s,]+){0,6}?"
    r"(?:belongs?\s+to|belonging\s+to|held\s+by|held\s+in\s+the\s+name\s+of"
    r"|used\s+by|registered\s+to|in\s+the\s+name\s+of|controlled\s+by"
    r"|issued\s+to|of)\s+",
    re.IGNORECASE,
)
MAX_GAP = 120

# Words that spaCy sometimes mislabels as PERSON in this corpus.
STOP_PERSON = {
    "synthetic record", "police station", "investigation", "enquiry",
    "the complainant", "complainant", "accused", "ipc", "ndps",
}

# A firm is not a person. Without this, "Kulkarni Trading Company" becomes a
# Person node and steals Meena Kulkarni's account edge.
ORG_SUFFIX_RE = re.compile(
    r"\b(?:company|co\.?|trading|enterprises?|pvt|ltd|limited|firm|"
    r"corporation|industries|associates|traders|agencies)\b", re.IGNORECASE
)


def is_org(name: str) -> bool:
    return bool(ORG_SUFFIX_RE.search(name))


# --------------------------------------------------------------------------
# canonicalisation
# --------------------------------------------------------------------------
def norm_phone(raw: str) -> str:
    d = re.sub(r"\D", "", raw)
    if len(d) == 12 and d.startswith("91"):
        d = d[2:]
    elif len(d) == 11 and d.startswith("0"):
        d = d[1:]
    return d


def slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", s.lower()).strip("_")


def eid(kind: str, value: str) -> str:
    return f"{kind}:{slug(value) if kind in ('person', 'location', 'organization') else value}"


@dataclass
class Mention:
    text: str
    start: int
    end: int
    method: str          # spacy_ner | role_cue | roster | regex
    sentence: str


@dataclass
class Entity:
    id: str
    type: str            # Person | Phone | Account | Location | Vehicle
    value: str
    mentions: list[Mention] = field(default_factory=list)


@dataclass
class Link:
    source: str
    target: str
    type: str            # USES_PHONE | OWNS_ACCOUNT | USES_VEHICLE | SEEN_AT
    confidence: float
    evidence: str        # the sentence that justifies the link


@dataclass
class DocExtraction:
    doc_id: str
    source_type: str
    entities: list[Entity]
    links: list[Link]
    unattributed: list[str] = field(default_factory=list)

    def to_dict(self) -> dict:
        return {
            "doc_id": self.doc_id,
            "source_type": self.source_type,
            "entities": [asdict(e) for e in self.entities],
            "links": [asdict(l) for l in self.links],
            "unattributed": self.unattributed,
        }


# --------------------------------------------------------------------------
def _candidate_names(text: str) -> set[str]:
    """L1 + L2 for a single document."""
    names: set[str] = set()
    for ent in nlp()(text).ents:
        if ent.label_ == "PERSON":
            n = ent.text.strip()
            if len(n.split()) >= 2 and n.lower() not in STOP_PERSON:
                names.add(n)
    for rx in ROLE_CUE_RES:
        for m in rx.finditer(text):
            n = m.group(1).strip()
            if len(n.split()) >= 2 and n.lower() not in STOP_PERSON:
                names.add(n)
    return names


def build_person_roster(texts: Iterable[str]) -> tuple[list[str], list[str]]:
    """L3: union of every candidate name across the corpus, longest first.

    A name spaCy finds in FIR-1 is then matched back into FIR-2 where it
    missed it. Only multi-token names propagate, so "Farhan" cannot spuriously
    match on its own.
    """
    roster: set[str] = set()
    for t in texts:
        roster |= _candidate_names(t)
    # drop a name that is a strict substring of a longer roster name
    out = []
    for n in sorted(roster, key=lambda s: (-len(s), s)):
        if any(n != o_ and n in o_ for o_ in roster):
            continue
        out.append(n)
    return [n for n in out if not is_org(n)], [n for n in out if is_org(n)]


def first_name_aliases(roster: list[str]) -> dict[str, str]:
    """Map an unambiguous first name back to its full roster name.

    FIRs routinely drop the surname ("saved under the name Farhan"). Only
    first names unique across the roster are aliased, so this cannot merge
    two different suspects.
    """
    counts: dict[str, list[str]] = {}
    for full in roster:
        counts.setdefault(full.split()[0].lower(), []).append(full)
    return {k: v[0] for k, v in counts.items() if len(v) == 1}


def _locations(text: str) -> set[str]:
    return {
        e.text.strip()
        for e in nlp()(text).ents
        if e.label_ in ("GPE", "LOC") and e.text.strip()[0].isupper()
    }


def _sentence_of(doc_sents, pos: int) -> str:
    for s in doc_sents:
        if s[0] <= pos < s[1]:
            return s[2]
    return ""




def extract_fir(doc_id: str, text: str, roster: list[str],
                orgs: list[str] | None = None) -> DocExtraction:
    doc = nlp()(text)
    sents = [(s.start_char, s.end_char, s.text.strip()) for s in doc.sents]

    ents: dict[str, Entity] = {}

    def add(kind: str, value: str, mtext: str, s: int, e: int, method: str) -> str:
        key = eid(kind.lower(), value)
        et = {"person": "Person", "phone": "Phone", "account": "Account",
              "location": "Location", "vehicle": "Vehicle",
              "organization": "Organization"}[kind.lower()]
        if key not in ents:
            ents[key] = Entity(id=key, type=et, value=value)
        ents[key].mentions.append(
            Mention(text=mtext, start=s, end=e, method=method,
                    sentence=_sentence_of(sents, s))
        )
        return key

    # --- persons: roster match over the raw text (L1+L2+L3 already folded in)
    person_spans: list[tuple[int, int, str]] = []
    taken: list[tuple[int, int]] = []
    aliases = first_name_aliases(roster)
    # full names first (longest wins), then unambiguous bare first names
    surface = [(n, n) for n in sorted(roster, key=len, reverse=True)]
    surface += [(a, full) for a, full in aliases.items()]
    for surf, canonical in surface:
        for m in re.finditer(r"\b" + re.escape(surf) + r"\b", text, re.IGNORECASE):
            if any(m.start() < b and a < m.end() for a, b in taken):
                continue
            taken.append((m.start(), m.end()))
            method = "roster" if surf == canonical else "first_name_alias"
            pid = add("person", canonical, m.group(0), m.start(), m.end(), method)
            person_spans.append((m.start(), m.end(), pid))
    person_spans.sort()

    # organisations get their own node type - never a Person
    for name in orgs or []:
        for m in re.finditer(r"\b" + re.escape(name) + r"\b", text):
            add("organization", name, m.group(0), m.start(), m.end(), "roster")

    # --- locations (L5: never let a person name become a location)
    person_words = {w.lower() for n in roster for w in n.split()}
    raw_locs = set()
    for loc in _locations(text):
        parts = loc.split()
        # spaCy merges adjacent city names ("Pune Bengaluru highway"); split
        # when every token is itself a plausible standalone place name.
        if len(parts) > 1 and all(w[0].isupper() for w in parts):
            raw_locs.update(parts)
        else:
            raw_locs.add(loc)
    for loc in raw_locs:
        if loc.lower() in person_words:
            continue
        for m in re.finditer(r"\b" + re.escape(loc) + r"\b", text):
            add("location", loc, m.group(0), m.start(), m.end(), "spacy_ner")

    # --- identifiers (L4) + linking (L6)
    links: list[Link] = []
    unattributed: list[str] = []

    def attach(kind: str, value: str, s: int, e: int, rel: str):
        key = add(kind, value, text[s:e], s, e, "regex")
        sent = _sentence_of(sents, s)
        sent_bounds = next(((a, b) for a, b, t in sents if a <= s < b), (0, len(text)))
        best, best_score, best_gap = None, -1.0, ""
        for ps, pe, pid in person_spans:
            # only a person named in the SAME sentence may claim an identifier
            if not (sent_bounds[0] <= ps < sent_bounds[1]):
                continue
            if pe <= s and s - pe <= MAX_GAP:
                gap = text[pe:s]
                if FORWARD_GAP_RE.fullmatch(gap):
                    score = 100 - len(gap)
                else:
                    score = 10 - len(gap) / 10
            elif ps >= e and ps - e <= MAX_GAP:
                gap = text[e:ps]
                if BACKWARD_GAP_RE.fullmatch(gap):
                    score = 100 - len(gap)
                else:
                    score = 10 - len(gap) / 10
            else:
                continue
            if score > best_score:
                best, best_score, best_gap = pid, score, gap
        if best is None:
            unattributed.append(key)
            return
        conf = 0.95 if best_score > 50 else 0.55
        links.append(Link(source=best, target=key, type=rel, confidence=conf,
                          evidence=sent))

    for m in ACCOUNT_RE.finditer(text):
        attach("account", m.group(1), m.start(1), m.end(1), "OWNS_ACCOUNT")
    for m in PHONE_RE.finditer(text):
        attach("phone", norm_phone(m.group(0)), m.start(), m.end(), "USES_PHONE")
    for m in VEHICLE_RE.finditer(text):
        plate = "".join(m.groups())
        attach("vehicle", plate, m.start(), m.end(), "USES_VEHICLE")

    # --- account -> organisation (an account "in the name of" a firm)
    for org_key in [k for k in ents if k.startswith("organization:")]:
        for om in ents[org_key].mentions:
            ob = next(((a, b) for a, b, t in sents if a <= om.start < b), None)
            if not ob:
                continue
            for acc_key in [k for k in ents if k.startswith("account:")]:
                if any(ob[0] <= am.start < ob[1] for am in ents[acc_key].mentions):
                    links.append(Link(source=acc_key, target=org_key,
                                      type="REGISTERED_TO", confidence=0.9,
                                      evidence=om.sentence))

    # --- person -> location (document-level co-occurrence)
    locs = [k for k in ents if k.startswith("location:")]
    for _, _, pid in person_spans:
        for lk in locs:
            if not any(l.source == pid and l.target == lk for l in links):
                links.append(Link(source=pid, target=lk, type="SEEN_AT",
                                  confidence=0.4,
                                  evidence=f"Both mentioned in {doc_id}"))

    # the same pair can be asserted twice in one document; keep the strongest
    dedup: dict[tuple[str, str, str], Link] = {}
    for l in links:
        k = (l.source, l.target, l.type)
        if k not in dedup or l.confidence > dedup[k].confidence:
            dedup[k] = l
    linked = {l.target for l in dedup.values()}
    return DocExtraction(doc_id=doc_id, source_type="FIR",
                         entities=list(ents.values()),
                         links=list(dedup.values()),
                         unattributed=sorted(set(unattributed) - linked))


def extract_corpus(fir_path: str | Path) -> tuple[list[DocExtraction], list[str]]:
    data = json.loads(Path(fir_path).read_text())
    docs = data["documents"]
    roster, orgs = build_person_roster(d["text"] for d in docs)
    return [extract_fir(d["fir_id"], d["text"], roster, orgs) for d in docs], roster
