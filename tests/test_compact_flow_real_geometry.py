"""Synthetic reproductions of three real-figure stops. Geometry is abstract; text is placeholder only."""
import hashlib

import pymupdf
import pytest

from test_native_flow_binding import circle_signal_renderer  # noqa: F401  (fixture)

FS = 2.9          # source body font size; publication layout is 8 pt, so the scale is about 2.4-2.8
BOX_W = 17.08     # source box width (pt)
MM80 = 80 / 25.4 * 72


def _box(page, x0, y0, x1, y1, label, size):
    page.draw_rect((x0, y0, x1, y1), color=(0, 0, 0), fill=(1, 1, 1), width=.5)
    w = pymupdf.get_text_length(label, fontname="china-s", fontsize=size)
    page.insert_text(((x0 + x1) / 2 - w / 2, (y0 + y1) / 2 + size * .35), label,
                     fontname="china-s", fontsize=size)


def _arrow(page, x0, x1, y):
    page.draw_line((x0, y), (x1 - 1.2, y), width=.5)
    page.draw_polyline([(x1 - 1.2, y - .6), (x1, y), (x1 - 1.2, y + .6), (x1 - 1.2, y - .6)],
                       color=None, fill=(0, 0, 0))


def make_scaled_signal_pdf(path, *, shift=0., lead_len=17.1, out_len=14.35, in_caption=None,
                           in_overlap=None, out_caption=None, internal_caption=None, cap_size=FS,
                           body_size=FS, cap_gap=1.2, wide="信号模块A1", signal_link=True, ring_r=.37):
    """Boxes P and Q in a row, R under Q. Dashed hollow-triangle link with a hollow circle R -> Q.
    External lead into P and out of Q. Q is `shift` pt left of R. Optional free captions above leads.
    in_overlap: caption text box right edge = P left edge + in_overlap (None: centred over the lead)."""
    with pymupdf.open() as doc:
        page = doc.new_page(width=120, height=60)
        p0, y = 18.71, 23.38
        qx = 46.05 - shift
        _box(page, p0, 18.76, p0 + BOX_W, 28.0, "模块1", body_size)
        _box(page, qx, 18.76, qx + BOX_W, 28.0, wide, body_size)
        _arrow(page, p0 - lead_len, p0, y)
        _arrow(page, p0 + BOX_W, qx, y)
        _arrow(page, qx + BOX_W, qx + BOX_W + out_len, y)
        if signal_link:
            _box(page, 46.05, 37.23, 46.05 + BOX_W, 46.46, wide, body_size)
            cx = 46.05 + BOX_W / 2
            page.draw_circle((cx, 37.23), ring_r, width=.5)
            page.draw_line((cx, 37.23 - ring_r), (cx, 28.99), dashes="[5.2552 3.7537] 0", width=.5)
            page.draw_polyline([(cx - .5, 29.0), (cx, 28.0), (cx + .5, 29.0), (cx - .5, 29.0)],
                               color=(0, 0, 0), width=.5)

        def caption(label, *, centre=None, right=None):
            w = pymupdf.get_text_length(label, fontname="china-s", fontsize=cap_size)
            x = right - w if right is not None else centre - w / 2
            page.insert_text((x, y - cap_gap - cap_size * .22), label, fontname="china-s", fontsize=cap_size)
        if in_caption:
            caption(in_caption, **({"right": p0 + in_overlap} if in_overlap is not None
                                   else {"centre": p0 - lead_len * .53}))
        if out_caption:
            caption(out_caption, centre=qx + BOX_W + out_len * .63)
        if internal_caption:
            caption(internal_caption, centre=(p0 + BOX_W + qx) / 2)
        doc.save(path)


def bind_scaled(tmp_path, **options):
    from prepare_route_specs import native_spec

    root = tmp_path / "source"
    root.mkdir(exist_ok=True)
    source = root / "source.pdf"
    make_scaled_signal_pdf(source, **options)
    spec = native_spec({"path": "source.pdf", "page": 1, "previewCrop": None,
                        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "role": "source"},
                       root, "flowchart-80mm-8pt", preserve_skeleton=options.pop("signal_link", True))
    spec.update(id="synthetic", synthetic=True)
    spec["policy"].update(strict_route="flowchart-80mm-8pt", column="single", targetWidthMm=80, maxWidthMm=80)
    return spec


def render_ok(tmp_path, renderer, spec):
    import json

    from figure_physical_gate import audit

    pdf, result = renderer(spec)
    spec_path = tmp_path / "figure.spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    checked = audit(pdf, result, 80, spec_path=spec_path)
    assert checked["ok"], checked
    return pdf, result


# (a) Port rounding is a source-coordinate budget; the layout multiplies it by the scale (about 2.4).
@pytest.mark.parametrize("shift", [0, .0012, .0016])
def test_a_source_rounding_scales_with_layout(tmp_path, circle_signal_renderer, shift):
    spec = bind_scaled(tmp_path, shift=shift)
    pdf, _ = render_ok(tmp_path, circle_signal_renderer, spec)
    with pymupdf.open(pdf) as document:
        shaft, = [d for d in document[0].get_drawings() if d["dashes"] not in (None, "[] 0")]
        _, start, end = shaft["items"][0]
        assert start.x == pytest.approx(end.x, abs=.0001)


@pytest.mark.parametrize("shift", [.0025, .05])
def test_a_true_misalignment_still_stops(tmp_path, circle_signal_renderer, shift):
    from journal_pdf.common import FigureError

    spec = bind_scaled(tmp_path, shift=shift)
    with pytest.raises(FigureError) as error:
        circle_signal_renderer(spec)
    assert error.value.code == "compact-flow-link-layout-unverified"


# (b) Free captions: ownership by text centre outside every box, tiny overlap tolerated.
FIG3_LIKE = dict(lead_len=8.96, cap_size=2.0, body_size=2.38, cap_gap=.86, in_caption="信号A输入")


@pytest.mark.parametrize("overlap", [-.3, 0.0, .04])
def test_b_caption_with_tiny_box_overlap_is_kept(tmp_path, overlap):
    spec = bind_scaled(tmp_path, in_overlap=overlap, **FIG3_LIKE)
    captions = [c for link in spec["compact_links"] for c in link.get("captions", [])]
    assert [c["text"] for c in captions] == ["信号A输入"]


@pytest.mark.parametrize("overlap", [1.0, 3.0])
def test_b_large_overlap_still_stops(tmp_path, overlap):
    with pytest.raises(ValueError, match=r"^flow-text-owner-ambiguous:p1-text-\d+-\d+$"):
        bind_scaled(tmp_path, in_overlap=overlap, **FIG3_LIKE)


def test_b_caption_over_internal_connector_stops_with_clear_reason(tmp_path):
    with pytest.raises(ValueError, match=r"^flow-caption-no-external-lead:p1-text-\d+-\d+$"):
        bind_scaled(tmp_path, internal_caption="信号B")


def test_b_caption_without_circle_signal_route_stops_with_clear_reason(tmp_path):
    from journal_pdf.ingest_native import pdf_pages
    from native_flow_binding import flow_spec

    source = tmp_path / "plain.pdf"
    make_scaled_signal_pdf(source, signal_link=False, in_caption="信号A输入", out_caption="信号B输出")
    with pytest.raises(ValueError, match=r"^flow-caption-route-unsupported:p1-text-\d+-\d+$"):
        flow_spec(pdf_pages(source, None, write_preview=False)[0])


# (c) External lead keeps its source length in the layout while the caption grows to publication size.
@pytest.mark.parametrize("captions", [
    dict(in_caption="信号A输入", out_caption="信号B输出"),
    dict(in_caption="信号A输入"),
    dict(in_caption="信号A", out_caption="信号B"),
])
def test_c_short_external_lead_fits_caption(tmp_path, circle_signal_renderer, captions):
    spec = bind_scaled(tmp_path, **captions)
    pdf, result = render_ok(tmp_path, circle_signal_renderer, spec)
    with pymupdf.open(pdf) as document:
        page = document[0]
        assert page.rect.width <= MM80 + .01
        assert set(captions.values()) <= set(page.get_text().split())
        for x0, y0, x1, y1, *_ in page.get_text("words"):
            assert 0 <= x0 and x1 <= page.rect.width and 0 <= y0 and y1 <= page.rect.height


def test_c_long_enough_lead_control(tmp_path, circle_signal_renderer):
    spec = bind_scaled(tmp_path, in_caption="信号A输入", lead_len=40)
    render_ok(tmp_path, circle_signal_renderer, spec)
