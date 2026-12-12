"""core/logo.py - the TERMINUS logo (Earth and a rotating satellite) as colored terminal art.

The shape comes from terminus_logo.txt (100 x 50 characters, '.' = empty space). Colors are assigned by
region from the position of each cell, and brightness follows the character's density:
    satellite body  silver      satellite panels  gold      Earth rim  cyan
    Earth           dense characters = ocean (blue), the sparse "dead space" the artist left inside the
                    disc = land (Africa and the Red Sea / Arabia), colored brown to green (the characters themselves are colored; there is no background fill)
    space           a few dim stars (color mode only)
The land shape is not invented: it is the sparse region of the art itself, smoothed so it stays one landmass.
`render()` picks the full size or a half-size version (2x2 blocks averaged) to fit the terminal.
"""
from __future__ import annotations

import math
import os
import shutil
from typing import List, Optional, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGO_PATH = os.path.join(ROOT, "terminus_logo.txt")
RESET = "\033[0m"
RAMP = " .:-=+*#%@"
DENS = {" ": 0.0, ".": 0.0, ":": 0.30, "-": 0.35, "=": 0.45, "+": 0.50, "*": 0.60, "#": 0.75, "%": 0.85, "@": 1.0}
Color = Tuple[int, int, int]
Cell = Tuple[str, Optional[Color], bool]   # (character, foreground rgb or None = empty space, is_land)


def load_art(path: str = LOGO_PATH) -> List[str]:
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().rstrip("\n").split("\n")
    except OSError:
        return []
    w = max((len(ln) for ln in lines), default=0)
    return [ln.ljust(w) for ln in lines]


def _lerp(a: Color, b: Color, t: float) -> Color:
    t = max(0.0, min(1.0, t))
    return (round(a[0] + (b[0] - a[0]) * t), round(a[1] + (b[1] - a[1]) * t), round(a[2] + (b[2] - a[2]) * t))


def _scale(c: Color, k: float) -> Color:
    return tuple(max(0, min(255, round(v * k))) for v in c)  # type: ignore[return-value]


def horizon_row(c: int, width: int, rows: int) -> float:
    """Top edge of the Earth: a shallow arc, highest in the middle."""
    x = (c - (width - 1) / 2) / ((width - 1) / 2)
    return rows * 0.64 + rows * 0.20 * x * x


def region(r: int, c: int, width: int, rows: int) -> str:
    h = horizon_row(c, width, rows)
    if r >= h - 0.5:
        return "rim" if r < h + 1.5 else "earth"
    mid = (width - 1) / 2
    if abs(c - mid) <= width * 0.14 and rows * 0.34 <= r <= rows * 0.62:
        return "body"
    return "panel"


def disc_mask(width: int, rows: int) -> List[List[bool]]:
    """Cells inside the Earth disc, clear of the bright limb line."""
    return [[r >= horizon_row(c, width, rows) + 1.5 for c in range(width)] for r in range(rows)]


def land_mask(art: List[str], radius: int = 2, threshold: float = 0.72, gap: int = 4,
              connect: bool = True) -> List[List[bool]]:
    """Land = the sparse part of the art inside the Earth disc. Density is averaged over a small window
    (twice as wide as tall: cells are about twice as tall as wide) using only disc cells, so the limb edge
    does not look sparse and isolated dark or bright characters do not break a landmass apart."""
    rows, width = len(art), (len(art[0]) if art else 0)
    disc = disc_mask(width, rows)
    dens = [[DENS.get(ch, 0.6) for ch in line] for line in art]
    land = [[False] * width for _ in range(rows)]
    for r in range(rows):
        for c in range(width):
            if not disc[r][c]:
                continue
            tot = n = 0
            for rr in range(max(0, r - radius), min(rows, r + radius + 1)):
                for cc in range(max(0, c - 2 * radius), min(width, c + 2 * radius + 1)):
                    if disc[rr][cc]:
                        tot += dens[rr][cc]
                        n += 1
            land[r][c] = n > 0 and tot / n < threshold
    # Close small gaps along each row so a landmass is one piece, not a scatter of islands.
    for r in range(rows):
        c = 0
        while c < width:
            if land[r][c]:
                c += 1
                continue
            e = c
            while e < width and not land[r][e]:
                e += 1
            if c > 0 and e < width and e - c <= gap and all(disc[r][k] for k in range(c, e)):
                for k in range(c, e):
                    land[r][k] = True
            c = e
    return _connect(land, disc) if connect else land


def _components(mask: List[List[bool]]) -> List[List[Tuple[int, int]]]:
    rows, width = len(mask), (len(mask[0]) if mask else 0)
    seen, comps = set(), []
    for r in range(rows):
        for c in range(width):
            if mask[r][c] and (r, c) not in seen:
                stack, comp = [(r, c)], []
                seen.add((r, c))
                while stack:
                    y, x = stack.pop()
                    comp.append((y, x))
                    for yy, xx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                        if 0 <= yy < rows and 0 <= xx < width and mask[yy][xx] and (yy, xx) not in seen:
                            seen.add((yy, xx))
                            stack.append((yy, xx))
                comps.append(comp)
    return comps


def _line(a: Tuple[int, int], b: Tuple[int, int]) -> List[Tuple[int, int]]:
    (r0, c0), (r1, c1) = a, b
    n = max(abs(r1 - r0), abs(c1 - c0), 1)
    return [(round(r0 + (r1 - r0) * i / n), round(c0 + (c1 - c0) * i / n)) for i in range(n + 1)]


def _connect(land: List[List[bool]], disc: List[List[bool]], min_cells: int = 8) -> List[List[bool]]:
    """One continent: fill the gulfs inside the main landmass, then join every other piece to it with a
    two-cell-thick land bridge along the shortest gap. Specks smaller than min_cells are dropped."""
    rows, width = len(land), (len(land[0]) if land else 0)
    comps = sorted(_components(land), key=len, reverse=True)
    if not comps:
        return land
    out = [[False] * width for _ in range(rows)]
    main = comps[0]
    for r, c in main:
        out[r][c] = True
    for r in {r for r, _ in main}:                      # fill each row between the main mass's edges
        cs = [c for rr, c in main if rr == r]
        for c in range(min(cs), max(cs) + 1):
            if disc[r][c]:
                out[r][c] = True
    have = [(r, c) for r in range(rows) for c in range(width) if out[r][c]]
    for comp in comps[1:]:
        if len(comp) < min_cells:
            continue
        a, b = min(((p, q) for p in comp for q in have),
                   key=lambda pq: ((pq[0][0] - pq[1][0]) * 2.0) ** 2 + (pq[0][1] - pq[1][1]) ** 2)
        for r, c in _line(a, b):
            for rr in (r, r + 1):
                if 0 <= rr < rows and disc[rr][c]:
                    out[rr][c] = True
        for r, c in comp:
            out[r][c] = True
        have = [(r, c) for r in range(rows) for c in range(width) if out[r][c]]
    return out


FILL_LAND_BLANKS = True   # empty cells inside the land get a '.' so Africa reads as one landmass
BROWN, GREEN = (168, 112, 58), (74, 168, 84)


def land_color(r: int, c: int, width: int) -> Color:
    """Brown to green gradient: brown in the north and east (Sahara, Horn, Arabia), green to the south and
    west. Blended smoothly in both directions so there are no stripes."""
    if c > width * 0.75:
        return BROWN
    south = max(0.0, min(1.0, (r - 34) / 4.0))
    west = max(0.0, min(1.0, 1.0 - (c - 24) / 56.0))
    t = 0.55 * south + 0.45 * west
    t = t * t * (3 - 2 * t)                              # smoothstep: less muddy in the middle
    return _lerp(BROWN, GREEN, t)


def cell_color(ch: str, r: int, c: int, width: int, rows: int, land: bool = False) -> Color:
    d = DENS.get(ch, 0.6)
    k = 0.45 + 0.55 * d
    reg = region(r, c, width, rows)
    if reg == "body":
        return _scale((232, 236, 246), k)
    if reg == "panel":
        t = (r / rows) * 0.6 + abs(c - (width - 1) / 2) / width * 0.8
        return _scale(_lerp((255, 214, 90), (255, 130, 30), t), k)
    if reg == "rim":
        return _scale((130, 225, 255), 0.75 + 0.25 * d)
    if land:
        return _scale(land_color(r, c, width), 1.0 + 0.2 * d)
    h = horizon_row(c, width, rows)
    depth = (r - h) / max(1.0, rows - h)
    return _scale(_lerp((40, 135, 245), (10, 45, 130), depth), k)


def _star(r: int, c: int) -> Optional[Cell]:
    h = (r * 73856093 ^ c * 19349663) % 1009
    if h < 9:
        return (".", (125, 130, 160), False)
    if h == 9:
        return ("+", (205, 210, 235), False)
    return None


def cells(art: List[str], stars: bool = True, fill_land: Optional[bool] = None) -> List[List[Cell]]:
    fill = FILL_LAND_BLANKS if fill_land is None else fill_land
    rows, width = len(art), (len(art[0]) if art else 0)
    land = land_mask(art)
    out: List[List[Cell]] = []
    for r, line in enumerate(art):
        row: List[Cell] = []
        for c, ch in enumerate(line):
            reg = region(r, c, width, rows)
            if land[r][c] and reg == "earth":
                blank = ch in (" ", ".")
                fg = cell_color("." if blank else ch, r, c, width, rows, land=True)
                row.append((("." if fill else " ") if blank else ch, fg if (fill or not blank) else None, True))
            elif ch in (" ", "."):
                st = _star(r, c) if stars and reg in ("panel", "body") else None
                row.append(st if st else (" ", None, False))
            else:
                row.append((ch, cell_color(ch, r, c, width, rows), False))
        out.append(row)
    return out


def _half(grid: List[List[Cell]]) -> List[List[Cell]]:
    out = []
    for r in range(0, len(grid) - 1, 2):
        row = []
        for c in range(0, len(grid[r]) - 1, 2):
            block = [grid[r][c], grid[r][c + 1], grid[r + 1][c], grid[r + 1][c + 1]]
            landish = [b for b in block if b[2] and b[1] is not None]
            if len(landish) >= 2:                         # mostly land: one land character
                fg = tuple(round(sum(b[1][i] for b in landish) / len(landish)) for i in range(3))
                dens = sum(max(DENS.get(b[0], 0.6), 0.3) for b in landish) / len(landish)
                row.append((RAMP[max(2, min(9, int(dens * 9.99)))], fg, True))   # type: ignore[arg-type]
                continue
            lit = [b for b in block if b[1] is not None and not b[2]]
            dens = sum(DENS.get(b[0], 0.6) for b in lit) / 4.0
            if not lit or dens < 0.12:
                row.append((" ", None, False))
                continue
            col = tuple(round(sum(b[1][i] for b in lit) / len(lit)) for i in range(3))
            row.append((RAMP[min(9, int(dens * 9.99))], col, False))   # type: ignore[arg-type]
        out.append(row)
    return out


def _fg(rgb: Color, mode: str) -> str:
    if mode == "256":
        r, g, b = (round(v / 255 * 5) for v in rgb)
        return f"\033[38;5;{16 + 36 * r + 6 * g + b}m"
    return f"\033[38;2;{rgb[0]};{rgb[1]};{rgb[2]}m"


def color_mode(env=None) -> str:
    env = os.environ if env is None else env
    if os.name != "nt" or env.get("WT_SESSION") or env.get("COLORTERM", "").lower() in ("truecolor", "24bit"):
        return "truecolor"
    return "256"


def pick_scale(cols: int, rows: int, art_w: int = 100, art_h: int = 50) -> Optional[str]:
    """'full', 'half', or None when even the half-size logo does not fit."""
    if cols >= art_w and rows >= art_h + 4:
        return "full"
    if cols >= art_w // 2 and rows >= art_h // 2 + 4:
        return "half"
    return None


def render(color: bool = True, scale: Optional[str] = None, art: Optional[List[str]] = None,
           mode: Optional[str] = None, term_size: Optional[Tuple[int, int]] = None) -> List[str]:
    """Logo as a list of lines. scale: 'full' | 'half' | None (= fit the terminal; [] if nothing fits)."""
    art = load_art() if art is None else art
    if not art:
        return []
    if scale is None:
        cols, rows = term_size or tuple(shutil.get_terminal_size((120, 30)))
        scale = pick_scale(cols, rows, len(art[0]), len(art))
        if scale is None:
            return []
    grid = cells(art, stars=color, fill_land=color and FILL_LAND_BLANKS)
    if scale == "half":
        grid = _half(grid)
    mode = mode or color_mode()
    lines: List[str] = []
    for row in grid:
        if not color:
            lines.append("".join(ch for ch, _f, _l in row).rstrip())
            continue
        parts, cur = [], None
        for ch, fg, _land in row:
            if fg is None:
                if cur is not None:
                    parts.append(RESET)
                    cur = None
                parts.append(ch)
                continue
            if fg != cur:
                parts.append(_fg(fg, mode))
                cur = fg
            parts.append(ch)
        if cur is not None:
            parts.append(RESET)
        lines.append("".join(parts))
    return lines


if __name__ == "__main__":
    import sys
    if os.name == "nt":
        os.system("")
    print("\n".join(render(color=sys.stdout.isatty() and not os.environ.get("NO_COLOR"))))
