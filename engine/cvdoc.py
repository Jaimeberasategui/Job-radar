"""Tailor a CV by editing the original PDF in place, so its layout, fonts, colours and graphics stay exactly as they are.

  units(pdf)                      -> the editable pieces: paragraphs (summary) and list items (bullets), with ids
  check(units, edits, orders, cv_text) -> the changes that pass the rules, and notes on the ones that don't
  apply(pdf, plan, out)           -> writes the tailored PDF, or returns False if it can't do it faithfully

What can change, and only this:
  * the wording of a paragraph or bullet, lightly: same facts (every number kept, no new names, tools or numbers),
    mostly the same words, and it must fit in the same number of lines;
  * the order of bullets within one list, and of items within a skills line.
Everything else on the page is untouched. Anything that fails a rule is left as in the original.
"""

import collections
import difflib
import os
import re
import sys
import unicodedata
from pathlib import Path

import fitz

BULLETS = "•●○◦▪■□▫◾◽►▸▶➢➤✓✔-–—*·›»‣⁃◆◇❖→・\uf0b7\uf0a7\uf0d8\uf0fc\uf076\uf0a8"
RTL_RX = r"[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]"  # Arabic, Hebrew: read, never edited
SEP_RX = r"\s*(?:\||·|•|(?<!\d),|,(?!\d)|;)\s*"  # not the comma inside 12,000
FONT_DIRS = [
    Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts",
    Path.home() / "AppData/Local/Microsoft/Windows/Fonts",
    Path("/Library/Fonts"),
    Path("/System/Library/Fonts"),
    Path.home() / "Library/Fonts",
    Path("/usr/share/fonts"),
    Path("/usr/local/share/fonts"),
    Path.home() / ".fonts",
    Path.home() / ".local/share/fonts",
]
METRIC_TWINS = {
    "calibri": "carlito",
    "cambria": "caladea",
    "arial": "liberationsans",
    "helvetica": "liberationsans",
    "timesnewroman": "liberationserif",
    "times": "liberationserif",
    "couriernew": "liberationmono",
}


# ---------------------------------------------------------------- fonts
def _norm(name):
    n = re.sub(r"^[A-Z]{6}\+", "", name or "")
    n = re.sub(r"(MT|PS|PSMT|Std|Pro|LT)(?=$|[-,])", "", n)
    n = n.lower().replace("regular", "").replace("roman", "")
    n = n.replace("oblique", "italic").replace("semibold", "bold").replace("demibold", "bold")
    return re.sub(r"[^a-z]", "", n)


_SYS = None


def _system_fonts():
    global _SYS
    if _SYS is None:
        _SYS = {}
        for d in FONT_DIRS:
            if not d.exists():
                continue
            for f in d.rglob("*"):
                if f.suffix.lower() in (".ttf", ".otf", ".ttc"):
                    try:
                        _SYS.setdefault(_norm(fitz.Font(fontfile=str(f)).name), str(f))
                    except Exception:
                        pass
    return _SYS


class Fonts:
    """Fonts for one document: the embedded subset when it has the glyphs, else the same font from the system."""

    def __init__(self, doc):
        self.doc, self.cache, self.embedded = doc, {}, {}
        for page in doc:
            for xref, _ext, _t, base, *_ in page.get_fonts(full=True):
                key = _norm(base)
                if key and key not in self.embedded:
                    try:
                        buf = doc.extract_font(xref)[3]
                        if buf:
                            self.embedded[key] = buf
                    except Exception:
                        pass

    def get(self, name, text):
        """(alias, fitz.Font, buffer) that can draw `text`, or None."""
        key = _norm(name)
        need = {ord(c) for c in text if not c.isspace()}
        cands = []
        if key in self.embedded:
            cands.append(("e", self.embedded[key], None))
        sysf = _system_fonts()
        base = re.sub(r"(bold|italic)+$", "", key)
        style = key[len(base) :]
        for k in (key, METRIC_TWINS.get(base, "") + style if base in METRIC_TWINS else ""):
            if k and k in sysf:
                cands.append(("s", None, sysf[k]))
        for kind, buf, path in cands:
            ck = (kind, key, path)
            if ck not in self.cache:
                try:
                    self.cache[ck] = fitz.Font(fontbuffer=buf) if buf else fitz.Font(fontfile=path)
                except Exception:
                    self.cache[ck] = None
            f = self.cache[ck]
            if f and all(f.has_glyph(c) for c in need):
                alias = "R" + re.sub(r"[^A-Za-z0-9]", "", f"{kind}{key}")[:20]
                return alias, f, buf or Path(str(path)).read_bytes()
        return None

    def marker(self, page, mk, body):
        """How to redraw a text bullet: (font, size, x, baseline offset). Word's bullets sit in a symbol font that can't be
        reused, so the same character is drawn from another font, scaled and placed to cover exactly the original's ink."""
        r = self.get(mk["font"], mk["c"])
        if r:
            return r, mk["size"], mk["x"], mk["dy"]
        r = self.get(body, mk["c"]) or self.get("Arial", mk["c"]) or self.get("Segoe UI Symbol", mk["c"])
        if not r:
            return None
        old = _ink(page, mk["rect"], 10)
        tmp = fitz.open()
        pg = tmp.new_page(width=300, height=300)
        pg.insert_font(fontname=r[0], fontbuffer=r[2])
        pg.insert_text((100, 200), mk["c"], fontname=r[0], fontsize=100)
        new = _ink(pg, pg.rect, 4)
        tmp.close()
        if not old or not new:
            return None
        k = old.height / new.height
        return r, 100 * k, old.x0 - (new.x0 - 100) * k, old.y1 - (new.y1 - 200) * k - (mk["base"] - mk["dy"])


def _ink(page, clip, z):
    """The box the visible marks inside `clip` really cover."""
    pix = page.get_pixmap(matrix=fitz.Matrix(z, z), clip=clip, colorspace=fitz.csGRAY)
    back, w, raw = pix.samples[0], pix.width, pix.samples
    on = [(n % pix.stride, n // pix.stride) for n, v in enumerate(raw) if n % pix.stride < w and abs(v - back) > 100]
    if not on:
        return None
    xs, ys = [x for x, _ in on], [y for _, y in on]
    return fitz.Rect((pix.x + min(xs)) / z, (pix.y + min(ys)) / z, (pix.x + max(xs) + 1) / z, (pix.y + max(ys) + 1) / z)


# ---------------------------------------------------------------- reading the page
def _segments(page):
    """Text pieces on one baseline, split where there's a wide gap (so right-aligned dates stay separate)."""
    raw = page.get_text("rawdict", flags=fitz.TEXT_PRESERVE_WHITESPACE)
    spans = []
    for b in raw["blocks"]:
        for l in b.get("lines", []):
            if abs(l["dir"][1]) > 0.01:
                continue
            for s in l["spans"]:
                # many PDFs store plain spaces as no-break ones (same glyph): read them as spaces
                chars = [{**c, "c": " "} if c["c"] in "\u00a0\u202f" else c for c in s["chars"]]
                if not "".join(c["c"] for c in chars).strip():
                    continue
                spans.append(
                    {
                        "font": s["font"],
                        "size": round(s["size"], 2),
                        "color": s["color"],
                        "flags": s["flags"],
                        "y": round(s["origin"][1], 1),
                        "chars": chars,
                        "x0": chars[0]["bbox"][0],
                        "x1": chars[-1]["bbox"][2],
                    }
                )
    spans.sort(key=lambda s: (s["y"], s["x0"]))
    rows = []
    for s in spans:
        if rows and abs(rows[-1][-1]["y"] - s["y"]) <= 1.2:
            rows[-1].append(s)
        else:
            rows.append([s])
    segs = []
    for row in rows:
        row.sort(key=lambda s: s["x0"])
        cur = [row[0]]
        for s in row[1:]:
            gap, size = s["x0"] - cur[-1]["x1"], max(s["size"], cur[-1]["size"])
            left = "".join(c["c"] for x in cur for c in x["chars"]).strip()
            # a bullet stays with its text, however wide the indent; Word's second-level bullet is an "o" in Courier New
            lone = len(left) == 1 and (left in BULLETS or (left == "o" and "courier" in cur[0]["font"].lower()))
            if gap > (4 if lone else 2.4) * size or (s["font"] != cur[-1]["font"] and not lone and gap > 1.0 * size):
                segs.append(cur)
                cur = [s]
            else:
                cur.append(s)
        segs.append(cur)
    out = []
    for sp in segs:
        text = "".join(c["c"] for s in sp for c in s["chars"])
        size = collections.Counter(s["size"] for s in sp for _ in s["chars"]).most_common(1)[0][0]
        out.append({"spans": sp, "text": text, "y": sp[0]["y"], "x0": sp[0]["x0"], "x1": sp[-1]["x1"], "size": size})
    return out


def _marker(seg, drawings):
    """Split off a bullet: a glyph at the start of the line, or a small drawn shape just left of it."""
    chars = [(c, s) for s in seg["spans"] for c in s["chars"]]
    i = 0
    while i < len(chars) and chars[i][0]["c"].isspace():
        i += 1
    # Word's second-level bullet is the letter "o" in Courier New
    word_o = (
        i + 1 < len(chars)
        and chars[i][0]["c"] == "o"
        and "courier" in chars[i][1]["font"].lower()
        and next((s["font"] for c, s in chars[i + 1 :] if not c["c"].isspace()), "") != chars[i][1]["font"]
    )
    if i < len(chars) and (chars[i][0]["c"] in BULLETS or word_o):
        j = i + 1
        while j < len(chars) and chars[j][0]["c"].isspace():
            j += 1
        bullet_only = j > i + 1 or (j < len(chars) and chars[j][0]["bbox"][0] - chars[i][0]["bbox"][2] > seg["size"] * 0.25)
        if j < len(chars) and (bullet_only or chars[i][0]["c"] == "・") and (chars[i][0]["c"] not in "-–—*·" or j > i + 1):
            c, s = chars[i]
            return {
                "kind": "text",
                "c": c["c"],
                "font": s["font"],
                "size": s["size"],
                "color": s["color"],
                "x": c["origin"][0],
                "dy": c["origin"][1] - seg["y"],
                "base": c["origin"][1],
                "rect": fitz.Rect(c["bbox"]),
            }, j
    for d in drawings:
        r = d["rect"]
        if (
            r.width <= seg["size"] * 0.9
            and r.height <= seg["size"] * 0.9
            and r.x1 <= seg["x0"] + 0.5
            and r.x0 >= seg["x0"] - 3.2 * seg["size"]
            and seg["y"] - seg["size"] * 0.9 <= (r.y0 + r.y1) / 2 <= seg["y"] + 0.5
        ):
            return {"kind": "draw", "d": d, "x": r.x0, "dy": r.y0 - seg["y"], "rect": fitz.Rect(r)}, 0
    return None, 0


def _new_paragraph(last, line, edge):
    """The next word would still have fitted on the last line, so the author started a new paragraph or list entry."""
    if re.match(r"\d{1,2}[.)]\s", line["text"]):
        return True
    if not line["text"][:1].isupper():
        return False
    spare = 0.5 if re.search(r"[.;:!?]$", last["text"]) else 2  # without a full stop, ask for a clearer gap
    word = line["text"].split(" ")[0]
    end = min(len(word), len(line["chars"])) - 1
    return last["x1"] + line["size"] * spare + (line["chars"][end][0]["bbox"][2] - line["x0"]) < edge - 1


def units(pdf):
    """The editable pieces of the CV, in reading order, plus the lists they belong to."""
    doc = fitz.open(pdf)
    items = []
    for pno, page in enumerate(doc):
        art = page.get_drawings()
        drawings = [d for d in art if d.get("fill") is not None or (d["rect"].width >= 1 and d["rect"].height >= 1)]
        rules = [d for d in art if d["rect"].height <= 1.6 and d["rect"].width >= 3]
        page_links = page.get_links()
        segs = _segments(page)
        edge = {id(s): max(o["x1"] for o in segs if abs(o["x0"] - s["x0"]) <= 2.5) for s in segs}
        open_items = []
        for seg in segs:
            mk, start = _marker(seg, drawings)
            chars = [(c, s) for s in seg["spans"] for c in s["chars"]][start:]
            if not chars:
                continue
            first_x = chars[0][0]["bbox"][0]
            line = {
                "y": seg["y"],
                "x0": first_x,
                "x1": seg["x1"],
                "size": seg["size"],
                "chars": chars,
                "text": "".join(c["c"] for c, _ in chars).strip(),
                "seg": seg,
            }
            target = None
            if not mk:
                for it in reversed(open_items):
                    last = it["lines"][-1]
                    dy = seg["y"] - last["y"]
                    xs = [it["cont_x"]] if it.get("cont_x") is not None else [it["text_x"], it["marker"]["x"] if it["marker"] else -99]
                    hanging = it["marker"] is not None and abs(first_x - it["text_x"]) <= 2.5
                    if (
                        0 < dy <= 1.75 * seg["size"]
                        and abs(seg["size"] - it["size"]) < 0.6
                        and any(abs(first_x - x) <= 2.5 for x in xs)
                        and (hanging or chars[0][1]["font"] == last["chars"][-1][1]["font"])
                        and not _new_paragraph(last, line, edge[id(seg)])
                    ):
                        target = it
                        break
            if target:
                target["lines"].append(line)
                target["cont_x"] = first_x
            else:
                it = {"page": pno, "marker": mk, "lines": [line], "size": seg["size"], "text_x": first_x, "cont_x": None}
                items.append(it)
                open_items = [o for o in open_items if seg["y"] - o["lines"][-1]["y"] <= 2 * seg["size"]] + [it]
        for it in [i for i in items if i["page"] == pno]:
            lo = it["text_x"]
            it["right"] = max(
                [s["x1"] for s in segs if abs(s["x0"] - lo) < 40 or (it["marker"] and abs(s["x0"] - it["marker"]["x"]) < 40)] + [l["x1"] for l in it["lines"]]
            )
            # links and underlines that sit on the item's words, and have to move with them
            it["links"], it["rules"] = [], []
            for l in it["lines"]:
                box = fitz.Rect(l["x0"] - 1, l["y"] - 0.75 * l["size"], l["x1"] + 1, l["y"] + 0.1 * l["size"])
                for k in page_links:
                    mid = (k["from"].y0 + k["from"].y1) / 2
                    if box.y0 <= mid <= box.y1 and min(box.x1, k["from"].x1) - max(box.x0, k["from"].x0) > 1:
                        it["links"].append(k)
                for d in rules:
                    r = d["rect"]
                    if box.x0 <= r.x0 and r.x1 <= box.x1 + 1 and l["y"] - 0.5 * l["size"] <= r.y0 <= l["y"] + 0.3 * l["size"]:
                        it["rules"].append(d)
    out, lists = [], {}
    for n, it in enumerate(items):
        it["text"] = ""
        for l in it["lines"]:
            it["text"] += ("" if not it["text"] or it["text"].endswith("-") else " ") + l["text"]
        it["id"] = f"u{n}"
        words = len(it["text"].split())
        bold = bool(re.search(r"bold|black|heavy", _body_font(it), re.I))
        contact = re.search(r"@|https?:|www\.|linkedin", it["text"], re.I)
        # a job's header line (years like 2019 – 2022) and a publication (2024) state facts: never reworded or reordered
        dated = re.search(r"\b(?:19|20)\d\d\s*[–—-]|\((?:19|20)\d\d\)|[–—-]\s*(?:19|20)\d\d\b", it["text"])
        skills = _is_item_line(it["text"]) and len(_sep_items(it["text"])) >= 5 and not re.search(r"\d{4}", it["text"])
        it["editable"] = bool(it["marker"]) or ((words >= 8 or skills) and not bold and not contact and not dated)
        if re.search(RTL_RX, it["text"]):
            it["marker"], it["editable"] = None, False

    # lists: neighbouring bullet items with the same marker position. Text in another column doesn't interrupt a list.
    def span(i):
        return min([l["x0"] for l in i["lines"]] + ([i["marker"]["x"]] if i["marker"] else [])), max(l["x1"] for l in i["lines"])

    def above(n):
        """The nearest item over items[n] in its own column."""
        a0, a1 = span(items[n])
        for p in reversed(items[:n]):
            b0, b1 = span(p)
            if p["page"] != items[n]["page"]:
                return None
            if b0 < a1 and a0 < b1 and (p["marker"] or p["editable"] or len(p["text"]) > 2):
                return p
        return None

    for n, it in enumerate(items):
        prev = above(n) if it["marker"] else None
        if prev and prev["marker"] and it["marker"]["x"] - prev["marker"]["x"] >= 2:
            # prev introduces these sub-points: keep it out of any reordering so they stay under it
            L = lists[prev["list"]]
            if len(L["items"]) > 1 and it["lines"][0]["y"] - prev["lines"][-1]["y"] <= 2.8 * it["size"]:
                L["items"].remove(prev)
                prev["list"] = f"L{len(lists)}"
                lists[prev["list"]] = {"id": prev["list"], "items": [prev]}
        if not it["marker"]:
            continue
        if (
            prev
            and prev["marker"]
            and abs(prev["marker"]["x"] - it["marker"]["x"]) < 2
            and 0 < it["lines"][0]["y"] - prev["lines"][-1]["y"] <= 2.8 * it["size"]
            and prev["marker"]["kind"] == it["marker"]["kind"]
        ):
            it["list"] = prev["list"]
            lists[it["list"]]["items"].append(it)
        else:
            it["list"] = f"L{len(lists)}"
            lists[it["list"]] = {"id": it["list"], "items": [it]}
    for it in items:
        if it["editable"]:
            out.append(it)
    doc.close()
    return {"items": out, "lists": lists, "all": items}


def summary(U):
    """What the model sees: each editable piece with its id, list and the heading it sits under."""
    rows, heading = [], ""
    for it in U["all"]:
        if not it["editable"]:
            t = it["text"].strip()
            if 2 < len(t) < 60 and (t.isupper() or it["size"] > 10.5):
                heading = t
            continue
        rows.append({"id": it["id"], "list": it.get("list", ""), "under": heading, "lines": len(it["lines"]), "text": it["text"]})
    return rows


REASONS = [  # (words in a note from check() or tailor(), what the person reads)
    ("numbers changed", "it would have changed a number"),
    ("new name or term", "it added words that aren't in your CV"),
    ("rewritten too much", "it reworded too much of the line"),
    ("too many edits", "only the few most useful changes are made"),
    ("link or underline", "the line has a link"),
    ("styled words", "it would have changed bold or italic text"),
    ("bold lead-in", "it would have changed bold or italic text"),
    ("lacks a character", "your CV's font can't show a letter it needed"),
    ("wider than the line", "the new wording didn't fit the same space"),
    ("needs more lines", "the new wording didn't fit the same space"),
    ("run longer", "the new wording didn't fit the same space"),
    ("not a reordering", "it wasn't a reordering of the same points"),
    ("read again", "your CV was read again after this was suggested"),
]
NOTE_RX = re.compile(r"^(\S+): (?:kept original|kept as in the original|order kept) \((.*)\)$")


def describe(U, edits, orders, why=None, notes=(), off=()):
    """What changed from the person's own CV: each change next to the line it came from and the heading it sits under.
    on: False for a change the person undid (its id is in `off`), so it can be put back.
    left_out: changes that were suggested but not made, with the reason in plain words."""
    rows = {r["id"]: r for r in summary(U)}
    text = {it["id"]: it["text"] for it in U["items"]}
    why = why or {}

    def section(i):
        return (rows.get(i) or {}).get("under", "")

    reworded = [{"id": i, "section": section(i), "before": text[i], "after": new, "why": why.get(i, ""), "on": i not in off} for i, new in edits.items()]
    reordered = []
    for lid, ids in orders.items():
        old = [it["id"] for it in U["lists"][lid]["items"]]
        reordered.append({"id": lid, "section": section(old[0]), "before": [text[i] for i in old], "after": [text[i] for i in ids], "on": lid not in off})
    left, seen = [], set()
    for n in notes:
        m = NOTE_RX.match(n)
        if not m or m.group(1) in edits or m.group(1) in orders or m.group(1) in seen:
            continue
        key, raw = m.groups()
        seen.add(key)
        reason = next((r for k, r in REASONS if k in raw), "the result didn't match your CV exactly")
        L = U["lists"].get(key)
        if key in text:
            left.append({"before": text[key], "reason": reason})
        else:  # a list: name it by its heading, or its first point
            first = L["items"][0]["id"] if L and L["items"] else ""
            left.append({"list": section(first) or text.get(first, ""), "reason": reason})
    return {"reworded": reworded, "reordered": reordered, "left_out": left}


def mark(pdf, out, U, edits, orders):
    """A copy of the finished CV to look at on screen, with the changed words and the points that moved up highlighted.
    The CV that gets downloaded is never this one. Returns how many places were marked."""
    text = {it["id"]: it["text"] for it in U["items"]}
    norm = lambda w: re.sub(r"\W", "", w.lower())  # noqa: E731
    todo = []  # (words to find in a row, which of them to highlight)
    for i, new in edits.items():
        a, b = [norm(w) for w in text[i].split()], [norm(w) for w in new.split()]
        hot = {j for op in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes() if op[0] != "equal" for j in range(op[3], op[4])}
        todo.append((b, hot or {0}))
    for lid, ids in orders.items():
        old = [it["id"] for it in U["lists"][lid]["items"]]
        for n, i in enumerate(ids):
            if old.index(i) > n:
                b = [norm(w) for w in edits.get(i, text[i]).split()]
                todo.append((b, set(range(min(3, len(b))))))
    doc, n = fitz.open(pdf), 0
    pages = [[(norm(w[4]), fitz.Rect(w[:4])) for w in p.get_text("words", sort=False) if norm(w[4])] for p in doc]
    for words, hot in todo:
        keep = [(w, j in hot) for j, w in enumerate(words) if w]
        want = [w for w, _ in keep]
        for page, ws in zip(doc, pages):
            at = next((k for k in range(len(ws) - len(want) + 1) if want and [w for w, _ in ws[k : k + len(want)]] == want), None)
            if at is None:
                continue
            for (_, on), (_, box) in zip(keep, ws[at : at + len(want)]):
                if on:
                    page.draw_rect(box + (-1, 0, 1, 0), color=None, fill=(1, 0.86, 0.2), fill_opacity=0.45, overlay=True)
            n += 1
            break
    doc.save(out)
    doc.close()
    return n


def still_valid(U, tail):
    """The saved changes that still point at the same lines of the CV as read now. Saved ids can shift when the
    engine reads the PDF differently (after an update), so an edit is kept only if its line still says what it said
    when it was made (pdf_before), or, for older saves without that, if it passes the fact rules again."""
    text = {it["id"]: it["text"] for it in U["items"]}
    before = tail.get("pdf_before")
    edits, notes = {}, []
    for i, new in (tail.get("pdf_edits") or {}).items():
        if i in text and (text[i] == before.get(i) if before is not None else True):
            edits[i] = new
        else:
            notes.append(f"{i}: kept original (the CV was read again and this line moved)")
    if before is None and edits:
        cv_text = " ".join(it["text"] for it in U["all"])
        edits, _, more = check(U, [{"id": i, "text": x} for i, x in edits.items()], [], cv_text)
        notes += more
    orders = {}
    for lid, ids in (tail.get("pdf_orders") or {}).items():
        L = U["lists"].get(lid)
        if L and sorted(ids) == sorted(i["id"] for i in L["items"]):
            orders[lid] = ids
        else:
            notes.append(f"{lid}: order kept (the CV was read again and this list changed)")
    return edits, orders, notes


# ---------------------------------------------------------------- rules
NUM_RX = r"\d+(?:[.,]\d+)*"


def _words(t):
    return re.findall(r"[\w’'&+#/-]+(?:\.\w+)*", t, re.UNICODE)


def _sep_items(t):
    lead = re.match(r"^[^:|·•,;]{1,30}:\s*", t)
    body = t[lead.end() :] if lead else t
    return [lead.group(0).strip() if lead else ""] + sorted(x.strip(" .") for x in re.split(SEP_RX, body) if x.strip(" ."))


def _is_item_line(t):
    """A line that is a list of short items (skills, tools, languages), so reordering it changes no meaning."""
    items = _sep_items(t)[1:]
    if len(items) < 3:
        return False
    if re.search(r"\s[|·•;]\s", t):
        return all(len(x.split()) <= 5 for x in items)
    return all(len(x.split()) <= 3 for x in items)


def check(U, edits, orders, cv_text, max_edits=8):
    """Keep only changes that follow the rules. Returns ({id: new_text}, {list_id: [ids]}, notes)."""
    by = {it["id"]: it for it in U["items"]}
    vocab = set(w.lower() for w in _words(cv_text))
    exact = set(_words(cv_text))
    ok_edits, notes = {}, []
    for e in edits:
        it = by.get(e.get("id"))
        new = re.sub(r"\s+", " ", (e.get("text") or "")).strip()
        if not it or not new or new == it["text"]:
            continue
        old = it["text"]
        why = None
        if len(ok_edits) >= max_edits:
            why = "too many edits"
        elif sorted(re.findall(NUM_RX, new)) != sorted(re.findall(NUM_RX, old)):
            why = "numbers changed"
        elif not (_is_item_line(old) and _sep_items(new) == _sep_items(old)):  # a reordered skills line is fine as it is
            new_names = [w for w in _words(new) if (any(ch.isupper() for ch in w[1:]) or re.search(r"\d", w)) and w not in exact]
            cap_new = [
                w
                for i, w in enumerate(_words(new))
                if w[:1].isupper() and w.lower() not in vocab and i > 0 and not re.search(r"[.!?:]\s*$", new[: new.find(w)])
            ]
            if new_names or cap_new:
                why = f"new name or term: {', '.join((new_names + cap_new)[:3])}"
            elif difflib.SequenceMatcher(a=_words(old.lower()), b=_words(new.lower())).ratio() < 0.55:
                why = "rewritten too much"
        if it["links"] or it["rules"]:
            why = why or "it has a link or underline"
        runs = _styled_runs(it)
        for s in runs:
            if s not in new:
                why = why or f"lost the styled words '{s[:30]}'"
        if runs and old.startswith(runs[0]) and not new.startswith(runs[0]):
            why = why or "moved the bold lead-in"
        if why:
            notes.append(f"{e['id']}: kept original ({why})")
        else:
            ok_edits[it["id"]] = new
    ok_orders = {}
    for o in orders:
        L = U["lists"].get(o.get("list"))
        if not L:
            continue
        ids = [i["id"] for i in L["items"]]
        if sorted(o.get("ids", [])) == sorted(ids) and o["ids"] != ids:
            ok_orders[L["id"]] = list(o["ids"])
        elif o.get("ids") != ids:
            notes.append(f"{o.get('list')}: order kept (not a reordering of the same bullets)")
    return ok_edits, ok_orders, notes


def _body_font(it):
    return collections.Counter(s["font"] for l in it["lines"] for c, s in l["chars"] if not c["c"].isspace()).most_common(1)[0][0]


def _styled_runs(it):
    """Text in a style other than the item's body font (a bold lead-in, an italic title): kept, and kept styled."""
    body = _body_font(it)
    runs, cur, font = [], "", None
    for l in it["lines"]:
        for c, s in l["chars"]:
            if s["font"] != font:
                if cur.strip() and font != body:
                    runs.append((font, cur.strip()))
                cur, font = "", s["font"]
            cur += c["c"]
        cur += " "
    if cur.strip() and font != body:
        runs.append((font, cur.strip()))
    return [t for _, t in runs if len(t) > 1]


# ---------------------------------------------------------------- writing
def _styled_tokens(it, text):
    """Split new text into words; each word is a list of (piece, font) keeping bold/italic runs from the original."""
    body = _body_font(it)
    style = [body] * len(text)
    seen = set()
    for l in it["lines"]:
        for c, s in l["chars"]:
            if s["font"] != body:
                seen.add(s["font"])
    for font in seen:
        cur, out = "", []
        for l in it["lines"]:
            for c, s in l["chars"]:
                if s["font"] == font:
                    cur += c["c"]
                elif cur:
                    out.append(cur)
                    cur = ""
            if cur:
                cur += " "
        if cur:
            out.append(cur)
        pos = 0
        for r in [r.strip() for r in out if r.strip()]:
            k = text.find(r, pos)
            if k >= 0:
                for i in range(k, k + len(r)):
                    style[i] = font
                pos = k + len(r)
    words, word = [], []
    for ch, f in zip(text, style):
        if ch == " ":
            if word:
                words.append(word)
            word = []
            continue
        if word and word[-1][1] == f:
            word[-1] = (word[-1][0] + ch, f)
        else:
            word.append((ch, f))
    if word:
        words.append(word)
    return words


def _wrap(words, widths, space, first_w, cont_w):
    lines, cur, w = [], [], 0
    limit = first_w
    for word, ww in zip(words, widths):
        add = ww if not cur else w + space + ww
        if cur and add > limit + 0.3:
            lines.append((cur, w))
            cur, w, limit = [], 0, cont_w
            add = ww
        cur.append((word, ww))
        w = add
    if cur:
        lines.append((cur, w))
    return lines


def apply(pdf, U, edits, orders, out, justify=None):
    """Write the tailored PDF. Returns (True, notes) or (False, reason); on False nothing usable is written."""
    doc = fitz.open(pdf)
    fonts = Fonts(doc)
    by = {it["id"]: it for it in U["items"]}
    groups = []  # (page, [items in new order], slot model)
    touched = set()
    for lid, L in U["lists"].items():
        new_ids = orders.get(lid)
        if new_ids or any(i["id"] in edits for i in L["items"]):
            seq = [by[i] for i in (new_ids or [i["id"] for i in L["items"]])]
            groups.append((L["items"], seq))
            touched.update(i["id"] for i in L["items"])
    for iid in edits:
        if iid not in touched:
            groups.append(([by[iid]], [by[iid]]))
            touched.add(iid)
    if not groups:
        doc.close()
        return False, ("nothing to change", None)
    plans = []
    for orig, seq in groups:
        page = doc[orig[0]["page"]]
        size = orig[0]["size"]
        ys = [l["y"] for it in orig for l in it["lines"]]
        within = [b["y"] - a["y"] for it in orig for a, b in zip(it["lines"], it["lines"][1:])]
        between = [b["lines"][0]["y"] - a["lines"][-1]["y"] for a, b in zip(orig, orig[1:])]
        pitch = sorted(within)[len(within) // 2] if within else (sorted(between)[len(between) // 2] if between else size * 1.25)
        inner = sum(it["lines"][-1]["y"] - it["lines"][0]["y"] for it in orig)
        gap = (ys[-1] - ys[0] - inner) / (len(orig) - 1) if len(orig) > 1 else pitch
        right = max(it["right"] for it in orig)
        ends = [l["x1"] for it in orig for l in it["lines"][:-1]]
        just = justify if justify is not None else _justified(orig, fonts)
        if just and ends:
            right = max(ends)
        y = ys[0]
        placed = []
        for it in seq:
            if it["id"] not in edits:
                res = {}
                for l in it["lines"]:
                    for c, s in l["chars"]:
                        res.setdefault(s["font"], "")
                        res[s["font"]] += c["c"]
                for f, txt in list(res.items()):
                    r = fonts.get(f, txt)
                    if not r:
                        doc.close()
                        return False, (f"font {re.sub(r'^[A-Z]{6}[+]', '', f)} lacks a character", _culprit(it, seq, edits, orders))
                    res[f] = r
                placed.append((it, y, None, res, it["size"], 0, 0, 0, 0))
                y += it["lines"][-1]["y"] - it["lines"][0]["y"] + gap
                continue
            text = edits.get(it["id"], it["text"])
            words = _styled_tokens(it, text)
            fs = {}
            for wd in words:
                for piece, f in wd:
                    fs[f] = fs.get(f, "") + piece
            body = _body_font(it)
            fs[body] = fs.get(body, "") + " "
            res = {}
            for f, t in fs.items():
                r = fonts.get(f, t)
                if not r:
                    doc.close()
                    return False, (f"font {re.sub(r'^[A-Z]{6}[+]', '', f)} lacks a character", _culprit(it, seq, edits, orders))
                res[f] = r
            fsize = it["size"]
            widths = [sum(res[f][1].text_length(p, fsize) for p, f in wd) for wd in words]
            space = res[body][1].text_length(" ", fsize)
            x_first = it["text_x"]
            x_cont = it["cont_x"] if it["cont_x"] is not None else (next((o["cont_x"] for o in orig if o["cont_x"] is not None), None) or x_first)
            lines = _wrap(words, widths, space, right - x_first, right - x_cont)
            if any(w > right - (x_cont if n else x_first) + 0.5 for n, (_, w) in enumerate(lines)):
                doc.close()
                return False, ("a word is wider than the line", ("edit", it["id"]))
            if it["id"] in edits and len(lines) > len(it["lines"]):
                doc.close()
                return False, ("the new wording needs more lines", ("edit", it["id"]))
            color = it["lines"][0]["chars"][0][1]["color"]
            placed.append((it, y, lines, res, fsize, space, x_first, x_cont, color))
            y += pitch * (len(lines) - 1) + gap
        last = placed[-1]
        bottom = last[1] + (last[0]["lines"][-1]["y"] - last[0]["lines"][0]["y"] if last[2] is None else pitch * (len(last[2]) - 1))
        if os.environ.get("CVDOC_DEBUG"):
            print(
                "group",
                [i["id"] for i in seq],
                "ys",
                ys,
                "pitch",
                round(pitch, 2),
                "gap",
                round(gap, 2),
                "right",
                round(right, 1),
                "just",
                just,
                [(p[0]["id"], len(p[0]["lines"]), len(p[2]) if p[2] else "same") for p in placed],
            )
        if bottom > max(ys) + 1.0:
            doc.close()
            return False, ("it would run longer than the original block", _culprit(seq[0], seq, edits, orders))
        plans.append((page, orig, placed, right, just, pitch))
    still = set()  # lists whose bullets end up exactly where they were: leave the bullets alone
    for n, (page, orig, placed, *_r) in enumerate(plans):
        same_kind = (
            all(i["marker"] and i["marker"]["kind"] == orig[0]["marker"]["kind"] and i["marker"].get("c") == orig[0]["marker"].get("c") for i in orig)
            if orig[0]["marker"]
            else True
        )
        if same_kind and all(abs(a["lines"][0]["y"] - p[1]) < 0.3 for a, p in zip(orig, placed)):
            still.add(n)
    bullets = {}
    for n, (page, orig, *_r) in enumerate(plans):  # measured now, while the originals are still on the page
        for it in orig:
            if n not in still and it["marker"] and it["marker"]["kind"] == "text":
                bullets[it["id"]] = fonts.marker(page, it["marker"], _body_font(it))
    for page, orig, placed, right, just, pitch in plans:  # underlines first
        moving = [d for it in orig for d in it["rules"]]
        for d in moving:
            page.add_redact_annot(d["rect"] + (-0.1, -0.1, 0.1, 0.1), fill=False)
        if moving:
            page.apply_redactions(images=0, graphics=1)
    # Drawn bullets get a pass of their own: next to a text redaction that partly touches them they would survive.
    for n, (page, orig, placed, *_r) in enumerate(plans):
        marks = [it["marker"] for it in orig if it["marker"] and it["marker"]["kind"] == "draw"] if n not in still else []
        if not marks:
            continue
        hollow = any(m["d"].get("color") is not None for m in marks)  # outlines only go with "remove if touched"
        others = page.get_drawings()
        for m in marks:
            g = 0.6 + (m["d"].get("width") or 0)
            box = m["rect"] + (-g, -g, g, g)
            if hollow and sum(1 for d in others if (d["rect"] + (-0.1, -0.1, 0.1, 0.1)).intersects(box)) > 1:
                culprit = _culprit(orig[0], [p[0] for p in placed], edits, orders)
                doc.close()
                return False, ("a hollow bullet sits on other artwork", culprit)
            page.add_redact_annot(box, fill=False)
        page.apply_redactions(images=0, graphics=2 if hollow else 1)
    for n, (page, orig, placed, right, just, pitch) in enumerate(plans):
        for it in orig:
            for l in it["lines"]:
                s, x0 = l["size"], l["x0"]
                if it["marker"] and n not in still:
                    x0 = min(x0, it["marker"]["x"])
                page.add_redact_annot(fitz.Rect(x0 - 0.5 if n not in still else x0 + 0.1, l["y"] - 0.6 * s, l["x1"] + 0.5, l["y"] - 0.12 * s), fill=False)
        page.apply_redactions(images=0, graphics=0)
    used = {}
    for n, (page, orig, placed, right, just, pitch) in enumerate(plans):
        inserted = {}
        for it, y0, lines, res, fsize, space, x_first, x_cont, color in placed:
            col = tuple(((color >> k) & 255) / 255 for k in (16, 8, 0))
            for d in it["rules"]:
                _redraw(page, d, y0 - it["lines"][0]["y"])
            mk = it["marker"] if n not in still else None
            if mk and mk["kind"] == "text":
                if not bullets[it["id"]]:
                    doc.close()
                    return False, ("bullet font unavailable", _culprit(it, [p[0] for p in placed], edits, orders))
                r, bsize, bx, bdy = bullets[it["id"]]
                _ins(page, inserted, used, r, mk["c"])
                mc = mk["color"]
                page.insert_text((bx, y0 + bdy), mk["c"], fontname=r[0], fontsize=bsize, color=tuple(((mc >> k) & 255) / 255 for k in (16, 8, 0)))
            elif mk:
                _redraw(page, mk["d"], y0 + mk["dy"] - mk["d"]["rect"].y0)
            if lines is None:  # unchanged words: same line breaks, same word positions, moved to the new slot
                y_first = it["lines"][0]["y"]
                for l in it["lines"]:
                    y = y0 + (l["y"] - y_first)
                    run, rx, rs = "", None, None
                    for c, s in l["chars"] + [({"c": " ", "origin": (0, 0)}, None)]:
                        if c["c"].isspace() or s is None or (rs and (s["font"], s["size"], s["color"]) != (rs["font"], rs["size"], rs["color"])):
                            if run and rs:
                                if c["c"].isspace() and s is not None:
                                    run += " "  # keep the real space so the PDF still reads as separate words
                                alias, F, buf = res[rs["font"]]
                                _ins(page, inserted, used, res[rs["font"]], run)
                                rc = rs["color"]
                                page.insert_text(
                                    (rx, y + (rs["y"] - l["y"])),
                                    run,
                                    fontname=alias,
                                    fontsize=rs["size"],
                                    color=tuple(((rc >> k) & 255) / 255 for k in (16, 8, 0)),
                                )
                            run, rx, rs = "", None, None
                            if c["c"].isspace() or s is None:
                                continue
                        if not run:
                            rx, rs = c["origin"][0], s
                        run += c["c"]
                continue
            for k, (wl, w) in enumerate(lines):
                x = x_first if k == 0 else x_cont
                y = y0 + k * pitch
                gaps = len(wl) - 1
                extra = (right - x - w) if (just and k < len(lines) - 1 and gaps) else 0
                sp = space + (extra / gaps if gaps and 0 < extra < space * 4 * gaps else 0)
                for word, ww in wl:
                    for piece, f in word:
                        alias, F, buf = res[f]
                        _ins(page, inserted, used, res[f], piece)
                        page.insert_text((x, y), piece, fontname=alias, fontsize=fsize, color=col)
                        x += F.text_length(piece, fsize)
                    x += sp
    for page, orig, placed, *_r in plans:
        moved = [(k, y0 - it["lines"][0]["y"]) for it, y0, *_s in placed for k in it["links"]]
        old = {k["xref"] for k, _ in moved}
        for k in page.get_links():  # redaction drops the links it touches; remove any that survived, then put all back
            if k["xref"] in old:
                page.delete_link(k)
        for k, dy in moved:
            page.insert_link({**{a: v for a, v in k.items() if a not in ("xref", "id")}, "from": k["from"] + (0, dy, 0, dy)})
    _readable(doc, used)
    # no re-subsetting: it breaks the text encoding of fonts Word embedded
    doc.save(out, garbage=3, deflate=True)
    doc.close()
    return True, ""


def _justified(items, fonts):
    """Justified text has stretched spaces on every line but the last: compare the gaps with the font's own space."""
    ratios = []
    for it in items:
        for l in it["lines"][:-1]:
            ch = l["chars"]
            gaps = [
                ch[i + 1][0]["bbox"][0] - ch[i - 1][0]["bbox"][2]
                for i in range(1, len(ch) - 1)
                if ch[i][0]["c"] == " " and not ch[i - 1][0]["c"].isspace() and not ch[i + 1][0]["c"].isspace()
            ]
            r = fonts.get(ch[0][1]["font"], " ")
            if gaps and r:
                natural = r[1].text_length(" ", ch[0][1]["size"])
                ratios.append(sum(gaps) / len(gaps) / natural if natural else 1)
    return bool(ratios) and sum(ratios) / len(ratios) > 1.12


def _culprit(it, seq, edits, orders):
    lid = it.get("list")
    if lid and lid in orders:
        return ("order", lid)
    ids = [i["id"] for i in seq if i["id"] in edits]
    return ("edit", ids[0]) if ids else None


def _ins(page, done, used, r, text):
    alias, F, buf = r
    if alias not in done:
        done[alias] = page.insert_font(fontname=alias, fontbuffer=buf)
    used.setdefault(done[alias], (F, set()))[1].update(text)


def _readable(doc, used):
    """Say which character each glyph we drew stands for. Fonts reuse shapes (Segoe UI draws "(" and an Arabic ornament
    with one glyph) and the library may name the wrong one, so a copied CV, or one read by a scanner, would be garbled."""
    for xref, (F, chars) in used.items():
        pairs = {}
        for c in sorted(chars, reverse=True):  # where two characters share a glyph, the plainer one wins
            if F.has_glyph(ord(c)):
                pairs[F.has_glyph(ord(c))] = c
        rows = [f"<{g:04x}> <{c.encode('utf-16-be').hex()}>" for g, c in sorted(pairs.items())]
        body = "".join(f"{len(rows[i : i + 100])} beginbfchar\n" + "\n".join(rows[i : i + 100]) + "\nendbfchar\n" for i in range(0, len(rows), 100))
        cmap = (
            "/CIDInit /ProcSet findresource begin\n12 dict begin\nbegincmap\n/CMapName /Adobe-Identity-UCS def\n"
            "/CMapType 2 def\n1 begincodespacerange\n<0000> <ffff>\nendcodespacerange\n"
            + body
            + "endcmap\nCMapName currentdict /CMap defineresource pop\nend\nend\n"
        )
        new = doc.get_new_xref()
        doc.update_object(new, "<<>>")
        doc.update_stream(new, cmap.encode("ascii"), new=True)
        doc.xref_set_key(xref, "ToUnicode", f"{new} 0 R")


def _redraw(page, d, dy):
    sh = page.new_shape()
    for item in d["items"]:
        op = item[0]
        if op == "re":
            sh.draw_rect(fitz.Rect(item[1]) + (0, dy, 0, dy))
        elif op == "qu":
            q = item[1]
            sh.draw_quad(fitz.Quad(q.ul + (0, dy), q.ur + (0, dy), q.ll + (0, dy), q.lr + (0, dy)))
        elif op == "l":
            sh.draw_line(item[1] + (0, dy), item[2] + (0, dy))
        elif op == "c":
            sh.draw_bezier(item[1] + (0, dy), item[2] + (0, dy), item[3] + (0, dy), item[4] + (0, dy))
    sh.finish(
        fill=d.get("fill"),
        color=d.get("color"),
        width=d.get("width") or 0,
        closePath=d.get("closePath", True),
        even_odd=d.get("even_odd", False),
        fill_opacity=d.get("fill_opacity", 1) or 1,
    )
    sh.commit()


def verify(pdf, out, U, edits, orders):
    """Same page count, and exactly the expected words: the original's, with edited pieces swapped for their new text."""
    a, b = fitz.open(pdf), fitz.open(out)
    if len(a) != len(b):
        return False, "page count changed"
    if [len(p.get_links()) for p in a] != [len(p.get_links()) for p in b]:
        return False, "a link was lost"
    bag = lambda t: collections.Counter(re.findall(r"\w+", t.lower().replace("\ua78f", "·")))  # noqa: E731
    want = bag(" ".join(p.get_text() for p in a))
    for iid, new in edits.items():
        it = next(i for i in U["items"] if i["id"] == iid)
        want = want - bag(it["text"]) + bag(new)
    got = bag(" ".join(p.get_text() for p in b))
    missing, extra = want - got, got - want
    if missing or extra:
        return False, f"text differs after editing (missing {list(missing)[:4]}, extra {list(extra)[:4]})"
    chars = lambda t: collections.Counter(re.sub(r"\s", "", unicodedata.normalize("NFKC", t)))  # noqa: E731
    want = chars("".join(p.get_text() for p in a))
    for iid, new in edits.items():
        want = want - chars(next(i for i in U["items"] if i["id"] == iid)["text"]) + chars(new)
    got = chars("".join(p.get_text() for p in b))
    if want - got or got - want:
        return False, f"characters differ after editing (missing {list(want - got)[:4]}, extra {list(got - want)[:4]})"
    return True, ""


def tailor(pdf, U, edits, orders, out):
    """Apply and verify. A change that can't be done faithfully is dropped and the rest is tried again.
    Returns (ok, notes, edits_kept, orders_kept); ok is False only if nothing could be applied."""
    edits, orders, notes = dict(edits), dict(orders), []
    for _ in range(12):
        if not edits and not orders:
            break
        ok, why = apply(pdf, U, edits, orders, out)
        culprit = None
        if not ok:
            why, culprit = why
        else:
            ok, why = verify(pdf, out, U, edits, orders)
            if not ok:
                culprit = ("edit", next(iter(edits))) if edits else ("order", next(iter(orders)))
        if ok:
            return True, notes, edits, orders
        if Path(out).exists():
            Path(out).unlink()
        if not culprit:
            notes.append(why)
            break
        kind, key = culprit
        (edits if kind == "edit" else orders).pop(key, None)
        notes.append(f"{key}: kept as in the original ({why})")
    return False, notes, {}, {}


if __name__ == "__main__":  # quick look: python cvdoc.py file.pdf
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    U = units(sys.argv[1])
    for r in summary(U):
        print(r["id"], r["list"] or "-", f"[{r['under'][:18]}]", r["lines"], "|", r["text"][:90])
