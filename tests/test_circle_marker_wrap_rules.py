"""Synthetic rules: hollow circle marker is published at 1.4 pt; Chinese labels never leave one character on line 1."""
import pymupdf
import pytest

from test_compact_flow_real_geometry import bind_scaled, circle_signal_renderer, render_ok  # noqa: F401


# Hollow circle junction marker is published at radius 1.4 pt, white fill, visible stroke.
def _circle_drawings(pdf):
    with pymupdf.open(pdf) as document:
        return [d for d in document[0].get_drawings()
                if d["type"] == "fs" and any(item[0] == "c" for item in d["items"])]


def test_circle_marker_is_published_hollow_at_1_4_pt(tmp_path, circle_signal_renderer):
    spec = bind_scaled(tmp_path)
    pdf, _ = render_ok(tmp_path, circle_signal_renderer, spec)
    marker, = _circle_drawings(pdf)
    assert marker["rect"].width == pytest.approx(2.8, abs=.02)
    assert marker["rect"].height == pytest.approx(2.8, abs=.02)
    assert tuple(marker["fill"]) == (1, 1, 1)
    assert tuple(marker["color"]) == (0, 0, 0)
    assert marker["width"] >= .5 - 1e-6
    assert marker["rect"].width / 2 - marker["width"] / 2 >= .9


@pytest.mark.parametrize("ring_r", [.26, .37, 1.0])
def test_circle_marker_radius_is_publication_rule_not_source_radius(tmp_path, circle_signal_renderer, ring_r):
    spec = bind_scaled(tmp_path, ring_r=ring_r)
    pdf, _ = render_ok(tmp_path, circle_signal_renderer, spec)
    marker, = _circle_drawings(pdf)
    assert marker["rect"].width == pytest.approx(2.8, abs=.02)
    centre = pymupdf.Point((marker["rect"].x0 + marker["rect"].x1) / 2, (marker["rect"].y0 + marker["rect"].y1) / 2)
    with pymupdf.open(pdf) as document:
        shaft, = [d for d in document[0].get_drawings() if d["dashes"] not in (None, "[] 0")]
        _, start, end = shaft["items"][0]
        # the dashed shaft touches the rim and keeps one full dash period plus half a dash before the arrow
        assert min(abs(start - centre), abs(end - centre)) == pytest.approx(1.4, abs=.02)
        assert abs(end - start) >= 5.25 + 3.75 + 5.25 / 2 - .01


# A Chinese label never wraps with a single character on its first line.
@pytest.mark.parametrize("text", ["模块电路", "采样电路", "稳压电路"])
def test_wrap_measured_never_leaves_single_character_first_line(text):
    from journal_pdf.common import FigureError
    from journal_pdf.chinese_wrap import wrap_measured

    for width in (16, 17, 20, 23, 24, 25, 31):
        try:
            lines = wrap_measured(text, width, lambda s: 8 * len(s)).split("\n")
        except FigureError as error:
            assert error.code == "label_word_too_wide"
            continue
        assert len(lines) == 1 or len(lines[0]) >= 2, (width, lines)
        assert "".join(lines) == text


def test_compact_flow_label_first_line_has_two_characters(tmp_path, circle_signal_renderer):
    spec = bind_scaled(tmp_path, wide="模块电路")
    pdf, _ = render_ok(tmp_path, circle_signal_renderer, spec)
    with pymupdf.open(pdf) as document:
        lines = [line.strip() for line in document[0].get_text().splitlines()]
    assert "模" not in lines
    assert "模块" in lines or "模块电路" in lines
