"""Build tailored CVs from the master Word file itself, so they look exactly like the master.

A tailored CV is a copy of the master .docx with text replaced or moved in place; nothing is
re-laid out. Claude sends a plan ({"edits": {id: text}, "orders": [[ids], ...]}) and this module
refuses anything that would change a fact of record. It cannot judge tone or emphasis, so the
owner still reviews every CV.

Skills a posting asks for that aren't in the master may be added on the owner's word ("platforms"
and "concepts"), but only in the headline, profile, competencies and their own skills line. They
never go into an employer's history, and credentials can't be added at all.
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
EDITABLE = {"headline", "profile", "competencies", "bullet", "skills"}
PLATFORM_LABEL = "Additional platforms and methods (evaluation and lab use)"
EXPOSURE = re.compile(r"working knowledge|evaluat|\blab\b|\blabs\b|familiar|exposure", re.I)
# Things that can be checked against a record, so nobody can vouch for them in passing.
CREDENTIAL = re.compile(
    r"certif|degree|bachelor|master'?s\b|\bphd\b|diploma|\byears?\b|clearance|licen[cs]ed\b|nationals?\b|citizen|\bvisa\b|"
    r"\b(arabic|german|french|spanish|hindi|fluent|native speaker|bilingual)\b|"
    r"\b(cissp|cism|cisa|crisc|ccsp|cgeit|oscp|osda|osce|oswe|ceh|gcih|gcia|gcda|gdsa|gsec|gpen|cysa|ccna|ccnp|ccie|pmp|"
    r"pcnse|cdpse|cipp|giac|sans|offsec|lead auditor|lead implementer|(?:sc|az|ms|pl)-?\d{3}|nse ?\d)\b|security\+", re.I)
VOLUME = re.compile(
    r"\b(\d[\d,.]*)\s*\+?\s*(million|thousand|billion)?\+?[\s-]+(?!minutes|hours|days|weeks|months|years)"
    r"(?:[A-Za-z/-]+\s+){0,2}?(?:alerts?|incidents?|findings?|rules?|events?|logs?|cases?|tickets?|assets?|detections?|playbooks?|projects?)\b", re.I)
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
    out, section, employer, prev, named = [], "", None, "", 0
    for i, p in enumerate(paragraphs):
        text = p.text.strip()
        if not text:
            kind = "blank"
        elif _border(p):
            kind, section, employer = "heading", text.upper(), None
        elif not section:
            named += 1
            kind = "headline" if named == 2 else "locked"      # the line under the name
        elif any(k in section for k in LOCKED_SECTIONS):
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
    s = re.sub(r"third[- ]part(y|ies)", "", s, flags=re.I)      # a kind of supplier, not a number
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


def volume_counts(text: str) -> Counter:
    """Counts of alerts, findings, rules and the like (not results such as percentages or times)."""
    out = Counter()
    for m in VOLUME.finditer(text):
        out += _numbers(m.group(1)) + _numbers(m.group(2) or "")
    return out


def _flat(s: str) -> str:
    return " " + re.sub(r"[^a-z0-9+#]+", " ", s.lower()).strip() + " "


def _has(text_flat: str, term: str) -> bool:
    t = _flat(term).strip()
    return bool(t) and any(f" {x} " in text_flat for x in (t, t + "s", t[:-1] if t.endswith("s") else t))


def has_term(text: str, term: str) -> bool:
    return _has(_flat(text), term)


def coverage(text: str, keywords: list[str]) -> dict:
    """Which posting keywords a CV contains, word for word (case, plurals and hyphens aside)."""
    flat, seen = _flat(text), {}
    for k in keywords:
        seen.setdefault(_flat(k).strip(), k)
    terms = [k for f, k in seen.items() if f]
    missing = [k for k in terms if not _has(flat, k)]
    return {"percent": round(100 * (len(terms) - len(missing)) / len(terms)) if terms else 0, "missing": missing}


def text_of(path: Path) -> str:
    return "\n".join(p.text for p in docx.Document(str(path)).paragraphs)


def _check_claims(claims: list[str], jd: str, limit: int, what: str) -> list[str]:
    if len(claims) > limit:
        raise PlanError(f"{what}: at most {limit}")
    flat = _flat(jd)
    for c in claims:
        if not isinstance(c, str) or not 2 <= len(c.strip()) <= 60:
            raise PlanError(f"{what}: {c!r} must be 2 to 60 characters")
        if CREDENTIAL.search(c):
            raise PlanError(f"{what}: {c!r} is a credential, language or length of experience; those only come from the master")
        if not _has(flat, c):
            raise PlanError(f"{what}: {c!r} isn't in the posting, word for word")
    return [c.strip() for c in claims]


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


def _check_text(b: dict, new: str, vocab: set[str], banned: set[str], never: list[str] | None,
                platforms: list[str], concepts: list[str], hide_volume: bool) -> None:
    kind, old = b["kind"], b["text"]
    if not isinstance(new, str) or not new.strip():
        raise PlanError("text cannot be empty; every master bullet is kept")
    if "\n" in new or "\t" in new:
        raise PlanError("use one line of text")
    check_never(new, never)
    if kind == "skills":
        ol, _, orest = old.partition(":")
        nl, _, nrest = new.partition(":")
        was, now = Counter(_split_items(orest)), Counter(_split_items(nrest))
        soft = {c.lower() for c in concepts} if ol.strip().lower().startswith("leadership") else set()
        if ol.strip() != nl.strip() or was - now or any(x.lower() not in soft for x in now - was):
            raise PlanError("skills may only be put in a different order; keep the label and every item. "
                            "Only the leadership line can gain items, and only ones listed in concepts")
        return
    if kind in ("headline", "profile", "competencies"):
        extra = _vocab(" ".join(platforms + concepts))
        if kind == "headline" and (re.search(r"\d", new) or (CREDENTIAL.search(new) and not CREDENTIAL.search(old))):
            raise PlanError("the headline can't hold credentials or years")
        named = [p for p in platforms if _has(_flat(new), p) or any(
            w.lower() not in vocab and w.lower() in _vocab(p) for w in _words(new) if len(w) > 2)]
        if named and kind == "profile" and not EXPOSURE.search(new):
            raise PlanError(f"say {named[0]!r} as working knowledge, evaluation or lab use, not as employer experience")
        vocab, banned = vocab | extra, banned - extra
    if len(new) > len(old) * (1.5 if kind == "competencies" else 1.25) + 20:
        raise PlanError(f"{len(new)} characters is too long for the layout (master has {len(old)})")
    on, nn = _numbers(old), _numbers(new)
    if kind == "bullet" and (on - volume_counts(old)) - nn:
        raise PlanError(f"results were dropped: {sorted((on - volume_counts(old)) - nn)}")
    if nn - on:
        raise PlanError(f"numbers not in the master text: {sorted(nn - on)}")
    if hide_volume and volume_counts(new):
        raise PlanError(f"leave out the count ({', '.join(sorted(volume_counts(new)))}); keep the result")
    for sentence in re.split(r"(?<=[.!?:;])\s+|•", new):
        for n, w in enumerate(_words(sentence)):
            if w.lower() in banned:
                raise PlanError(f"{w!r} isn't in the master CV; if the owner can do it, list it in platforms or concepts")
            if any(c.isupper() for c in (w if n else w[1:])) and not _known(w, vocab):
                raise PlanError(f"{w!r} isn't in the master CV")
            if kind in ("competencies", "headline") and w.lower() not in STOP and not _known(w, vocab):
                raise PlanError(f"{w!r} isn't in the master CV; list it in concepts if the posting asks for it")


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
          never_mention: list[str] | None = None, hide_volume: bool = False) -> None:
    """Write the tailored .docx, or raise PlanError listing what's wrong. Nothing is written on error."""
    extra = set(plan) - {"edits", "orders", "platforms", "concepts"}
    if extra:
        raise PlanError(f"unknown plan keys: {sorted(extra)}; use edits, orders, platforms and concepts")
    d = docx.Document(str(master))
    paragraphs = list(d.paragraphs)
    all_blocks = _classify(paragraphs)
    seq = [b for b in all_blocks if b["kind"] != "blank"]
    blocks = {b["id"]: b for b in seq}
    vocab = _vocab("\n".join(b["text"] for b in seq))
    banned = _job_terms(banned_source, vocab)
    edits, orders = plan.get("edits") or {}, plan.get("orders") or []

    errors, platforms, concepts = [], [], []
    try:
        platforms = _check_claims(plan.get("platforms") or [], banned_source, 30, "platforms")
        concepts = _check_claims(plan.get("concepts") or [], banned_source, 30, "concepts")
        check_never(" | ".join(platforms + concepts), never_mention)
    except PlanError as e:
        errors.append(str(e))
    if hide_volume:
        errors += [f"{b['id']}: leave out the count ({', '.join(sorted(volume_counts(b['text'])))}); keep the result"
                   for b in seq if b["kind"] in EDITABLE and b["id"] not in edits and volume_counts(b["text"])]
    for pid, text in edits.items():
        try:
            if pid not in blocks:
                raise PlanError("no such paragraph")
            if blocks[pid]["kind"] not in EDITABLE:
                raise PlanError(f"{blocks[pid]['kind']} text is locked")
            _check_text(blocks[pid], text, vocab, banned, never_mention, platforms, concepts, hide_volume)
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
    mine = _flat("\n".join(b["text"] for b in seq))
    new = [p for p in dict.fromkeys(platforms) if not _has(mine, p)]
    if new:
        skills = [paragraphs[int(b["id"][1:])]._p for b in seq if b["kind"] == "skills"]
        if not skills:
            raise PlanError("the master has no labelled skills lines to add platforms to")
        last = max(skills, key=lambda el: el.getparent().index(el))
        el = copy.deepcopy(last)
        last.addnext(el)
        _set_text(Paragraph(el, d._body), f"{PLATFORM_LABEL}: {', '.join(new)}", label=True)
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
