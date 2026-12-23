"""
table_fallback.py — fallback for one specific kind of table (FALLBACK ONLY)

Some PDFs (e.g. machine-parameter SOPs exported through a print/stamping tool) draw every table
border as hundreds of thin FILLED shapes instead of lines, and use VERTICAL (rotated) column
headers. pdfplumber's normal table detection then sees many phantom columns: values of
neighbouring columns are merged or split and the vertical headers are lost.

For such a table area only, the table is rebuilt from the border shapes themselves (as border
segments, so merged cells stay merged), the vertical header text is read bottom-to-top, and the
rebuilt table replaces the tables found by the normal detection in that area.

The fallback is used for a table area ONLY if all of these hold:
  - the area's borders are thin filled shapes (>= MIN_THIN_SHAPES) and it has no stroked lines,
  - it contains vertical (rotated) text (>= MIN_ROTATED_CHARS characters),
  - the normal detection found a table there and the rebuilt version has no more columns,
  - every character of the area appears in the rebuilt table exactly once.
Otherwise - and for every other table, page and document - the tables found by the normal
detection are returned unchanged. Any error also returns them unchanged.
"""
from collections import Counter

THIN = 1.6               # a filled shape at most this thick (pt) is a border segment
MIN_THIN_SHAPES = 20
MIN_ROTATED_CHARS = 10


# ---------------------------------------------------------------------------- border segments
def _thin_segments(rects):
    """Border segments, as explicit line objects for pdfplumber (vertical, horizontal)."""
    v, h = [], []
    for r in rects:
        if not r.get("fill") or r.get("stroke"):
            continue
        w, hh = r["x1"] - r["x0"], r["bottom"] - r["top"]
        if w <= THIN and hh > w:
            xc = (r["x0"] + r["x1"]) / 2
            v.append({"x0": xc, "x1": xc, "top": r["top"], "bottom": r["bottom"], "width": 0, "height": hh,
                      "object_type": "line", "orientation": "v"})
        elif hh <= THIN and w > hh:
            yc = (r["top"] + r["bottom"]) / 2
            h.append({"x0": r["x0"], "x1": r["x1"], "top": yc, "bottom": yc, "width": w, "height": 0,
                      "object_type": "line", "orientation": "h"})
    return v, h


def _regions(page, gap=4):
    """One area per table: shapes that touch or overlap vertically belong to the same table."""
    iv = sorted((r["top"], r["bottom"]) for r in page.rects)
    bands = []
    for t, b in iv:
        if bands and t <= bands[-1][1] + gap:
            bands[-1][1] = max(bands[-1][1], b)
        else:
            bands.append([t, b])
    out = []
    for t, b in bands:
        rs = [r for r in page.rects if r["top"] >= t - 0.5 and r["bottom"] <= b + 0.5]
        if not rs:
            continue
        x0, x1 = min(r["x0"] for r in rs), max(r["x1"] for r in rs)
        if b - t > 15 and x1 - x0 > 50:
            out.append((x0, t, x1, b))
    return out


def _center_in(c, bbox):
    x0, top, x1, bottom = bbox
    return x0 <= (c["x0"] + c["x1"]) / 2 <= x1 and top <= (c["top"] + c["bottom"]) / 2 <= bottom


# ---------------------------------------------------------------------------- cell text
def _cell_text(page, bbox):
    chars = [c for c in page.chars if _center_in(c, bbox)]
    up = [c for c in chars if c.get("upright", True)]
    rot = [c for c in chars if not c.get("upright", True)]
    parts = []
    if up:
        cell = page.crop(bbox).filter(lambda o: o.get("object_type") != "char" or o.get("upright", True))
        parts.append(cell.extract_text(x_tolerance=1.5, y_tolerance=2) or "")
    if rot:
        # vertical text is read bottom-to-top; its lines are stacked left-to-right
        cols = []
        for c in sorted(rot, key=lambda c: c["x0"]):
            if cols and abs(c["x0"] - cols[-1][0]) <= 2.5:
                cols[-1][1].append(c)
            else:
                cols.append([c["x0"], [c]])
        for _, col in cols:
            col.sort(key=lambda c: -c["bottom"])
            word = ""
            for i, c in enumerate(col):
                if i and (col[i - 1]["top"] - c["bottom"]) > 0.25 * (c.get("size") or 6):
                    word += " "          # a visible gap between characters is a space
                word += c["text"]
            parts.append(word)
    return " ".join(" ".join(parts).split())


def _rows(page, table):
    """Cell texts per row. A cell that spans several rows (the row border is drawn only in other
    columns) is divided at those borders ONLY if it holds horizontal text on both sides of a
    border and no character crosses that border (e.g. two machines written one under the other).
    Genuinely merged cells and vertical header text keep their text in their first row."""
    tops = [row.bbox[1] for row in table.rows]
    bands = [(tops[k], tops[k + 1] if k + 1 < len(tops) else table.bbox[3]) for k in range(len(tops))]
    out = [[None] * len(r.cells) for r in table.rows]
    for ri, row in enumerate(table.rows):
        for ci, cell in enumerate(row.cells):
            if not cell:
                continue
            x0, top, x1, bottom = cell
            covered = [k for k, (bt, bb) in enumerate(bands) if bt >= top - 0.5 and bb <= bottom + 0.5]
            if len(covered) > 1:
                chars = [c for c in page.chars if _center_in(c, cell)]
                upright_only = bool(chars) and all(c.get("upright", True) for c in chars)
                borders = [bands[k][0] for k in covered[1:]]
                crosses = any(c["top"] < y < c["bottom"] for c in chars for y in borders)
                if upright_only and not crosses:
                    parts = [(k, _cell_text(page, (x0, bands[k][0], x1, bands[k][1]))) for k in covered]
                    if sum(1 for _, txt in parts if txt) > 1:
                        for k, txt in parts:
                            out[k][ci] = txt
                        continue
            out[ri][ci] = _cell_text(page, cell)
    return out


class FallbackTable:
    """Stand-in for a pdfplumber Table, as used by the page processing: .bbox and .extract()."""
    def __init__(self, bbox, rows):
        self.bbox = bbox
        self._rows = rows

    def extract(self):
        return [list(r) for r in self._rows]


# ---------------------------------------------------------------------------- per-area decision
def _overlaps(a, b, min_overlap=0.5):
    return min(a[2], b[2]) - max(a[0], b[0]) > min_overlap and min(a[3], b[3]) - max(a[1], b[1]) > min_overlap


def _qualifies(root, region):
    shapes = [r for r in root.rects if _overlaps((r["x0"], r["top"], r["x1"], r["bottom"]), region, 0)]
    thin = sum(1 for r in shapes if r.get("fill") and not r.get("stroke")
               and min(r["x1"] - r["x0"], r["bottom"] - r["top"]) <= THIN)
    stroked = sum(1 for r in shapes if r.get("stroke")) + sum(
        1 for l in root.lines if _overlaps((l["x0"], l["top"], l["x1"], l["bottom"]), region, 0))
    rotated = sum(1 for c in root.chars if not c.get("upright", True) and _center_in(c, region))
    return thin >= MIN_THIN_SHAPES and stroked == 0 and rotated >= MIN_ROTATED_CHARS


def _rebuild(root, region):
    px0, ptop, px1, pbottom = root.bbox
    area = root.crop((max(px0, region[0] - 1), max(ptop, region[1] - 1),
                      min(px1, region[2] + 1), min(pbottom, region[3] + 1)))
    v, h = _thin_segments(area.rects)
    if len(v) < 2 or len(h) < 2:
        return [], area
    # Edges of wide filled bars (product title bars spanning the table): some have no drawn
    # border of their own, their fill is the edge of the title row.
    width = region[2] - region[0]
    bars = [r for r in area.rects
            if r.get("fill") and (r["x1"] - r["x0"]) >= 0.8 * width and (r["bottom"] - r["top"]) > THIN]
    # a highlight inside a title bar (the outer bar is at most twice as tall) is not an edge;
    # a title bar inside the whole-table background still is
    inside = lambda a, b: (a is not b and a["x0"] >= b["x0"] - 0.5 and a["x1"] <= b["x1"] + 0.5
                           and a["top"] >= b["top"] - 0.5 and a["bottom"] <= b["bottom"] + 0.5
                           and (b["bottom"] - b["top"]) <= 2 * (a["bottom"] - a["top"]) + 1)
    for r in bars:
        if any(inside(r, other) for other in bars):
            continue          # a highlight inside the title bar: only the outer bar is an edge
        v += [{"x0": x, "x1": x, "top": r["top"], "bottom": r["bottom"], "width": 0,
               "height": r["bottom"] - r["top"], "object_type": "line", "orientation": "v"}
              for x in (r["x0"], r["x1"])]
        h += [{"x0": r["x0"], "x1": r["x1"], "top": y, "bottom": y, "width": r["x1"] - r["x0"],
               "height": 0, "object_type": "line", "orientation": "h"} for y in (r["top"], r["bottom"])]
    found = area.find_tables({"vertical_strategy": "explicit", "horizontal_strategy": "explicit",
                              "explicit_vertical_lines": v, "explicit_horizontal_lines": h,
                              "snap_tolerance": 2.5, "join_tolerance": 2.5, "intersection_tolerance": 2.5,
                              "edge_min_length": 1})
    return [FallbackTable(t.bbox, _rows(area, t)) for t in found], area


def _complete(tables, area):
    """Every (non-space) character of the area appears in the rebuilt tables exactly once."""
    pdf_chars = Counter(c["text"] for c in area.chars if c["text"].strip())
    out_chars = Counter()
    for t in tables:
        for row in t.extract():
            for cell in row:
                if cell:
                    out_chars.update(ch for ch in cell if ch.strip())
    return pdf_chars == out_chars


def find_tables(page, original_tables):
    """
    page: the (cropped) pdfplumber page being processed; original_tables: what the normal
    detection returned for it. Returns original_tables unchanged unless a table area of this
    page qualifies for the fallback (see module docstring).
    A rebuilt table is taken whole, including rows that lie in the page margins cut off by the
    page processing (e.g. a product title row just above the safe area).
    """
    try:
        root = page if getattr(page, "is_original", True) else page.root_page
        rebuilt, replaced = [], []
        for region in _regions(root):
            if not _overlaps(region, page.bbox, 5) or not _qualifies(root, region):
                continue
            original_here = [t for t in original_tables if _overlaps(t.bbox, region)]
            if not original_here:
                continue
            tables, area = _rebuild(root, region)
            if not tables or any(len(t.extract()) < 2 for t in tables):
                continue
            original_cols = max(len(row) for t in original_here for row in (t.extract() or [[]]))
            if max(len(row) for t in tables for row in t.extract()) > original_cols:
                continue
            if not _complete(tables, area):
                continue
            rebuilt.extend(tables)
            replaced.append(region)
        if not rebuilt:
            return original_tables
        kept = [t for t in original_tables if not any(_overlaps(t.bbox, r) for r in replaced)]
        print(f"      [Table Fallback] Page {getattr(page, 'page_number', '?')}: {len(rebuilt)} table(s) rebuilt "
              f"(borders drawn as filled shapes, vertical headers).")
        return sorted(kept + rebuilt, key=lambda t: t.bbox[1])
    except Exception as e:
        print(f"      [Table Fallback] skipped ({e}); normal table detection kept.")
        return original_tables
