#!/usr/bin/env python3
"""resume-tailor helper. One script, several commands:

  rt.py to-docx  MASTER.pdf OUT.docx           Word copy of a PDF master (layout, links, rules kept)
  rt.py info     FILE                          text + page count of a .docx / .pdf / .txt / .md resume
  rt.py score    RESUME keywords.json          ATS score (70% required, 20% preferred, 10% title)
  rt.py apply    MASTER.docx edits.json OUT.docx   edit the Word resume in place, keeping its formatting
  rt.py render   FILE.docx --pages N --out DIR     make the PDF, check the page count, render PNGs to look at
  rt.py check    FILE                          fail if any placeholder text is left (X%, [Company], TBD...)
  rt.py filename --first NAME --company CO --title TITLE [--suffix CoverLetter] [--taken a.pdf b.pdf] [--dir D]
  rt.py cover-letter letter.json OUT.pdf --like MASTER.docx [--keep-docx]

Needs: python-docx, pypdf, LibreOffice (soffice). to-docx also needs pdf2docx (pip install pdf2docx).
Every command prints JSON on stdout. Exit code 0 = ok, 1 = error, 2 = check failed.
"""

from __future__ import annotations

import argparse
import copy
import difflib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
import warnings

warnings.filterwarnings("ignore")

# ---------------------------------------------------------------- helpers


def out(obj, code: int = 0):
    print(json.dumps(obj, indent=1, ensure_ascii=False))
    sys.exit(code)


def fail(msg: str, code: int = 1, **extra):
    out({"ok": False, "error": msg, **extra}, code)


def soffice_pdf(src: Path, outdir: Path) -> Path:
    """Convert a document to PDF with LibreOffice. Returns the PDF path."""
    exe = shutil.which("soffice") or shutil.which("libreoffice")
    if not exe:
        fail("LibreOffice (soffice) is not installed; it is needed to make PDFs.")
    profile = Path(tempfile.gettempdir()) / "rt_lo_profile"
    cmd = [exe, f"-env:UserInstallation=file://{profile}", "--headless", "--convert-to", "pdf",
           "--outdir", str(outdir), str(src)]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    pdf = outdir / (src.stem + ".pdf")
    if res.returncode != 0 or not pdf.exists():
        fail("PDF conversion failed", detail=(res.stderr or res.stdout)[-500:])
    return pdf


def pdf_pages(pdf: Path) -> int:
    from pypdf import PdfReader

    return len(PdfReader(str(pdf)).pages)


def pdf_text(pdf: Path) -> str:
    from pypdf import PdfReader

    return "\n".join((p.extract_text() or "") for p in PdfReader(str(pdf)).pages)


def docx_text(path: Path) -> str:
    import docx

    d = docx.Document(str(path))
    parts = [p.text for p in d.paragraphs]
    for t in d.tables:  # resumes should not use tables, but read them if present
        for row in t.rows:
            parts.append(" | ".join(c.text for c in row.cells))
    return "\n".join(parts)


def file_text(path: Path) -> str:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return pdf_text(path)
    if ext == ".docx":
        return docx_text(path)
    if ext in (".txt", ".md"):
        return path.read_text(encoding="utf-8", errors="replace")
    fail(f"Unsupported resume format {ext}. Use .pdf, .docx, .txt or .md (convert .doc/.odt/.rtf with soffice first).")


def file_pages(path: Path) -> int | None:
    ext = path.suffix.lower()
    if ext == ".pdf":
        return pdf_pages(path)
    if ext == ".docx":
        with tempfile.TemporaryDirectory() as td:
            return pdf_pages(soffice_pdf(path, Path(td)))
    return None


def norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip()


# Text that must never reach a submitted resume or cover letter.
PLACEHOLDER_PATTERNS = [
    (r"\[[^\]\n]{0,60}\]", "bracketed placeholder like [Company]"),
    (r"\{[^}\n]{0,60}\}", "curly-brace placeholder"),
    (r"<[^>\n]{1,40}>", "angle-bracket placeholder"),
    (r"\b(TBD|TBA|TODO|XXX+|lorem ipsum)\b", "TBD / TODO / XXX"),
    (r"(?<![A-Za-z0-9])[XN]{1,3}\s?%", "unfilled percentage like X%"),
    (r"\$\s?[XN]{1,3}\b", "unfilled amount like $X"),
    (r"(?<![A-Za-z0-9])[XN]{1,3}\+?\s(years?|yrs|months?|users|customers|records|rows|hours|days|weeks|teams|projects|people|engineers|clients)\b",
     "unfilled number like X years"),
    (r"\b(Your Name|Company Name|Hiring Manager Name|Job Title Here|Insert\b)", "template text"),
]


def placeholders(text: str) -> list[dict]:
    found = []
    for pat, why in PLACEHOLDER_PATTERNS:
        for m in re.finditer(pat, text, flags=re.I if "TBD" in pat or "Your Name" in pat else 0):
            start = max(0, m.start() - 30)
            found.append({"text": m.group(0), "why": why, "context": norm(text[start:m.end() + 30])})
    return found


# ---------------------------------------------------------------- to-docx


def _add_hyperlink(paragraph, text: str, url: str, like_run):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.opc.constants import RELATIONSHIP_TYPE as RT

    r_id = paragraph.part.relate_to(url, RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    rpr = copy.deepcopy(like_run._r.rPr) if like_run is not None and like_run._r.rPr is not None else OxmlElement("w:rPr")
    for tag in ("w:color", "w:u"):
        for el in rpr.findall(qn(tag)):
            rpr.remove(el)
    color = OxmlElement("w:color")
    color.set(qn("w:val"), "0563C1")
    underline = OxmlElement("w:u")
    underline.set(qn("w:val"), "single")
    rpr.append(color)
    rpr.append(underline)
    run.append(rpr)
    t = OxmlElement("w:t")
    t.text = text
    t.set(qn("xml:space"), "preserve")
    run.append(t)
    link.append(run)
    paragraph._p.append(link)


def _restore_links(d, pdf_path: Path) -> list[str]:
    """pdf2docx drops hyperlinked words. Put each link back as a real hyperlink."""
    import pymupdf

    W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    by_line: dict[str, list[tuple[str, str]]] = {}
    for page in pymupdf.open(str(pdf_path)):
        words = page.get_text("words")
        for link in page.get_links():
            uri = link.get("uri")
            anchor = norm(page.get_textbox(link["from"])) if uri else ""
            if not anchor:
                continue
            y = (link["from"].y0 + link["from"].y1) / 2
            line = norm(" ".join(w[4] for w in sorted((w for w in words if w[1] - 1 <= y <= w[3] + 1),
                                                     key=lambda w: w[0])))
            if anchor in line and (anchor, uri) not in by_line.setdefault(line, []):
                by_line[line].append((anchor, uri))
    restored = []
    for line, links in by_line.items():
        bare = line
        for anchor, _ in links:
            bare = bare.replace(anchor, "", 1)
        bare = bare.replace(" ", "")
        target = next((p for p in d.paragraphs if p.text.strip() and
                       p.text.replace(" ", "") in (bare, line.replace(" ", ""))), None)
        if target is None:
            continue
        like = next((r for r in target.runs if r.text.strip()), None)
        rpr = copy.deepcopy(like._r.rPr) if like is not None and like._r.rPr is not None else None
        for r in list(target._p.findall(W + "r")) + list(target._p.findall(W + "hyperlink")):
            target._p.remove(r)

        def plain(text):
            run = target.add_run(text)
            if rpr is not None:
                run._r.insert(0, copy.deepcopy(rpr))

        pos = 0
        for anchor, uri in sorted(links, key=lambda a: line.find(a[0])):
            i = line.find(anchor, pos)
            if i < 0:
                continue
            if i > pos:
                plain(line[pos:i])
            _add_hyperlink(target, anchor, uri, like)
            pos = i + len(anchor)
            restored.append(anchor)
        if pos < len(line):
            plain(line[pos:])
    return restored


def _is_heading(p) -> bool:
    t = p.text.strip()
    letters = re.sub(r"[^A-Za-z]", "", t)
    return bool(t) and len(t) < 60 and letters.isupper() and len(letters) >= 4 and all(
        (r.bold or not r.text.strip()) for r in p.runs)


def _add_bottom_border(p):
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    ppr = p._p.get_or_add_pPr()
    bdr = OxmlElement("w:pBdr")
    bottom = OxmlElement("w:bottom")
    for k, v in (("w:val", "single"), ("w:sz", "6"), ("w:space", "1"), ("w:color", "000000")):
        bottom.set(qn(k), v)
    bdr.append(bottom)
    ppr.append(bdr)


def cmd_to_docx(a):
    src, dst = Path(a.src), Path(a.dst)
    if src.suffix.lower() != ".pdf":
        fail("to-docx expects a .pdf master")
    try:
        import logging

        logging.disable(logging.WARNING)
        from pdf2docx import Converter
    except ImportError:
        fail("pdf2docx is not installed. Run: pip install pdf2docx")
    import docx
    from docx.shared import Pt
    import pymupdf

    conv = Converter(str(src))
    conv.convert(str(dst))
    conv.close()

    d = docx.Document(str(dst))
    links = _restore_links(d, src)

    # Section-heading rules: the PDF draws one horizontal line per heading.
    pdf = pymupdf.open(str(src))
    rules = 0
    for page in pdf:
        for dr in page.get_drawings():
            r = dr["rect"]
            if r.width > 150 and r.height < 2.5:
                rules += 1
    paras = d.paragraphs
    first_i = next((i for i, p in enumerate(paras) if p.text.strip()), -1)
    headings = [p for i, p in enumerate(paras) if i != first_i and _is_heading(p)]
    ruled = 0
    if headings and rules >= len(headings):
        for p in headings:
            _add_bottom_border(p)
            ruled += 1

    # Bullets: wrapped lines line up under the text, not under the bullet.
    bullets = 0
    for p in d.paragraphs:
        if re.match(r"^\s*[•▪●◦·\-–]\s", p.text):
            pf = p.paragraph_format
            left = pf.left_indent or 0
            pf.left_indent = left + Pt(9)
            pf.first_line_indent = -Pt(9)
            bullets += 1
    d.save(str(dst))

    # Verify: same page count, same words, ATS-safe (no tables).
    with tempfile.TemporaryDirectory() as td:
        copy_pdf = soffice_pdf(dst, Path(td))
        pages_copy, pages_master = pdf_pages(copy_pdf), pdf_pages(src)
        words_master = norm(pdf_text(src)).split()
        words_copy = norm(pdf_text(copy_pdf)).split()
    similarity = difflib.SequenceMatcher(None, words_master, words_copy, autojunk=False).ratio()
    d2 = docx.Document(str(dst))
    report = {
        "ok": pages_copy == pages_master and similarity >= 0.95 and len(d2.tables) == 0,
        "word_copy": str(dst),
        "pages_master": pages_master,
        "pages_copy": pages_copy,
        "text_similarity": round(similarity, 3),
        "tables": len(d2.tables),
        "links_restored": links,
        "heading_rules": ruled,
        "bullets_indented": bullets,
    }
    if not report["ok"]:
        report["advice"] = ("The Word copy differs from the PDF. Render both and compare; if it is not usable, "
                            "build the Word copy by hand from the PDF text, keeping the same sections and order.")
    out(report, 0 if report["ok"] else 2)


# ---------------------------------------------------------------- info / score / check


def cmd_info(a):
    path = Path(a.file)
    text = file_text(path)
    out({"ok": True, "file": str(path), "pages": file_pages(path), "words": len(text.split()), "text": text})


def _keyword_hits(text_low: str, term: str) -> int:
    total = 0
    for v in term.split("|"):
        v = v.strip().lower()
        if v:
            total += len(re.findall(r"(?<![a-z0-9])" + re.escape(v) + r"(?![a-z0-9])", text_low))
    return total


def score_text(text: str, k: dict) -> dict:
    low = text.lower()

    def cov(lst):
        if not lst:
            return 1.0, []
        miss = [t for t in lst if _keyword_hits(low, t) == 0]
        return 1 - len(miss) / len(lst), miss

    rq, rq_miss = cov(k.get("required", []))
    pf, pf_miss = cov(k.get("preferred", []))
    tw = [w for w in re.findall(r"[a-z0-9+#/]+", k.get("title", "").lower()) if len(w) > 2]
    tt = sum(1 for w in tw if re.search(r"(?<![a-z0-9])" + re.escape(w) + r"(?![a-z0-9])", low)) / len(tw) if tw else 1.0
    stuffed = {t: n for t in k.get("required", []) + k.get("preferred", []) if (n := _keyword_hits(low, t)) > 3}
    return {
        "score": round(100 * (0.7 * rq + 0.2 * pf + 0.1 * tt)),
        "required_pct": round(rq * 100),
        "preferred_pct": round(pf * 100),
        "title_pct": round(tt * 100),
        "missing_required": rq_miss,
        "missing_preferred": pf_miss,
        "overused": stuffed,
    }


def cmd_score(a):
    k = json.loads(Path(a.keywords).read_text(encoding="utf-8"))
    out({"ok": True, **score_text(file_text(Path(a.file)), k)})


def cmd_check(a):
    found = placeholders(file_text(Path(a.file)))
    out({"ok": not found, "placeholders": found}, 0 if not found else 2)


# ---------------------------------------------------------------- apply


def _unbullet(t: str) -> str:
    return re.sub(r"^[•▪●◦·\-–]\s*", "", t)


def cmd_apply(a):
    import docx

    d = docx.Document(a.master)
    edits = json.loads(Path(a.edits).read_text(encoding="utf-8"))

    def find(anchor: str):
        key = _unbullet(norm(anchor))
        hits = [p for p in d.paragraphs if key and _unbullet(norm(p.text)).startswith(key)]
        if len(hits) != 1:
            fail(f"anchor matched {len(hits)} paragraphs (needs exactly 1): {anchor!r}",
                 candidates=[norm(p.text)[:80] for p in hits][:5])
        return hits[0]

    def set_text(p, new: str):
        runs = p.runs
        old = p.text
        # "Label: items" lines (skills) keep a bold label.
        if runs and runs[0].bold and ":" in old[:50] and ":" in new[:50]:
            label, rest = new.split(":", 1)
            runs[0].text = label + ": "
            body = runs[1] if len(runs) > 1 else p.add_run()
            body.text = rest.lstrip()
            for r in runs[2:]:
                r.text = ""
            return
        bullet = re.match(r"^(\s*[•▪●◦·\-–]\s+)", old)
        if bullet and not re.match(r"^\s*[•▪●◦·\-–]\s", new):
            new = bullet.group(1) + new
        if not runs:
            p.add_run(new)
            return
        runs[0].text = new
        for r in runs[1:]:
            r.text = ""

    changed = 0
    for anchor, new in edits.get("replace", {}).items():
        set_text(find(anchor), new)
        changed += 1
    for anchor, new_texts in edits.get("insert_after", {}).items():
        ref = find(anchor)
        for text in reversed(new_texts if isinstance(new_texts, list) else [new_texts]):
            el = copy.deepcopy(ref._p)
            ref._p.addnext(el)
            from docx.text.paragraph import Paragraph

            set_text(Paragraph(el, ref._parent), text)
            changed += 1
    for group in edits.get("order", []):
        ps = [find(x) for x in group]
        elems = [p._p for p in ps]
        parent = elems[0].getparent()
        first = min(elems, key=lambda e: parent.index(e))
        anchor_prev = first.getprevious()
        for e in elems:
            parent.remove(e)
        if anchor_prev is None:
            for e in reversed(elems):
                parent.insert(0, e)
        else:
            for e in reversed(elems):
                anchor_prev.addnext(e)
        changed += 1
    for anchor in edits.get("delete", []):
        p = find(anchor)
        p._p.getparent().remove(p._p)
        changed += 1

    text = "\n".join(p.text for p in d.paragraphs)
    found = placeholders(text)
    if found:
        fail("placeholder text left; not saved", code=2, placeholders=found)
    d.save(a.out)
    out({"ok": True, "saved": a.out, "edits_applied": changed})


# ---------------------------------------------------------------- render


def cmd_render(a):
    src = Path(a.file)
    outdir = Path(a.out)
    outdir.mkdir(parents=True, exist_ok=True)
    pdf = src if src.suffix.lower() == ".pdf" else soffice_pdf(src, outdir)
    pages = pdf_pages(pdf)
    text = pdf_text(pdf)
    found = placeholders(text)
    pngs = []
    if shutil.which("pdftoppm"):
        prefix = outdir / (pdf.stem + "_page")
        subprocess.run(["pdftoppm", "-png", "-r", str(a.dpi), str(pdf), str(prefix)], check=False)
        pngs = sorted(str(x) for x in outdir.glob(pdf.stem + "_page*.png"))
    last_fill = None
    try:
        import pymupdf

        doc = pymupdf.open(str(pdf))
        last = doc[-1]
        bottoms = [b[3] for b in last.get_text("blocks") if b[4].strip()]
        last_fill = round(max(bottoms) / last.rect.height, 2) if bottoms else 0
    except Exception:
        pass
    ok = (a.pages is None or pages == a.pages) and not found
    out({
        "ok": ok,
        "pdf": str(pdf),
        "pages": pages,
        "expected_pages": a.pages,
        "last_page_filled": last_fill,
        "placeholders": found,
        "png": pngs,
    }, 0 if ok else 2)


# ---------------------------------------------------------------- filename

SENIORITY = [
    (r"\bsenior\b|\bsr\b\.?", "Sr."),
    (r"\bjunior\b|\bjr\b\.?", "Jr."),
    (r"\bprincipal\b", "Prin."),
    (r"\bassociate\b", "Assoc."),
    (r"\blead\b", "Lead"),
    (r"\bstaff\b", "Staff."),
    (r"\bhead of\b|\bhead\b", "Head."),
    (r"\bchief\b", "Chief"),
]
PHRASES = [
    ("artificial intelligence", "AI"), ("generative ai", "GenAI"), ("gen ai", "GenAI"), ("genai", "GenAI"),
    ("machine learning", "ML"), ("deep learning", "DL"), ("natural language processing", "NLP"),
    ("large language model", "LLM"), ("computer vision", "CV"),
    ("data engineering", "DE"), ("data engineer", "DE"), ("data scientist", "DS"), ("data science", "DS"),
    ("data analyst", "DA"), ("data analytics", "DA"), ("data architect", "DArch"),
    ("analytics engineer", "AE"), ("business intelligence", "BI"), ("business analyst", "BA"),
    ("software development engineer in test", "SDET"), ("software development engineer", "SDE"),
    ("software engineering", "SWE"), ("software engineer", "SWE"), ("software developer", "SDE"),
    ("site reliability engineer", "SRE"), ("site reliability", "SRE"), ("devops engineer", "DevOps"),
    ("full stack", "FS"), ("full-stack", "FS"), ("front end", "FE"), ("front-end", "FE"), ("frontend", "FE"),
    ("back end", "BE"), ("back-end", "BE"), ("backend", "BE"), ("quality assurance", "QA"),
    ("product manager", "PM"), ("project manager", "PM"), ("program manager", "PgM"),
    ("solutions architect", "SA"), ("solution architect", "SA"), ("cloud engineer", "CE"),
    ("database administrator", "DBA"), ("platform engineer", "PE"), ("mlops engineer", "MLOps"),
    ("scrum master", "SM"), ("technical writer", "TW"), ("user experience", "UX"), ("user interface", "UI"),
]
WORDS = {
    "engineer": "E", "engineers": "E", "engineering": "E", "developer": "Dev", "development": "Dev",
    "architect": "Arch", "analyst": "A", "scientist": "S", "manager": "Mgr", "consultant": "Cons",
    "administrator": "Admin", "specialist": "Spec", "designer": "Des", "director": "Dir",
    "ai": "AI", "ml": "ML", "bi": "BI", "etl": "ETL", "qa": "QA", "sre": "SRE", "llm": "LLM", "nlp": "NLP",
    "devops": "DevOps", "mlops": "MLOps", "sql": "SQL", "aws": "AWS", "gcp": "GCP", "dba": "DBA",
}
# Platform and language names stay whole: "Azure Data Engineer" -> AzureDE.
KEEP = {w.lower(): w for w in (
    "Azure", "Snowflake", "Databricks", "Python", "Java", "Scala", "Golang", "Rust", "Cloud", "Salesforce",
    "SAP", "Oracle", "Celonis", "Tableau", "Kafka", "Spark", "React", "Angular", "Node", "Android", "iOS",
    ".NET", "Workday", "ServiceNow", "Informatica", "Mainframe", "Linux", "Network", "Security", "Healthcare")}
FILLER = {"of", "and", "the", "for", "with", "in", "a", "an", "to", "at", "&", "i", "ii", "iii", "iv", "v",
          "remote", "hybrid", "onsite", "contract", "c2c", "w2", "fulltime", "full-time", "role", "position"}
COMPANY_SUFFIX = re.compile(r"\b(inc|incorporated|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|plc|gmbh|pvt|private)\b\.?", re.I)


def role_short(title: str) -> str:
    t = title.lower()
    # Keep the core title: drop location / visa / team details after a separator.
    t = re.split(r"\s[-–—|:]\s|\s?[(\[]|,|\s-|–|—|::|\|", t)[0] or t
    seniority = ""
    for pat, short in SENIORITY:
        if re.search(pat, t):
            seniority = short
            t = re.sub(pat, " ", t)
            break
    t = re.sub(r"\b\d+\b", " ", t)  # levels like "Engineer 4"
    for phrase, short in PHRASES:
        t = re.sub(r"\b" + re.escape(phrase) + r"\b", f" {short} ", t)
    parts = []
    for w in re.findall(r"[A-Za-z][A-Za-z.+#-]*", t):
        if w.lower() in FILLER:
            continue
        if w.lower() in KEEP:
            parts.append(KEEP[w.lower()])
        elif w.isupper() or w in ("GenAI", "DArch", "DevOps", "MLOps", "PgM"):
            parts.append(w)
        else:
            parts.append(WORDS.get(w.lower(), w[0].upper()))
    core = "".join(parts) or "Role"
    if not seniority:
        return core
    return seniority + core if seniority.endswith(".") else f"{seniority}-{core}"


GENERIC_CO = {"software", "solutions", "solution", "technologies", "technology", "tech", "systems", "services",
              "group", "consulting", "global", "labs", "holdings", "international", "enterprises", "the",
              "it", "infotech", "infosystems", "digital", "partners", "staffing", "usa", "us", "america"}


def company_short(company: str) -> str:
    c = COMPANY_SUFFIX.sub(" ", company or "")
    words = re.findall(r"[A-Za-z0-9]+", c)
    core = [w for w in words if w.lower() not in GENERIC_CO]
    words = core or words[:1]
    name = ""
    for w in words:
        piece = w if w.isupper() else w[:1].upper() + w[1:]
        if name and len(name) + len(piece) > 20:
            break
        name += piece
    return (name or "Company")[:24]


def cmd_filename(a):
    first = re.findall(r"[A-Za-z]+", a.first or "")
    first = (first[0].capitalize() if first else "Resume")
    base = f"{first}_{company_short(a.company)}_{role_short(a.title)}"
    if a.suffix:
        base += f"_{a.suffix}"
    ext = "." + a.ext.lstrip(".")
    taken = set(x.lower() for x in (a.taken or []))
    if a.dir and Path(a.dir).is_dir():
        taken |= {p.name.lower() for p in Path(a.dir).iterdir()}
    name, n = base + ext, 1
    while name.lower() in taken:
        n += 1
        name = f"{base}_v{n}{ext}"
    out({"ok": True, "filename": name})


# ---------------------------------------------------------------- cover letter


def cmd_cover_letter(a):
    import docx
    from docx.shared import Pt
    from collections import Counter

    spec = json.loads(Path(a.letter).read_text(encoding="utf-8"))
    required = ["name", "contact", "date", "salutation", "paragraphs", "closing"]
    missing = [k for k in required if not spec.get(k)]
    if missing:
        fail(f"letter.json is missing: {', '.join(missing)}")

    font_name, font_size, margins = "Arial", Pt(10.5), None
    if a.like and Path(a.like).suffix.lower() == ".docx":
        m = docx.Document(a.like)
        names = Counter(r.font.name for p in m.paragraphs for r in p.runs if r.font.name and r.text.strip())
        sizes = Counter(r.font.size for p in m.paragraphs for r in p.runs if r.font.size and r.text.strip())
        if names:
            font_name = names.most_common(1)[0][0]
        if sizes:
            font_size = max(sizes.most_common(1)[0][0], Pt(10))
        s = m.sections[0]
        margins = (s.left_margin, s.right_margin, s.top_margin, s.bottom_margin)

    d = docx.Document()
    sec = d.sections[0]
    sec.page_width, sec.page_height = Pt(612), Pt(792)
    if margins:
        sec.left_margin, sec.right_margin = max(margins[0], Pt(54)), max(margins[1], Pt(54))
    else:
        sec.left_margin = sec.right_margin = Pt(72)
    sec.top_margin = sec.bottom_margin = Pt(60)

    def para(text="", bold=False, size=None, after=6, align=None):
        p = d.add_paragraph()
        p.paragraph_format.space_after = Pt(after)
        p.paragraph_format.space_before = Pt(0)
        if align == "center":
            from docx.enum.text import WD_ALIGN_PARAGRAPH

            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        r = p.add_run(text)
        r.bold = bold
        r.font.name = font_name
        r.font.size = size or font_size
        return p

    para(spec["name"], bold=True, size=Pt(16), after=2, align="center")
    para(spec["contact"], size=Pt(9.5), after=14, align="center")
    para(spec["date"], after=10)
    for line in spec.get("recipient_lines", []):
        para(line, after=0)
    if spec.get("recipient_lines"):
        para("", after=4)
    if spec.get("subject"):
        para(spec["subject"], bold=True, after=8)
    para(spec["salutation"], after=8)
    for text in spec["paragraphs"]:
        p = para(text, after=8)
        p.paragraph_format.line_spacing = 1.08
    para(spec["closing"], after=18)
    para(spec.get("signature") or spec["name"], after=0)

    found = placeholders("\n".join(p.text for p in d.paragraphs))
    if found:
        fail("placeholder text in the cover letter; not saved", code=2, placeholders=found)
    outpdf = Path(a.out)
    with tempfile.TemporaryDirectory() as td:
        tmp_docx = Path(td) / (outpdf.stem + ".docx")
        d.save(str(tmp_docx))
        pdf = soffice_pdf(tmp_docx, Path(td))
        pages = pdf_pages(pdf)
        shutil.copy(pdf, outpdf)
        if a.keep_docx:
            shutil.copy(tmp_docx, outpdf.with_suffix(".docx"))
    ok = pages == 1
    out({"ok": ok, "pdf": str(outpdf), "pages": pages,
         **({} if ok else {"advice": "Cover letter must fit on 1 page: shorten the paragraphs."})}, 0 if ok else 2)


# ---------------------------------------------------------------- main


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("to-docx"); s.add_argument("src"); s.add_argument("dst"); s.set_defaults(fn=cmd_to_docx)
    s = sub.add_parser("info"); s.add_argument("file"); s.set_defaults(fn=cmd_info)
    s = sub.add_parser("score"); s.add_argument("file"); s.add_argument("keywords"); s.set_defaults(fn=cmd_score)
    s = sub.add_parser("check"); s.add_argument("file"); s.set_defaults(fn=cmd_check)
    s = sub.add_parser("apply"); s.add_argument("master"); s.add_argument("edits"); s.add_argument("out")
    s.set_defaults(fn=cmd_apply)
    s = sub.add_parser("render"); s.add_argument("file"); s.add_argument("--pages", type=int)
    s.add_argument("--out", default="render"); s.add_argument("--dpi", type=int, default=70); s.set_defaults(fn=cmd_render)
    s = sub.add_parser("filename"); s.add_argument("--first", required=True); s.add_argument("--company", required=True)
    s.add_argument("--title", required=True); s.add_argument("--suffix"); s.add_argument("--ext", default="pdf")
    s.add_argument("--taken", nargs="*"); s.add_argument("--dir"); s.set_defaults(fn=cmd_filename)
    s = sub.add_parser("cover-letter"); s.add_argument("letter"); s.add_argument("out"); s.add_argument("--like")
    s.add_argument("--keep-docx", action="store_true"); s.set_defaults(fn=cmd_cover_letter)
    a = ap.parse_args()
    a.fn(a)


if __name__ == "__main__":
    main()
