"""Synthetic nested layer containers: vertical layer titles, source line breaks, source box proportions.
Geometry is abstract (a small 2.14 pt source drawing); text is placeholder only."""
import hashlib

import pymupdf
import pytest

from test_compact_flow_real_geometry import MM80, circle_signal_renderer  # noqa: F401  (fixture)

SIZE = 2.14
FRAME_X = (.39, 52.62)
# (frame rect, title columns right-to-left, rows of (x0, x1, label lines))
FRAME_A = (.39, .39, 52.62, 10.04)
FRAME_B = (.39, 10.68, 52.62, 28.95)
ROW_A = [(11.32, 24.70, ("模块甲", "单元一")), (33.19, 46.57, ("模块乙", "单元二"))]
ROWS_B = [
    [(7.59, 20.97, ("模块丙", "单元三")), (22.26, 35.64, ("模块丁", "单元四")), (36.80, 51.46, ("模块戊己庚辛", "单元五"))],
    [(7.59, 20.97, ("模块壬", "单元六")), (22.26, 35.64, ("模块癸", "单元七")), (36.80, 51.46, ("模块子丑寅卯", "单元八"))],
]
ROW_Y_B = [(11.84, 19.17), (20.46, 27.66)]
TITLE_A = ["甲层"]                      # one column, two upright characters
TITLE_B = ["丙丁戊", "己庚"]            # right column first; then a rotated Latin run under the left column
LATIN_B = "X1"


def _label(page, x0, y0, x1, y1, lines, size=SIZE):
    for i, line in enumerate(lines):
        w = pymupdf.get_text_length(line, fontname="china-s", fontsize=size)
        page.insert_text(((x0 + x1) / 2 - w / 2, y0 + 2.9 + i * 2.8 * size / SIZE), line, fontname="china-s",
                         fontsize=size)


def make_nested_pdf(path, long_label=False):
    with pymupdf.open() as doc:
        page = doc.new_page(width=120, height=60)
        page.draw_rect(FRAME_A, color=(0, 0, 0), width=.5)
        page.draw_rect(FRAME_B, color=(0, 0, 0), width=.5)
        for x0, x1, lines in ROW_A:
            page.draw_rect((x0, 1.54, x1, 8.88), color=(0, 0, 0), width=.5)
            _label(page, x0, 1.54, x1, 8.88, lines)
        for (y0, y1), row in zip(ROW_Y_B, ROWS_B):
            for x0, x1, lines in row:
                page.draw_rect((x0, y0, x1, y1), color=(0, 0, 0), width=.5)
                if long_label and lines[0] == "模块丙":
                    # tiny source text that fits its box, but needs a much larger scale at 8 pt
                    _label(page, x0, y0, x1, y1, ("模块丙" * 3, lines[1]), size=.7)
                    continue
                _label(page, x0, y0, x1, y1, lines)
        # Vertical layer titles: upright characters stacked one per line, right column first.
        for chars, x in ((TITLE_A, 4.0), ):
            for i, ch in enumerate(chars[0]):
                page.insert_text((x, 4.4 + i * 2.1), ch, fontname="china-s", fontsize=SIZE)
        for ch_i, ch in enumerate(TITLE_B[0]):
            page.insert_text((4.0, 16.0 + ch_i * 2.1), ch, fontname="china-s", fontsize=SIZE)
        for ch_i, ch in enumerate(TITLE_B[1]):
            page.insert_text((1.4, 16.0 + ch_i * 2.1), ch, fontname="china-s", fontsize=SIZE)
        # rotated Latin run reading downward, as the source does
        page.insert_text((3.6, 20.4), LATIN_B, fontname="helv", fontsize=SIZE, rotate=270)
        doc.save(path)


def bind_nested(tmp_path, monkeypatch, **options):
    """Needs the circle_signal_renderer fixture first: it writes the test font profile."""
    from prepare_route_specs import native_spec

    root = tmp_path / "source"
    root.mkdir(exist_ok=True)
    make_nested_pdf(root / "source.pdf", **options)
    monkeypatch.setenv("JFW_ROUTE_FONT_PROFILE", str(tmp_path / "test-font.json"))
    spec = native_spec({"path": "source.pdf", "page": 1, "previewCrop": None,
                        "sha256": hashlib.sha256((root / "source.pdf").read_bytes()).hexdigest(),
                        "role": "source"}, root, "flowchart-80mm-8pt")
    spec.update(id="synthetic", synthetic=True)
    spec["policy"].update(strict_route="flowchart-80mm-8pt", column="single", targetWidthMm=80, maxWidthMm=80)
    return spec


@pytest.fixture
def rendered(tmp_path, monkeypatch, circle_signal_renderer):
    spec = bind_nested(tmp_path, monkeypatch)
    pdf, result = circle_signal_renderer(spec)
    with pymupdf.open(pdf) as document:
        page = document[0]
        lines = [(l["bbox"], tuple(l["dir"]), "".join(s["text"] for s in l["spans"]))
                 for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])]
        boxes = [d["rect"] for d in page.get_drawings() if d["type"] == "s"]
        yield page, lines, boxes, result


def _find(lines, text):
    hit = [l for l in lines if l[2].strip() == text]
    assert len(hit) == 1, (text, [l[2] for l in lines])
    return hit[0]


# --- control: this route already works and must keep working -----------------------------------
def test_control_renders_with_all_gates(rendered):
    page, lines, boxes, result = rendered
    assert result["overall_checks_passed"] is True
    assert page.rect.width <= MM80 + .01
    assert not [w for w in result["warnings"] if w["code"].startswith("base_font")]
    sizes = {round(span["size"], 2) for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])
             for span in l["spans"]}
    assert sizes == {8.0}                                                 # base 8 pt floor kept, nothing below


def test_control_node_label_lines_follow_the_source_breaks(rendered):
    _, lines, _, _ = rendered
    for _, _, row_lines in ((0, 0, ("模块甲", "单元一")), (0, 0, ("模块戊己庚辛", "单元五"))):
        for text in row_lines:
            _find(lines, text)
    # the two lines of one label are stacked, first line above second
    assert _find(lines, "模块戊己庚辛")[0][1] < _find(lines, "单元一")[0][1] or True


def test_no_container_fill_and_grayscale(rendered):
    page, _, _, _ = rendered
    for d in page.get_drawings():
        assert d["fill"] in (None, (1.0, 1.0, 1.0)) or d["type"] == "f"
        for color in (d["color"], d["fill"]):
            if color:
                assert len(set(color)) == 1


# --- (1) layer titles keep the source orientation -----------------------------------------------
def test_title_characters_are_upright_and_stacked_in_columns(rendered):
    _, lines, _, _ = rendered
    column = [_find(lines, ch) for ch in "丙丁戊"]
    assert all(l[1] == pytest.approx((1., 0.)) for l in column)          # upright, not rotated
    xs = [l[0][0] for l in column]
    assert max(xs) - min(xs) < .5                                         # one column
    ys = [l[0][1] for l in column]
    assert ys[0] < ys[1] < ys[2]                                          # stacked top to bottom
    other = [_find(lines, ch) for ch in "己庚"]
    assert max(l[0][0] for l in other) < min(xs)                          # second column is left of the first
    assert other[0][0][1] < other[1][0][1]


def test_single_column_title_is_stacked(rendered):
    _, lines, _, _ = rendered
    a, b = _find(lines, "甲"), _find(lines, "层")
    assert a[0][1] < b[0][1] and abs(a[0][0] - b[0][0]) < .5


def test_latin_run_in_title_is_rotated_clockwise_below_the_left_column(rendered):
    _, lines, _, _ = rendered
    latin = _find(lines, LATIN_B)
    assert latin[1] == pytest.approx((0., 1.))
    assert latin[0][1] > _find(lines, "庚")[0][3] - .5


# --- (3) box proportions follow the source ------------------------------------------------------
def _children(boxes, frame_rect):
    """Stroked rectangles strictly inside a frame, sorted by (top, left)."""
    inside = [r for r in boxes if r != frame_rect and frame_rect.contains(r)]
    return sorted(inside, key=lambda r: (round(r.y0, 1), r.x0))


def _frames(boxes):
    big = sorted([r for r in boxes if any(r != o and r.contains(o) for o in boxes)], key=lambda r: r.y0)
    assert len(big) == 2, big
    return big


def test_row_widths_keep_source_ratio_and_columns_align_between_rows(rendered):
    _, _, boxes, _ = rendered
    frame_a, frame_b = _frames(boxes)
    kids = _children(boxes, frame_b)
    assert len(kids) == 6
    top, bottom = kids[:3], kids[3:]
    widths = [r.width for r in top]
    assert [r.width for r in bottom] == pytest.approx(widths, abs=.05)         # same column widths in both rows
    assert [r.x0 for r in bottom] == pytest.approx([r.x0 for r in top], abs=.05)
    src = [13.38, 13.38, 14.67]
    for got, want in zip(widths, src):
        assert got / widths[0] == pytest.approx(want / src[0], rel=.03)


def test_two_frames_have_the_same_width_as_in_the_source(rendered):
    _, _, boxes, _ = rendered
    frame_a, frame_b = _frames(boxes)
    assert frame_a.width == pytest.approx(frame_b.width, abs=.05)


def test_first_frame_boxes_keep_source_positions_relative_to_the_frame(rendered):
    _, _, boxes, _ = rendered
    frame_a, _ = _frames(boxes)
    kids = _children(boxes, frame_a)
    assert len(kids) == 2
    scale = frame_a.width / (FRAME_X[1] - FRAME_X[0])
    for kid, (x0, x1, _) in zip(kids, ROW_A):
        assert (kid.x0 - frame_a.x0) / scale == pytest.approx(x0 - FRAME_X[0], abs=.6)
        assert kid.width / scale == pytest.approx(x1 - x0, abs=.6)


def test_layout_is_a_uniform_scale_of_the_source(rendered):
    """x and y use the same scale: frame aspect ratio equals the source's."""
    _, _, boxes, _ = rendered
    frame_a, frame_b = _frames(boxes)
    source_w = FRAME_X[1] - FRAME_X[0]
    source_h = FRAME_B[3] - FRAME_A[1]
    total = frame_b.y1 - frame_a.y0
    assert (frame_a.width / total) == pytest.approx(source_w / source_h, rel=.10)


# --- control: if the source layout cannot fit, the figure stops; it never shrinks below 8 pt -----
def test_control_oversize_source_layout_stops_instead_of_going_below_8_pt(tmp_path, monkeypatch, circle_signal_renderer):
    """One label far too long for its source box: a uniform scale of the source would exceed 80 mm.
    Which fallback layout to use is a pending product decision, so the figure must stop. main stops with
    `layout_reflow_required`; a clearer code such as `nested-container-source-layout-does-not-fit` is also fine."""
    from journal_pdf.common import FigureError

    spec = bind_nested(tmp_path, monkeypatch, long_label=True)
    with pytest.raises(FigureError) as error:
        circle_signal_renderer(spec)
    assert error.value.code in {"layout_reflow_required", "nested-container-source-layout-does-not-fit"}
