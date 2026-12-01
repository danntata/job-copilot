"""Build tailored CVs from the master Word file itself, so they look exactly like the master.

A tailored CV is a copy of the master .docx with text replaced or moved in place; nothing is
re-laid out. Claude sends a plan ({"edits": {id: text}, "orders": [[ids], ...]}) and this module
refuses anything that would change a fact of record. It cannot judge tone or emphasis, so the
owner still reviews every CV.
"""

from __future__ import annotations

import copy
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

import docx
from docx.oxml.ns import qn
from docx.shared import Pt
from docx.text.paragraph import Paragraph

LOCKED_SECTIONS = ("CERTIF", "EDUCATION", "LANGUAGE", "AWARD", "REFERENCE")
EDITABLE = {"profile", "competencies", "bullet", "skills"}
NUMBER_WORDS = ("zero one two three four five six seven eight nine ten eleven twelve dozen "
                "first second third half double twice triple hundred thousand million billion").split()
STOP = set("and or of the a an in for to with on by as at from into across".split())


class PlanError(ValueError):
    """The plan would change something it must not, or doesn't make sense."""


# ------------------------------------------------------------------ reading

def _border(p) -> bool:
    ppr = p._p.pPr
    return ppr is not None and ppr.find(qn("w:pBdr")) is not None


def _numbered(p) -> bool:
    return p._p.pPr is not None and p._p.pPr.numPr is not None


def _all_bold(p) -> bool:
    runs = [r for r in p.runs if r.text.strip()]
    return bool(runs) and all(r.bold for r in runs)


def _classify(paragraphs) -> list[dict]:
    out, section, employer, prev = [], "", None, ""
    for i, p in enumerate(paragraphs):
        text = p.text.strip()
        if not text:
            kind = "blank"
        elif _border(p):
            kind, section, employer = "heading", text.upper(), None
        elif not section or any(k in section for k in LOCKED_SECTIONS):
            kind = "locked"
        elif _numbered(p):
            kind = "bullet"
        elif "\t" in p.text and "EXPERIENCE" in section:
            kind, employer = "employer", f"p{i}"
        elif _all_bold(p) and employer:
            kind = "role" if prev == "employer" else "group"
        elif "PROFILE" in section or "SUMMARY" in section:
            kind = "profile"
        elif "COMPETENC" in section:
            kind = "competencies"
        elif "SKILL" in section and p.runs and p.runs[0].bold and ":" in text:
            kind = "skills"
        else:
            kind = "locked"
        out.append({"id": f"p{i}", "kind": kind, "section": section, "employer": employer, "text": text})
        if kind != "blank":
            prev = kind
    return out


def outline(master: Path) -> list[dict]:
    """Every paragraph of the master: id, kind, section and text."""
    return [b for b in _classify(docx.Document(str(master)).paragraphs) if b["kind"] != "blank"]


# ----------------------------------------------------------------- checking

def _words(s: str) -> list[str]:
    return re.findall(r"[A-Za-z][A-Za-z0-9+#&]*(?:[./-][A-Za-z0-9+#]+)*", s)


def _numbers(s: str) -> Counter:
    nums = re.findall(r"\d[\d,.]*\d|\d", s)
    words = [w.lower() for w in re.findall(r"[A-Za-z]+", s) if w.lower() in NUMBER_WORDS]
    return Counter([n.replace(",", "") for n in nums] + words)


def _vocab(text: str) -> set[str]:
    v = set()
    for w in _words(text):
        v.add(w.lower())
        v.update(x.lower() for x in re.split(r"[./-]", w))
    return v


def _known(word: str, vocab: set[str]) -> bool:
    w = word.lower()
    return (w in vocab or all(x in vocab for x in re.split(r"[./-]", w))
            or w.rstrip("s") in vocab or w + "s" in vocab)


def _job_terms(description: str, vocab: set[str]) -> set[str]:
    """Product-like names in the posting that the master doesn't contain."""
    lower = set(re.findall(r"\b[a-z][a-z0-9+#-]*\b", description))
    out = set()
    for sentence in re.split(r"[.!?:;\n•]+", description):
        for n, w in enumerate(_words(sentence)):
            if len(w) < 2 or _known(w, vocab) or w.lower() in lower:
                continue
            if re.search(r"[A-Z0-9+#]", w[1:]) or (n > 0 and w[0].isupper()):
                out.add(w.lower())
    return out


def _split_items(s: str) -> list[str]:
    items, depth, cur = [], 0, ""
    for ch in s:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            items.append(cur.strip())
            cur = ""
        else:
            cur += ch
    return [i for i in items + [cur.strip()] if i]


def check_never(text: str, never: list[str] | None) -> None:
    for term in never or []:
        m = re.search(rf"(?<!\w){re.escape(term)}(?!\w)", text, re.I) if term else None
        if m:
            raise PlanError(f"must not mention {m.group(0)!r} (Settings, Never mention)")


def _check_text(b: dict, new: str, vocab: set[str], banned: set[str], never: list[str] | None) -> None:
    kind, old = b["kind"], b["text"]
    if not isinstance(new, str) or not new.strip():
        raise PlanError("text cannot be empty; every master bullet is kept")
    if "\n" in new or "\t" in new:
        raise PlanError("use one line of text")
    check_never(new, never)
    if kind == "skills":
        ol, _, orest = old.partition(":")
        nl, _, nrest = new.partition(":")
        if ol.strip() != nl.strip() or Counter(_split_items(orest)) != Counter(_split_items(nrest)):
            raise PlanError("skills may only be put in a different order; keep the label and every item")
        return
    if len(new) > len(old) * 1.25 + 20:
        raise PlanError(f"{len(new)} characters is too long for the layout (master has {len(old)})")
    on, nn = _numbers(old), _numbers(new)
    if kind == "bullet" and on != nn:
        raise PlanError(f"numbers changed: missing {sorted(on - nn)}, added {sorted(nn - on)}")
    if nn - on:
        raise PlanError(f"numbers not in the master text: {sorted(nn - on)}")
    for sentence in re.split(r"(?<=[.!?:;])\s+|•", new):
        for n, w in enumerate(_words(sentence)):
            if w.lower() in banned:
                raise PlanError(f"{w!r} comes from the posting, not the master CV")
            if any(c.isupper() for c in (w if n else w[1:])) and not _known(w, vocab):
                raise PlanError(f"{w!r} isn't in the master CV")
            if kind == "competencies" and w.lower() not in STOP and not _known(w, vocab):
                raise PlanError(f"competency word {w!r} isn't in the master CV")


def _check_order(order: list[str], blocks: dict[str, dict], seq: list[dict]) -> None:
    if not order or len(set(order)) != len(order) or any(i not in blocks for i in order):
        raise PlanError("unknown or repeated ids")
    kinds = {blocks[i]["kind"] for i in order}
    if kinds == {"group"}:
        emp = blocks[order[0]]["employer"]
        want = {b["id"] for b in seq if b["kind"] == "group" and b["employer"] == emp}
    elif len(kinds) == 1 and kinds <= {"bullet", "skills"}:
        kind, pos = kinds.pop(), [b["id"] for b in seq].index(order[0])
        lo = hi = pos
        while lo > 0 and seq[lo - 1]["kind"] == kind:
            lo -= 1
        while hi + 1 < len(seq) and seq[hi + 1]["kind"] == kind:
            hi += 1
        want = {b["id"] for b in seq[lo:hi + 1]}
    else:
        raise PlanError("only bullets, skills lines or groups can be reordered")
    if want != set(order):
        raise PlanError(f"must list exactly {sorted(want, key=lambda x: int(x[1:]))}")


# ----------------------------------------------------------------- building

def _set_text(p: Paragraph, text: str, label: bool = False) -> None:
    runs = [r for r in p.runs if r.text]
    plain = next((r for r in runs if not r.bold), runs[0])
    styles = [copy.deepcopy(r._r.rPr) for r in (runs[0], plain)]
    for child in list(p._p):
        if child.tag != qn("w:pPr"):
            p._p.remove(child)
    if label:
        head, _, tail = text.partition(":")
        pieces = [(head.strip() + ": ", styles[0]), (tail.strip(), styles[1])]
    else:
        pieces = [(text.strip(), styles[0])]
    for t, rpr in pieces:
        r = p.add_run(t)
        if rpr is not None:
            r._r.insert(0, rpr)


def _permute(chunks: list[list], order: list[int]) -> None:
    """Put chunks (lists of sibling elements, together contiguous) in a new order."""
    parent = chunks[0][0].getparent()
    at = min(parent.index(el) for c in chunks for el in c)
    flat = [el for k in order for el in chunks[k]]
    for el in flat:
        parent.remove(el)
    for n, el in enumerate(flat):
        parent.insert(at + n, el)


def build(master: Path, plan: dict, out: Path, banned_source: str = "",
          never_mention: list[str] | None = None) -> None:
    """Write the tailored .docx, or raise PlanError listing what's wrong. Nothing is written on error."""
    extra = set(plan) - {"edits", "orders"}
    if extra:
        raise PlanError(f"unknown plan keys: {sorted(extra)}; use edits and orders")
    d = docx.Document(str(master))
    paragraphs = list(d.paragraphs)
    all_blocks = _classify(paragraphs)
    seq = [b for b in all_blocks if b["kind"] != "blank"]
    blocks = {b["id"]: b for b in seq}
    vocab = _vocab("\n".join(b["text"] for b in seq))
    banned = _job_terms(banned_source, vocab)
    edits, orders = plan.get("edits") or {}, plan.get("orders") or []

    errors = []
    for pid, text in edits.items():
        try:
            if pid not in blocks:
                raise PlanError("no such paragraph")
            if blocks[pid]["kind"] not in EDITABLE:
                raise PlanError(f"{blocks[pid]['kind']} text is locked")
            _check_text(blocks[pid], text, vocab, banned, never_mention)
        except PlanError as e:
            errors.append(f"{pid}: {e}")
    used: set[str] = set()
    for order in orders:
        try:
            _check_order(order, blocks, seq)
            if used & set(order):
                raise PlanError("listed twice")
            used |= set(order)
        except PlanError as e:
            errors.append(f"order {order}: {e}")
    if errors:
        raise PlanError("; ".join(errors))

    for pid, text in edits.items():
        _set_text(paragraphs[int(pid[1:])], text, label=blocks[pid]["kind"] == "skills")
    # Bullets first, then whole groups, so a moved group takes its reordered bullets with it.
    for order in sorted(orders, key=lambda o: blocks[o[0]]["kind"] == "group"):
        original = sorted(order, key=lambda x: int(x[1:]))
        if blocks[order[0]]["kind"] == "group":
            chunks = []
            for g in original:
                start = end = int(g[1:])
                while end + 1 < len(all_blocks) and all_blocks[end + 1]["kind"] == "bullet":
                    end += 1
                els = [paragraphs[k]._p for k in range(start, end + 1)]
                chunks.append(sorted(els, key=lambda el: el.getparent().index(el)))
            flat = [el for c in chunks for el in c]
            parent = flat[0].getparent()
            if parent.index(flat[-1]) - parent.index(flat[0]) + 1 != len(flat):
                raise PlanError(f"order {order}: these groups aren't next to each other")
        else:
            chunks = [[paragraphs[int(x[1:])]._p] for x in original]
        _permute(chunks, [original.index(x) for x in order])
    out.parent.mkdir(parents=True, exist_ok=True)
    d.save(str(out))


def cover_letter(master: Path, text: str, out: Path) -> None:
    """A letter under the master's own name and contact block, in its body style."""
    d = docx.Document(str(master))
    paragraphs = list(d.paragraphs)
    blocks = _classify(paragraphs)
    first = next((i for i, b in enumerate(blocks) if b["kind"] == "heading"), None)
    body = next((i for i, b in enumerate(blocks) if b["kind"] == "profile"), None)
    if first is None or body is None:
        raise PlanError("the master has no headed profile section to take the letter's style from")
    template = copy.deepcopy(paragraphs[body]._p)
    for i, p in enumerate(paragraphs):
        if i >= first or blocks[i]["kind"] == "blank":
            p._p.getparent().remove(p._p)
    sect = d.element.body.sectPr
    for n, block in enumerate(x.strip() for x in re.split(r"\n\s*\n", text.strip())):
        el = copy.deepcopy(template)
        sect.addprevious(el)
        p = Paragraph(el, d._body)
        _set_text(p, block)  # a single line break, as before the name, stays a line break
        if n == 0:
            p.paragraph_format.space_before = Pt(18)
        p.paragraph_format.space_after = Pt(8)
    d.save(str(out))


# ---------------------------------------------------------------------- PDF

def to_pdf(src: Path) -> tuple[Path, int]:
    """Convert next to the .docx with LibreOffice. Returns (pdf, pages)."""
    from pypdf import PdfReader
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "cv.docx"
        work.write_bytes(Path(src).read_bytes())
        r = subprocess.run(
            ["soffice", f"-env:UserInstallation=file://{tmp}/profile", "--headless", "--convert-to", "pdf",
             "--outdir", tmp, str(work)], capture_output=True, text=True, timeout=180)
        made = Path(tmp) / "cv.pdf"
        if not made.exists():
            raise RuntimeError(f"LibreOffice couldn't make the PDF: {(r.stderr or r.stdout)[-300:]}")
        pages = len(PdfReader(str(made)).pages)
        pdf = Path(src).parent / (Path(src).stem + ".pdf")
        pdf.write_bytes(made.read_bytes())
    return pdf, pages


def page_count(docx_path: Path) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        c = Path(tmp) / "m.docx"
        c.write_bytes(Path(docx_path).read_bytes())
        return to_pdf(c)[1]
