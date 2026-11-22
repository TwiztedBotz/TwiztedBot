"""
Read "Cost: N" from a vendor tooltip.

The tooltip's first line is the cost ("Cost: 18954"). Its colour follows the
item's quality -- white for normal items, blue for magic, grey for socketed
-- so everything here works on the brightest colour channel, scaled by the
line's own brightness, and colour never matters.

Templates (cut from the user's 1920x1080 screenshots on 2026-11-15):
  templates/ui/cost_label.png        the word "Cost:"
  templates/ui/cost_digits/0..9.png  one glyph each (0 is the slashed zero)
  templates/ui/cost_buyline.png      "Right Click to Buy" (tooltip footer)

How a read works:
  1. find "Cost:" anywhere near the hovered item (normalised correlation,
     so a grey label matches a white template)
  2. take the glyphs to the right of the colon on that line, stopping at
     the first wide gap
  3. match each glyph against the ten digits
  4. check the read: every tooltip line is centred, so the "Cost: N" line
     must share its centre with the "Right Click to Buy" footer. A digit
     hidden by the cursor or cut off moves the centre by ~8 px and the
     read is refused instead of returning a too-cheap price.

Without the templates, or when anything does not match cleanly, this
returns None -- and the shopper never buys an item whose price it could
not read.
"""

from __future__ import annotations

from typing import Dict, List, Optional, Tuple

import numpy as np

LABEL = "ui/cost_label"
DIGIT = "ui/cost_digits/{}"
BUYLINE = "ui/cost_buyline"
CENTRE_OFFSET = 1.5     # footer centre - cost centre, measured on 5 tooltips
CENTRE_TOL = 3.0        # one digit dropped shifts the cost centre ~8.5 px
LEAD_GAP = (13, 22)     # colon -> first digit, measured 17-18 px
LABEL_MIN = 0.80        # "Cost:" match score (same-font matches score ~1.0)
DIGIT_MIN = 0.80        # per-glyph score; the runner-up digit scores <= 0.64
GAP_END = 12            # px of blank columns that ends the number


def _gray(img: np.ndarray) -> np.ndarray:
    if img.ndim == 2:
        return img.astype(np.float32)
    return img.max(axis=2).astype(np.float32)


def _norm(a: np.ndarray) -> np.ndarray:
    a = a.astype(np.float32)
    return a / max(1.0, float(a.max()))


def _templates(templates) -> Tuple[Optional[np.ndarray],
                                   Dict[str, np.ndarray],
                                   Optional[np.ndarray]]:
    cache = getattr(templates, "_cache", None)
    if cache is None:
        return None, {}, None
    label = cache.get(LABEL)
    foot = cache.get(BUYLINE)
    digits = {}
    for d in "0123456789":
        t = cache.get(DIGIT.format(d))
        if t is not None:
            digits[d] = _norm(_gray(t))
    return ((_norm(_gray(label)) if label is not None else None), digits,
            (_norm(_gray(foot)) if foot is not None else None))


def _ncc(a: np.ndarray, b: np.ndarray) -> float:
    a = a - a.mean()
    b = b - b.mean()
    den = float(np.sqrt((a * a).sum() * (b * b).sum()))
    return float((a * b).sum() / den) if den > 1e-6 else 0.0


def _glyphs(band: np.ndarray) -> List[Tuple[int, int, int, int]]:
    """Column-separated glyph boxes (x, y, w, h) in a text line, left to
    right, ending at the first gap wider than GAP_END."""
    peak = float(band.max())
    if peak < 25:
        return []
    on = band > max(25.0, 0.3 * peak)
    cols = on.any(axis=0)
    out: List[Tuple[int, int, int, int]] = []
    start, gap = None, 0
    for x, c in enumerate(list(cols) + [False]):
        if c:
            if start is None:
                if out and gap > GAP_END:
                    break
                start = x
            gap = 0
        else:
            if start is not None:
                rows = np.where(on[:, start:x].any(axis=1))[0]
                out.append((start, int(rows.min()), x - start,
                            int(rows.max() - rows.min() + 1)))
                start = None
            gap += 1
    return out


def _digit(glyph: np.ndarray, digits: Dict[str, np.ndarray]
           ) -> Tuple[Optional[str], float]:
    import cv2
    h, w = glyph.shape
    best, score = None, -1.0
    for d, t in digits.items():
        th, tw = t.shape
        if abs(tw - w) > 4 or abs(th - h) > 4:
            continue
        g = cv2.resize(_norm(glyph), (tw, th), interpolation=cv2.INTER_AREA)
        sc = _ncc(g, t)
        if sc > score:
            best, score = d, sc
    return best, score


def find_label(img: np.ndarray, near: Tuple[int, int], label: np.ndarray
               ) -> Optional[Tuple[int, int, int, int, float]]:
    """Where "Cost:" is: (x, y, w, h, score) in screen pixels."""
    import cv2
    h, w = img.shape[:2]
    x, y = near
    x0, x1 = max(0, x - 700), min(w, x + 700)
    y0, y1 = max(0, y - 700), min(h, y + 700)
    roi = _gray(img[y0:y1, x0:x1])
    lh, lw = label.shape
    if roi.shape[0] < lh or roi.shape[1] < lw:
        return None
    res = cv2.matchTemplate(roi, label.astype(np.float32),
                            cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(res)
    if score < LABEL_MIN:
        return None
    return x0 + mx, y0 + my, lw, lh, float(score)


def footer_centre(img: np.ndarray, label_xy: Tuple[int, int],
                  foot: np.ndarray) -> Optional[float]:
    """Centre x of the "Right Click to Buy" line below the cost label."""
    import cv2
    h, w = img.shape[:2]
    lx, ly = label_xy
    x0, x1 = max(0, lx - 450), min(w, lx + 650)
    y0, y1 = min(h, ly + 20), min(h, ly + 700)
    roi = _gray(img[y0:y1, x0:x1])
    fh, fw = foot.shape
    if roi.shape[0] < fh or roi.shape[1] < fw:
        return None
    res = cv2.matchTemplate(roi, foot.astype(np.float32),
                            cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, _my) = cv2.minMaxLoc(res)
    if score < LABEL_MIN:
        return None
    return x0 + mx + fw / 2.0


def read_cost_detail(img: np.ndarray, near: Tuple[int, int], templates
                     ) -> Tuple[Optional[int], str]:
    """(price or None, why) -- the reason is for logs and tests."""
    label, digits, foot = _templates(templates)
    if label is None or foot is None or len(digits) < 10:
        return None, "cost templates missing"
    found = find_label(img, near, label)
    if found is None:
        return None, "no 'Cost:' label near the item"
    lx, ly, lw, lh, _ = found
    h, w = img.shape[:2]
    by0, by1 = max(0, ly - 3), min(h, ly + lh + 3)
    bx0, bx1 = lx + lw + 2, min(w, lx + lw + 260)
    band = _gray(img[by0:by1, bx0:bx1])
    boxes = _glyphs(band)
    if not boxes:
        return None, "no digits after 'Cost:'"
    lead = bx0 + boxes[0][0] - (lx + _ink_right(label))
    if not LEAD_GAP[0] <= lead <= LEAD_GAP[1]:
        return None, f"gap after 'Cost:' is {lead} px (first digit hidden?)"
    text = ""
    for gx, gy, gw, gh in boxes:
        d, sc = _digit(band[gy:gy + gh, gx:gx + gw], digits)
        if d is None or sc < DIGIT_MIN:
            return None, f"glyph {len(text) + 1} unreadable ({sc:.2f})"
        text += d
    if len(text) > 7:
        return None, f"implausible price {text}"
    left = lx + _ink_left(label)
    right = bx0 + boxes[-1][0] + boxes[-1][2]
    centre = (left + right) / 2.0
    fc = footer_centre(img, (lx, ly), foot)
    if fc is None:
        return None, f"read {text} but no 'Right Click to Buy' to check it"
    if abs(fc - centre - CENTRE_OFFSET) > CENTRE_TOL:
        return None, (f"read {text} but the line is off-centre by "
                      f"{fc - centre - CENTRE_OFFSET:+.1f} px (digit hidden?)")
    return int(text), text


def _ink_right(label: np.ndarray) -> int:
    """One past the last inked column of the label template (the colon)."""
    cols = np.where((label > 0.3).any(axis=0))[0]
    return int(cols[-1]) + 1 if cols.size else label.shape[1]


def _ink_left(label: np.ndarray) -> int:
    """First column of the label template that has ink (the 'C')."""
    cols = np.where((label > 0.3).any(axis=0))[0]
    return int(cols[0]) if cols.size else 0


def read_cost(img: np.ndarray, near: Tuple[int, int], templates
              ) -> Optional[int]:
    price, _ = read_cost_detail(img, near, templates)
    return price
