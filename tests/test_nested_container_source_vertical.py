"""Synthetic: nested layer containers keep the source's vertical geometry; only x may be adjusted.

Confirmed rule: every vertical quantity equals the source value times s_font = 8 / source font size
(compared in em: output / 8 pt against source / source font size). Horizontal geometry is adjusted
only as far as the confirmed horizontal minimums require, and the figure still fits 80 mm.
Geometry is abstract (a small 2.14 pt source drawing). Text is placeholder only.
"""
import hashlib

import pymupdf
import pytest

from test_compact_flow_real_geometry import MM80, circle_signal_renderer  # noqa: F401  (fixture)

SIZE = 2.14                      # source font size; s_font = 8 / SIZE = 3.738
S_FONT = 8 / SIZE
EM_TOL = .05                     # tolerance, in em of the respective font size (0.4 pt at 8 pt)
# Source labels are centred in their boxes with the confirmed 3 pt ink gap between the two lines
# (about 1.29 em baseline pitch), as a real source is.
LINE_PITCH = 2.76                # source baseline pitch inside two-line labels
FIRST_BASELINE = 3.05            # source first baseline below the box top
TITLE_PITCH = 2.14               # source baseline pitch of upright stacked title characters (1 em)

# frame rects (centre lines of 0.5 pt strokes). Layer gaps 0.64 and 0.51 pt: below 3 pt even at s_font.
FRAMES = [(.39, .39, 52.62, 10.04), (.39, 10.68, 52.62, 28.95), (.39, 29.46, 52.62, 47.74)]
# row of boxes per frame: (y0, y1, [(x0, x1, label lines)]); right inset 1.16 pt (< 5.0 pt / s_font)
ROWS = [
    [(1.54, 8.88, [(11.32, 24.70, ("模块甲", "单元一")), (33.19, 46.57, ("模块乙", "单元二"))])],
    [(11.84, 19.17, [(7.59, 20.97, ("模块丙", "单元三")), (22.26, 35.64, ("模块丁", "单元四")),
                     (36.80, 51.46, ("模块戊", "单元五"))]),
     (20.46, 27.66, [(7.59, 20.97, ("模块壬", "单元六")), (22.26, 35.64, ("模块癸", "单元七")),
                     (36.80, 51.46, ("模块子", "单元八"))])],
    [(30.75, 38.09, [(7.59, 20.97, ("模块寅", "单元九")), (22.26, 35.64, ("模块卯", "单元十")),
                     (36.80, 51.46, ("模块辰", "单元甲"))]),
     (39.24, 46.58, [(7.59, 20.97, ("模块巳", "单元乙")), (22.26, 35.64, ("模块午", "单元丙")),
                     (36.80, 51.46, ("模块未", "单元丁"))])],
]
TITLES = ["甲层", "丙丁戊", "己庚辛"]     # upright characters stacked one per line, one column per frame


def make_pdf(path, *, wide_label=False, too_wide=False):
    with pymupdf.open() as doc:
        page = doc.new_page(width=120, height=60)
        for frame in FRAMES:
            page.draw_rect(frame, color=(0, 0, 0), width=.5)
        for frame_rows in ROWS:
            for y0, y1, boxes in frame_rows:
                for x0, x1, lines in boxes:
                    size = SIZE
                    if too_wide and lines[0] == "模块丙":
                        lines, size = ("模块丙乙甲丁戊己庚辛壬癸子丑", lines[1]), .7   # tiny in the source: 12 characters, 105 pt wide at 8 pt
                    if wide_label and lines[0] == "模块丁":
                        lines, size = ("模块丁乙甲丙", lines[1]), SIZE          # 6 characters: 57 pt box at 8 pt, 50 pt from s_font
                    page.draw_rect((x0, y0, x1, y1), color=(0, 0, 0), width=.5)
                    for i, line in enumerate(lines):
                        w = pymupdf.get_text_length(line, fontname="china-s", fontsize=size)
                        page.insert_text(((x0 + x1) / 2 - w / 2, y0 + FIRST_BASELINE + i * LINE_PITCH), line,
                                         fontname="china-s", fontsize=size)
        for (_, y0, _, _), title in zip(FRAMES, TITLES):
            for i, ch in enumerate(title):
                page.insert_text((3.6, y0 + 4.4 + i * TITLE_PITCH), ch, fontname="china-s", fontsize=SIZE)
        doc.save(path)


def bind(tmp_path, monkeypatch, **options):
    """Needs the circle_signal_renderer fixture first: it writes the test font profile."""
    from prepare_route_specs import native_spec

    root = tmp_path / "source"
    root.mkdir(exist_ok=True)
    make_pdf(root / "source.pdf", **options)
    monkeypatch.setenv("JFW_ROUTE_FONT_PROFILE", str(tmp_path / "test-font.json"))
    spec = native_spec({"path": "source.pdf", "page": 1, "previewCrop": None,
                        "sha256": hashlib.sha256((root / "source.pdf").read_bytes()).hexdigest(),
                        "role": "source"}, root, "flowchart-80mm-8pt")
    spec.update(id="synthetic", synthetic=True)
    spec["policy"].update(strict_route="flowchart-80mm-8pt", column="single", targetWidthMm=80, maxWidthMm=80)
    return spec


class Measured:
    """Stroked rectangles, text baselines and page size of one rendered figure."""

    def __init__(self, pdf):
        with pymupdf.open(pdf) as document:
            page = document[0]
            self.page = page.rect
            rects = sorted((pymupdf.Rect(d["rect"]) for d in page.get_drawings() if d["type"] == "s"),
                           key=lambda r: (round(r.y0, 1), r.x0))
            self.frames = sorted([r for r in rects if any(r != o and r.contains(o) for o in rects)],
                                 key=lambda r: r.y0)
            self.boxes = [[r for r in rects if r not in self.frames and f.contains(r)] for f in self.frames]
            self.spans = [(pymupdf.Point(s["origin"]), s["text"], s["size"])
                          for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])
                          for s in l["spans"]]
            self.sizes = {round(size, 2) for _, _, size in self.spans}

    def baselines(self, box):
        """Baselines (y, sorted) of the text whose origin lies inside `box`, one per label line."""
        ys = sorted({round(p.y, 2) for p, text, _ in self.spans
                     if box.x0 <= p.x <= box.x1 and box.y0 <= p.y <= box.y1})
        return ys


def source_em(value):
    return value / SIZE


def out_em(value):
    return value / 8


def src_boxes(frame_index):
    return [(y0, y1, x0, x1) for y0, y1, boxes in ROWS[frame_index] for x0, x1, _ in boxes]


@pytest.fixture
def rendered(tmp_path, monkeypatch, circle_signal_renderer):
    spec = bind(tmp_path, monkeypatch)
    pdf, result = circle_signal_renderer(spec)
    return Measured(pdf), result, spec


# --- control: gates that must keep holding ------------------------------------------------------------
def test_all_gates_still_hold(rendered):
    m, result, _ = rendered
    assert result["overall_checks_passed"] is True
    assert m.page.width <= MM80 + .01
    assert not [w for w in result["warnings"] if w["code"].startswith("base_font")]
    assert m.sizes == {8.0}                                     # 8 pt floor kept, nothing below
    assert len(m.frames) == 3 and [len(b) for b in m.boxes] == [2, 6, 6]


# --- vertical geometry equals the source in em --------------------------------------------------------
def test_frame_and_box_heights_equal_source_em(rendered):
    m, _, _ = rendered
    for frame, src in zip(m.frames, FRAMES):
        assert out_em(frame.height) == pytest.approx(source_em(src[3] - src[1]), abs=EM_TOL)
    for boxes, i in zip(m.boxes, range(3)):
        for rect, (y0, y1, _, _) in zip(sorted(boxes, key=lambda r: (round(r.y0, 1), r.x0)), src_boxes(i)):
            assert out_em(rect.height) == pytest.approx(source_em(y1 - y0), abs=EM_TOL)


def test_row_gaps_and_box_insets_inside_frames_equal_source_em(rendered):
    m, _, _ = rendered
    for i, (frame, boxes) in enumerate(zip(m.frames, m.boxes)):
        boxes = sorted(boxes, key=lambda r: (round(r.y0, 1), r.x0))
        src = src_boxes(i)
        src_frame = FRAMES[i]
        assert out_em(min(r.y0 for r in boxes) - frame.y0) == pytest.approx(
            source_em(min(s[0] for s in src) - src_frame[1]), abs=EM_TOL)
        assert out_em(frame.y1 - max(r.y1 for r in boxes)) == pytest.approx(
            source_em(src_frame[3] - max(s[1] for s in src)), abs=EM_TOL)
        rows = sorted({round(r.y0, 1) for r in boxes})
        if len(rows) == 2:
            first = next(r for r in boxes if round(r.y0, 1) == rows[0])
            second = next(r for r in boxes if round(r.y0, 1) == rows[1])
            assert out_em(second.y0 - first.y1) == pytest.approx(
                source_em(src[-1][0] - src[0][1]), abs=EM_TOL)


def test_layer_gaps_keep_the_source_value_without_the_3_pt_floor(rendered):
    """Source gaps are 0.64 and 0.51 pt (about 2.4 and 1.9 pt at 8 pt): the 3.0 pt sibling floor must not apply."""
    m, _, _ = rendered
    for (upper, lower), (s_upper, s_lower) in zip(zip(m.frames, m.frames[1:]), zip(FRAMES, FRAMES[1:])):
        gap = lower.y0 - upper.y1
        assert out_em(gap) == pytest.approx(source_em(s_lower[1] - s_upper[3]), abs=EM_TOL)
        assert gap < 3.0 - .2                                    # still below the horizontal sibling floor


def test_overall_figure_height_equals_source_em(rendered):
    m, _, _ = rendered
    span = max(r.y1 for r in m.frames) - min(r.y0 for r in m.frames)          # centre lines of the outer strokes
    source = FRAMES[-1][3] - FRAMES[0][1]
    assert out_em(span) == pytest.approx(source_em(source), abs=EM_TOL * 3)   # three layers: allow 3 tolerances
    assert out_em(m.page.height - 1.0) == pytest.approx(source_em(source), abs=EM_TOL * 3)   # + 0.5 stroke + 0.5 export padding


# --- text inside the boxes: baselines and line spacing ----------------------------------------------
def test_label_baselines_and_line_spacing_equal_source_em(rendered):
    m, _, _ = rendered
    for i, boxes in enumerate(m.boxes):
        boxes = sorted(boxes, key=lambda r: (round(r.y0, 1), r.x0))
        for rect, (y0, y1, _, _) in zip(boxes, src_boxes(i)):
            lines = m.baselines(rect)
            assert len(lines) == 2, (i, rect, lines)
            assert out_em(lines[1] - lines[0]) == pytest.approx(source_em(LINE_PITCH), abs=EM_TOL)
            assert out_em(lines[0] - rect.y0) == pytest.approx(source_em(FIRST_BASELINE), abs=EM_TOL)
            assert out_em(rect.y1 - lines[1]) == pytest.approx(
                source_em((y1 - y0) - FIRST_BASELINE - LINE_PITCH), abs=EM_TOL)


def test_layer_title_vertical_extent_equals_source_em(rendered):
    m, _, _ = rendered
    for frame, title, src in zip(m.frames, TITLES, FRAMES):
        inner = min(r.x0 for r in m.boxes[m.frames.index(frame)])
        chars = sorted((p.y for p, text, _ in m.spans if text.strip() in set(title)
                        and frame.x0 < p.x < inner and frame.y0 < p.y < frame.y1))
        assert len(chars) == len(title)
        assert out_em(chars[-1] - chars[0]) == pytest.approx(source_em((len(title) - 1) * TITLE_PITCH), abs=EM_TOL * 2)


# --- horizontal: only as far as the confirmed minimums require ------------------------------------------
def test_horizontal_adjustment_is_minimal_and_keeps_the_confirmed_minimums(rendered):
    m, _, _ = rendered
    source_w = FRAMES[0][2] - FRAMES[0][0]
    for frame, boxes in zip(m.frames, m.boxes):
        # net right padding (frame stroke inside edge to box stroke outside edge) stays >= 4.5 pt
        assert (frame.x1 - .25) - (max(r.x1 for r in boxes) + .25) >= 4.5 - .05
        # not wider than the source scaled by s_font plus the one shortfall (5.0 pt - 1.16 pt * s_font = 0.67 pt) plus 1 pt
        assert frame.width <= source_w * S_FONT + 5.0 - 1.16 * S_FONT + 1.0, frame.width
        assert frame.width >= source_w * S_FONT - 1.0                      # and never narrower than s_font
    widths = {round(f.width, 1) for f in m.frames}
    assert len(widths) == 1                                                # three frames stay equally wide


def test_text_width_floor_widens_only_horizontally(tmp_path, monkeypatch, circle_signal_renderer):
    """One label needs about 7 pt more width than s_font gives its box; the box and the frames widen, nothing vertical moves."""
    spec = bind(tmp_path, monkeypatch, wide_label=True)
    pdf, result = circle_signal_renderer(spec)
    m = Measured(pdf)
    assert result["overall_checks_passed"] is True and m.page.width <= MM80 + .01
    assert m.sizes == {8.0}
    for frame, src in zip(m.frames, FRAMES):
        assert out_em(frame.height) == pytest.approx(source_em(src[3] - src[1]), abs=EM_TOL)
    for upper, lower, s_upper, s_lower in zip(m.frames, m.frames[1:], FRAMES, FRAMES[1:]):
        assert out_em(lower.y0 - upper.y1) == pytest.approx(source_em(s_lower[1] - s_upper[3]), abs=EM_TOL)
    widest = max(r.width for boxes in m.boxes for r in boxes)
    source_box = 13.38 * S_FONT                                            # that box at s_font: 50.0 pt
    assert source_box + 5 <= widest <= source_box + 8                      # 6 characters + 2 * 4.5 pt need about 6 pt more


# --- control: a genuinely too-wide label still stops ---------------------------------------------------
def test_genuinely_too_wide_label_still_stops(tmp_path, monkeypatch, circle_signal_renderer):
    """Twelve characters at 8 pt need 96 pt + padding in one box; even with horizontal growth only, the finished
    figure is wider than 80 mm. It must stop, never shrink below 8 pt."""
    from journal_pdf.common import FigureError

    spec = bind(tmp_path, monkeypatch, too_wide=True)
    with pytest.raises(FigureError) as error:
        circle_signal_renderer(spec)
    assert error.value.code == "nested-container-source-layout-does-not-fit"


@pytest.mark.parametrize("tamper", ["box-y", "source-y", "x-map"])
def test_tampered_geometry_is_rejected(tmp_path, monkeypatch, circle_signal_renderer, tamper):
    from journal_pdf.common import FigureError

    spec = bind(tmp_path, monkeypatch)
    proof = spec["nested_source_layout"]
    box = next(node for node in spec["nodes"] if not node.get("container"))
    if tamper == "box-y":
        box["rect"][1] += 1
        box["rect"][3] += 1
    elif tamper == "source-y":
        source_rect = proof["layers"][0]["source_rects"][box["id"]]
        for axis in (1, 3):
            source_rect[axis] += 1 / proof["scale_y"]
            box["rect"][axis] += 1
    else:
        edge = next(edge for edge in proof["x_edges_pt"] if edge[1] == box["rect"][0])
        edge[1] += 1
        box["rect"][0] += 1

    with pytest.raises(FigureError) as error:
        circle_signal_renderer(spec)
    assert error.value.code == "nested-container-source-layout-does-not-fit"
    assert "nested_source_layout_evidence_invalid" in {
        issue["code"] for attempt in error.value.details["attempts"] for issue in attempt["issues"]
    }


def test_source_label_with_tight_line_spacing_still_stops(tmp_path, monkeypatch, circle_signal_renderer):
    from journal_pdf.common import FigureError

    monkeypatch.setitem(make_pdf.__globals__, "LINE_PITCH", 2.3)
    spec = bind(tmp_path, monkeypatch)
    with pytest.raises(FigureError) as error:
        circle_signal_renderer(spec)
    assert error.value.code == "nested-container-source-layout-does-not-fit"
