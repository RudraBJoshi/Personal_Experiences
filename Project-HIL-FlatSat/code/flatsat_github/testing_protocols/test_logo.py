"""Tests for the TERMINUS logo (core/logo.py, terminus_logo.txt). No terminal needed."""
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from core import logo

ANSI = re.compile(r"\033\[[0-9;]*m")


@pytest.fixture(scope="module")
def art():
    a = logo.load_art()
    assert a, "terminus_logo.txt missing"
    return a


def test_art_file_shape_and_alphabet(art):
    assert len(art) == 50 and {len(ln) for ln in art} == {100}
    assert set("".join(art)) <= set(".@%#*+:-= ")


def test_missing_file_gives_empty_logo(tmp_path):
    assert logo.load_art(str(tmp_path / "nope.txt")) == []
    assert logo.render(art=[]) == []


def test_plain_render_is_the_art_without_dots_or_stars(art):
    out = logo.render(color=False, scale="full", art=art)
    assert len(out) == 50 and not any("\033" in ln for ln in out)
    for got, want in zip(out, art):
        assert got == want.replace(".", " ").rstrip()


def test_color_render_keeps_every_art_character(art):
    out = logo.render(color=True, scale="full", art=art, mode="truecolor")
    assert len(out) == 50 and all("\033[38;2;" in ln for ln in out if ln.strip())
    for got, want in zip(out, art):
        vis = ANSI.sub("", got)
        assert len(vis) == len(want)
        for g, w in zip(vis, want):
            if w not in ". ":
                assert g == w                      # art cells are never changed
            else:
                assert g in " .+"                  # empty space is blank or a star only


def test_regions_get_their_colors(art):
    h, w = len(art), len(art[0])
    earth = logo.cell_color("@", 47, 50, w, h)
    assert earth[2] > earth[0] and earth[2] > 60 or earth[1] > earth[0]           # blue or green, never warm
    wing = logo.cell_color("@", 14, 20, w, h)
    assert wing[0] > wing[2] + 80                                                  # gold: red far above blue
    body = logo.cell_color("@", 24, 50, w, h)
    assert min(body) > 200 and max(body) - min(body) < 40                          # near-white silver
    rim_row = int(logo.horizon_row(50, w, h)) + 1
    rim = logo.cell_color("@", rim_row, 50, w, h)
    assert rim[2] > rim[0] + 80 and rim[1] > rim[0] + 60                           # cyan
    assert logo.region(rim_row, 50, w, h) == "rim" and logo.region(47, 50, w, h) == "earth"


def test_brightness_follows_density(art):
    h, w = len(art), len(art[0])
    dim = logo.cell_color("-", 14, 20, w, h)
    bright = logo.cell_color("@", 14, 20, w, h)
    assert sum(bright) > sum(dim)


def _components(mask, keep):
    """4-connected components of the True cells of mask restricted to columns where keep(c) holds."""
    seen, comps = set(), []
    for r in range(len(mask)):
        for c in range(len(mask[0])):
            if mask[r][c] and keep(c) and (r, c) not in seen:
                stack, comp = [(r, c)], []
                seen.add((r, c))
                while stack:
                    y, x = stack.pop()
                    comp.append((y, x))
                    for yy, xx in ((y + 1, x), (y - 1, x), (y, x + 1), (y, x - 1)):
                        if 0 <= yy < len(mask) and 0 <= xx < len(mask[0]) and mask[yy][xx] and keep(xx) \
                                and (yy, xx) not in seen:
                            seen.add((yy, xx))
                            stack.append((yy, xx))
                comps.append(comp)
    return comps


def test_land_is_the_dead_space_under_the_satellite(art):
    """The sparse, nearly empty region inside the Earth disc under the satellite is Africa."""
    land = logo.land_mask(art)
    rows = range(34, 38)
    sparse = [(r, c) for r in rows for c in range(36, 48) if art[r][c] in ". :-=+"]
    assert len(sparse) > 30
    assert sum(land[r][c] for r, c in sparse) / len(sparse) > 0.85
    assert not any(land[r][c] for r in range(0, 34) for c in range(100))              # nothing above the limb
    assert not any(land[r][c] for r in range(46, 50) for c in range(100))             # deep ocean stays ocean
    assert not land[48][50] and not land[44][10]


def test_land_is_one_connected_landmass(art):
    """No islands and no disjoint pieces: Africa, its gulf and the Red Sea / Arabia side are one piece."""
    land = logo.land_mask(art)
    comps = _components(land, lambda c: True)
    assert len(comps) == 1, f"landmass is in {len(comps)} pieces: {sorted(len(x) for x in comps)}"
    assert len(comps[0]) >= 200
    assert sum(land[r][c] for r in range(50) for c in range(80, 100)) >= 20     # Arabian side is part of it
    assert sum(land[r][c] for r in range(50) for c in range(0, 20)) == 0                 # nothing far to the west


def test_gulf_inside_africa_is_filled(art):
    """The dark gap between Africa's western and eastern lobes (rows 35-37, cols 52-62) is land, not a bay."""
    land = logo.land_mask(art)
    assert all(land[r][c] for r in (35, 36, 37) for c in range(52, 63))
    assert not any(land[r][c] for r in range(42, 50) for c in range(0, 60))             # deep ocean still ocean


def test_unconnected_mask_is_available_and_has_more_pieces(art):
    raw = logo.land_mask(art, connect=False)
    assert len(_components(raw, lambda c: True)) >= 2
    assert sum(map(sum, logo.land_mask(art))) > sum(map(sum, raw))


def test_connect_bridges_pieces_and_drops_specks():
    rows, width = 12, 30
    disc = [[True] * width for _ in range(rows)]
    land = [[False] * width for _ in range(rows)]
    for r in range(2, 6):
        for c in range(2, 10):
            land[r][c] = True                       # main block
    for r in range(8, 10):
        for c in range(20, 26):
            land[r][c] = True                       # separate piece, far away
    land[0][29] = True                              # a speck
    out = logo._connect(land, disc)
    assert len(logo._components(out)) == 1
    assert not out[0][29]                           # speck dropped
    assert logo._connect([[False] * 5 for _ in range(3)], [[True] * 5 for _ in range(3)]) == [[False] * 5] * 3


def test_land_characters_are_colored_and_ocean_is_blue(art):
    grid = logo.cells(art)
    land = logo.land_mask(art)
    n_land = n_ocean = 0
    for r in range(len(art)):
        for c in range(len(art[0])):
            ch, fg, is_land = grid[r][c]
            if logo.region(r, c, 100, 50) != "earth":
                continue
            assert is_land == land[r][c]
            if land[r][c]:
                n_land += 1
                assert fg is not None and fg[1] > fg[2] + 20 and fg[2] < max(fg[0], fg[1])   # brown / green, never blue
            elif fg is not None:
                n_ocean += 1
                assert fg[2] > fg[0]                                                          # blue
    assert n_land > 100 and n_ocean > 800


def test_land_colors_are_a_brown_to_green_gradient():
    ne = logo.land_color(34, 70, 100)            # north-east: brown
    sw = logo.land_color(38, 28, 100)            # south-west: green
    assert ne[0] > ne[1] > ne[2] and ne[0] - ne[1] > 30, ne
    assert sw[1] > sw[0] and sw[1] > sw[2], sw
    assert logo.land_color(36, 90, 100) == logo.BROWN                    # Arabian side stays brown
    # smooth: neighbouring cells never jump by more than a few units, and green grows to the south and west
    prev = logo.land_color(34, 70, 100)
    for r in range(34, 39):
        for c in range(70, 24, -1):
            cur = logo.land_color(r, c, 100)
            assert max(abs(a - b) for a, b in zip(cur, logo.land_color(r, c - 1, 100))) < 16
    assert logo.land_color(38, 40, 100)[1] - logo.land_color(38, 40, 100)[0] > \
           logo.land_color(34, 40, 100)[1] - logo.land_color(34, 40, 100)[0]
    assert logo.land_color(36, 28, 100)[1] - logo.land_color(36, 28, 100)[0] > \
           logo.land_color(36, 68, 100)[1] - logo.land_color(36, 68, 100)[0]


def test_there_is_no_background_highlight_anywhere(art):
    for scale in ("full", "half"):
        for mode in ("truecolor", "256"):
            out = "".join(logo.render(color=True, scale=scale, art=art, mode=mode))
            assert "\033[48" not in out and "\033[4" not in out.replace("\033[48", ""), (scale, mode)
    assert all(len(cell) == 3 and isinstance(cell[2], bool) for row in logo.cells(art) for cell in row)


def test_empty_cells_inside_the_land_are_filled_with_a_colored_dot(art):
    plain = logo.render(color=False, scale="full", art=art)           # plain output stays exactly the art
    assert all(g == w.replace(".", " ").rstrip() for g, w in zip(plain, art))
    grid = logo.cells(art)
    land = logo.land_mask(art)
    blanks = [(r, c) for r in range(50) for c in range(100)
              if land[r][c] and art[r][c] in ". " and logo.region(r, c, 100, 50) == "earth"]
    assert len(blanks) > 20
    for r, c in blanks:
        ch, fg, is_land = grid[r][c]
        assert ch == "." and fg is not None and is_land
    assert logo.FILL_LAND_BLANKS is True


def test_land_mask_is_deterministic_and_handles_empty_art():
    a = logo.land_mask(logo.load_art())
    assert a == logo.land_mask(logo.load_art())
    assert logo.land_mask([]) == []


def test_half_scale_fits_a_small_window(art):
    out = logo.render(color=False, scale="half", art=art)
    assert len(out) == 25 and max(len(ln) for ln in out) <= 50 and any(ln.strip() for ln in out)
    col = logo.render(color=True, scale="half", art=art, mode="truecolor")
    assert len(col) == 25
    assert all(ch in logo.RAMP + " .+" for ln in col for ch in ANSI.sub("", ln))


def test_scale_follows_terminal_size():
    assert logo.pick_scale(120, 55) == "full"
    assert logo.pick_scale(120, 30) == "half"
    assert logo.pick_scale(60, 30) == "half"
    assert logo.pick_scale(40, 30) is None and logo.pick_scale(120, 20) is None
    assert logo.render(term_size=(30, 10)) == []
    assert len(logo.render(color=False, term_size=(120, 60))) == 50
    assert len(logo.render(color=False, term_size=(120, 30))) == 25


def test_256_color_fallback_and_mode_choice(art):
    out = logo.render(color=True, scale="half", art=art, mode="256")
    joined = "".join(out)
    assert "\033[38;5;" in joined and "\033[38;2;" not in joined
    assert logo.color_mode({"WT_SESSION": "x"}) == "truecolor" or os.name != "nt"
    assert logo.color_mode({"COLORTERM": "truecolor"}) == "truecolor"


def test_render_is_deterministic(art):
    a = logo.render(color=True, scale="full", art=art, mode="truecolor")
    b = logo.render(color=True, scale="full", art=art, mode="truecolor")
    assert a == b


def test_runs_as_a_script():
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    r = subprocess.run([sys.executable, "-m", "core.logo"], cwd=root, capture_output=True, text=True, timeout=60)
    # no terminal attached, so it falls back to the half-size logo (25 rows)
    assert r.returncode == 0 and len(r.stdout.rstrip("\n").split("\n")) in (25, 50)
