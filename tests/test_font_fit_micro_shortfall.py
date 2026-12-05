"""Synthetic: a base font a hair below 8 pt caused only by the final fit-to-width scale. Placeholder text only."""
import pytest

from test_compact_flow_real_geometry import bind_scaled, circle_signal_renderer, render_ok  # noqa: F401

FLOOR_WARNING = "base_font_below_8_requires_review"
NOTE = "base_font_fit_to_width_micro_shortfall"


def render_with_lead(tmp_path, renderer, lead_len, **options):
    spec = bind_scaled(tmp_path, lead_len=lead_len, wide="信号模块A1", **options)
    return spec, renderer(spec)


def _codes(result):
    return [w["code"] for w in result["warnings"]]


def _base(result):
    return result["layout"]["font_size_pt"] if "font_size_pt" in result.get("layout", {}) else None


@pytest.mark.parametrize("lead_len", [131.05, 131.1])
def test_micro_shortfall_from_fit_to_width_passes_with_note(tmp_path, circle_signal_renderer, lead_len):
    spec = bind_scaled(tmp_path, lead_len=lead_len, wide="信号模块A1")
    pdf, result = render_ok(tmp_path, circle_signal_renderer, spec)
    codes = _codes(result)
    assert FLOOR_WARNING not in codes
    note, = [w for w in result["warnings"] if w["code"] == NOTE]
    assert 7.99 <= note["actual_base_font_size_pt"] < 8
    assert 0 < note["shortfall_pt"] <= .01
    assert result["status"] == "candidate-rendered"
    assert result["overall_checks_passed"] is True


@pytest.mark.parametrize("lead_len", [131.2, 131.3, 140.0])
def test_larger_shortfall_still_needs_review(tmp_path, circle_signal_renderer, lead_len):
    spec, (pdf, result) = render_with_lead(tmp_path, circle_signal_renderer, lead_len)
    codes = _codes(result)
    assert FLOOR_WARNING in codes
    assert NOTE not in codes
    assert result["status"] == "candidate-editorial-review"
    assert result["overall_checks_passed"] is False


def test_fits_without_shrinking_has_neither_warning_nor_note(tmp_path, circle_signal_renderer):
    spec, (pdf, result) = render_with_lead(tmp_path, circle_signal_renderer, 60)
    assert FLOOR_WARNING not in _codes(result) and NOTE not in _codes(result)


def test_explicit_small_design_size_is_not_a_fit_shortfall(tmp_path, circle_signal_renderer):
    spec = bind_scaled(tmp_path, lead_len=60, wide="信号模块A1")
    spec["policy"]["design_font_size_pt"] = 7.995
    pdf, result = circle_signal_renderer(spec)
    assert FLOOR_WARNING in _codes(result)
    assert NOTE not in _codes(result)
