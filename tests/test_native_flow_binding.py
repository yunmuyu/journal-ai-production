from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from native_flow_binding import compact_flow_spec, flow_spec


@pytest.mark.parametrize("open_head", [False, True])
@pytest.mark.parametrize("quad_dash", [False, True])
def test_split_frame_and_alternative_arrowheads_bind_uniquely(open_head, quad_dash):
    def path(ident, paint, items, rect):
        return {"id":ident,"kind":"native-path","rect":rect,
                "geometry":{"type":paint,"items":items,"fill":[0,0,0] if paint=="f" else None,
                            "dashes":None if paint=="f" else "[] 0"}}

    rectangle = [10,10,40,30]
    corners = [[10,10],[40,10],[40,30],[10,30]]
    points = [[65,17],[70,20],[65,23]]
    head = [["l",a,b] for a,b in zip(points, points[1:] if open_head else points[1:]+points[:1])]
    objects = [
        path("a-fill","f",[["re",rectangle,1]],rectangle),
        path("a-stroke","s",[["l",a,b] for a,b in zip(corners,corners[1:]+corners[:1])],rectangle),
        path("b","s",[["re",[70,10,100,30],1]],[70,10,100,30]),
        {"id":"ta","kind":"native-text","rect":[15,14,35,24],"text":"Input"},
        {"id":"tb","kind":"native-text","rect":[75,14,95,24],"text":"Output"},
        path("shaft","s",[["l",[40,20],[70 if open_head else 65,20]]],[40,20,70,20]),
        path("head","s" if open_head else "f",head,[65,17,70,23]),
    ]
    page = {"id":"page-1","coordinate_unit":"pt","rotation":0,"counts":{"images":0},"objects":objects}
    if quad_dash:
        objects[2]["geometry"]["items"] = [["qu", [[100,30],[100,10],[70,30],[70,10]]]]
        objects[-2]["geometry"]["dashes"] = "[ 5.2552 3.7537 ] 0"
    spec = flow_spec(page)
    expected = {"id":"shaft","from":"a-fill","to":"b"}
    if quad_dash:
        expected["dash"] = [5.2552, 3.7537]
    assert spec["edges"] == [expected]
    objects.append({**objects[-1],"id":"other-head"})
    with pytest.raises(ValueError,match="flow-arrowhead-ambiguous"):
        flow_spec(page)


def test_parallel_stages_with_downward_outputs_are_not_reflowed_as_single_chain(tmp_path):
    import pymupdf
    from journal_pdf.ingest_native import pdf_pages

    with pymupdf.open() as document:
        page = document.new_page(width=300,height=140)
        for x in (10,110,210):
            for y in (10,90):
                page.draw_rect((x,y,x+50,y+25),color=(0,0,0),fill=(1,1,1))
                page.insert_text((x+10,y+16),"Stage" if y==10 else "Output",fontsize=8)
        for x in (10,110):
            page.draw_line((x+50,22),(x+100,22))
            page.draw_polyline([(x+95,19),(x+100,22),(x+95,25),(x+95,19)],color=None,fill=(0,0,0))
        for x in (10,110,210):
            page.draw_line((x+25,35),(x+25,90))
            page.draw_polyline([(x+22,85),(x+25,90),(x+28,85),(x+22,85)],color=None,fill=(0,0,0))
        source = tmp_path/"source.pdf"
        document.save(source)
    page=pdf_pages(source,tmp_path,write_preview=False)[0]
    with pytest.raises(ValueError,match="flow-mixed-axis-stage-layout-requires-source-preserving-spec:2"):
        flow_spec(page)
    skeleton=flow_spec(page,preserve_skeleton=True)["native_skeleton"]
    assert len(skeleton["nodes"])==6 and len(skeleton["edges"])==5
    assert skeleton["orthogonal_stages"]==2
    assert sum(edge["tail"][1]==edge["tip"][1] for edge in skeleton["edges"])==2
    assert sum(edge["tail"][0]==edge["tip"][0] for edge in skeleton["edges"])==3

    spec = compact_flow_spec(page)
    assert spec["kind"] == "stage-grid"
    assert [[block["band"] for block in column["blocks"]] for column in spec["columns"]] == [[1, 2]] * 3
    assert sum(e["from_port"] == "right" and e["to_port"] == "left" for e in spec["edges"]) == 2
    assert sum(e["from_port"] == "bottom" and e["to_port"] == "top" for e in spec["edges"]) == 3
    assert all("rect" not in block for column in spec["columns"] for block in column["blocks"])
    assert all("tail" not in edge and "tip" not in edge for edge in spec["edges"])


@pytest.mark.skipif(sys.platform not in ("win32", "linux"), reason="requires system ICU")
def test_scientific_flowchart_terms_are_indivisible():
    from journal_pdf.chinese_wrap import wrap_measured

    assert wrap_measured("预处理", 3, len) == "预处理"
    assert wrap_measured("卡尔曼滤波优化", 3, len) == "卡尔曼\n滤波\n优化"
    assert "规\n整" not in wrap_measured("动态时间规整调整", 3, len)


@pytest.mark.skipif(sys.platform != "linux", reason="requires Linux system ICU")
def test_linux_system_icu_wraps_at_word_boundaries():
    from journal_pdf.chinese_wrap import wrap_measured

    assert wrap_measured("系统输入数据", 2, len) == "系统\n输入\n数据"


def test_linux_missing_icu_stops_wrapping(monkeypatch):
    from journal_pdf import chinese_wrap
    from journal_pdf.common import FigureError

    monkeypatch.setattr(chinese_wrap.sys, "platform", "linux")
    # Bypass the cache in case a previous test already loaded ICU.
    monkeypatch.setattr(chinese_wrap, "_linux_break_functions",
                        chinese_wrap._linux_break_functions.__wrapped__)
    monkeypatch.setattr(chinese_wrap, "find_library", lambda name: None)

    with pytest.raises(FigureError) as error:
        chinese_wrap.wrap_measured("读取记录", 2, len)
    assert error.value.code == "chinese_segmentation_unavailable"


def test_curved_arrow_base_must_stay_close_to_its_triangle():
    from native_flow_binding import curved_arrow_triangle

    tip, left, right = [1, 2], [0, 0], [2, 0]
    items = [["l", tip, left], ["l", left, [.02, .02]],
             ["c", [.02, .02], [.6, .2], [1.4, .2], [1.98, .02]],
             ["l", [1.98, .02], right], ["l", right, tip]]
    assert curved_arrow_triangle(items) is not None
    items[2][2] = [.6, 1.5]
    assert curved_arrow_triangle(items) is None


def test_circle_requires_joined_quarter_arcs():
    import pymupdf
    from native_flow_binding import circular_terminal

    k = .5523
    items = [["c", [1, 0], [1, k], [k, 1], [0, 1]],
             ["c", [0, 1], [-k, 1], [-1, k], [-1, 0]],
             ["c", [-1, 0], [-1, -k], [-k, -1], [0, -1]],
             ["c", [0, -1], [k, -1], [1, -k], [1, 0]]]
    rect = pymupdf.Rect(-1, -1, 1, 1)
    assert circular_terminal(items, rect)
    items[-1][-1] = [.9, 0]
    assert not circular_terminal(items, rect)


def make_circle_signal_pdf(path, *, external_arrow=False, terminal_arrow=False,
                           ambiguous=False, misaligned=False, external=True,
                           curved_external=False, obstacle=False, lead_y=35,
                           captions=False, rounding=0, mixed_gap=False, hollow=False,
                           stray_caption=False):
    import pymupdf

    with pymupdf.open() as document:
        page = document.new_page(width=145, height=110)
        for x, label in [(25, "A"), (90, "B")]:
            page.draw_rect((x, 10 if misaligned and label == "B" else 20, x + 30, 50), width=.5)
            page.insert_text((x + 12, 38), label, fontsize=8)
        page.draw_rect((90, 80, 120, 100), width=.5)
        page.insert_text((102, 93), "C", fontsize=8)
        page.draw_line((105, 50), (105, 76), width=.5)
        page.draw_polyline([(103, 76), (105, 80), (107, 76), (103, 76)],
                           color=None, fill=(0, 0, 0))
        page.draw_circle((55, 35), 1, width=.5)
        page.draw_line((86 if terminal_arrow else 90, 35 + rounding), (56, 35),
                       dashes="[5.25 3.75] 0", width=.5)
        if terminal_arrow:
            page.draw_polyline([(86, 33), (90, 35), (86, 37), (86, 33)],
                               color=(0, 0, 0) if hollow else None, fill=None if hollow else (0, 0, 0),
                               width=.5)
        if mixed_gap:
            page.draw_rect((25, 80, 55, 100), width=.5)
            page.insert_text((37, 93), "D", fontsize=8)
            page.draw_line((55, 90), (86, 90), width=.5)
            page.draw_polyline([(86, 88), (90, 90), (86, 92), (86, 88)], color=None, fill=(0, 0, 0))
        if captions:
            page.insert_text((7, 30), "输入", fontname="china-s", fontsize=8)
            page.draw_line((120, 35), (133, 35), width=.5)
            page.draw_polyline([(133, 33), (137, 35), (133, 37), (133, 33)], color=None, fill=(0, 0, 0))
            page.insert_text((120, 30), "输出", fontname="china-s", fontsize=8)
        if obstacle:
            page.draw_rect((13, 24, 21, 46), width=.5)
            page.insert_text((14, 44), "D", fontsize=8)
        if curved_external:
            page.draw_bezier((8, 35), (13, 30), (20, 30), (25, 35), width=.5)
        elif external:
            page.draw_line((8, lead_y), (21 if external_arrow else 25, lead_y), width=.5)
        if external_arrow:
            page.draw_polyline([(21, lead_y - 2), (25, lead_y), (21, lead_y + 2), (21, lead_y - 2)],
                               color=None, fill=(0, 0, 0))
        if stray_caption:
            page.insert_text((12, 73), "Unbound", fontsize=8)
        if ambiguous:
            page.draw_line((56, 35), (75, 35), dashes="[2 1] 0", width=.5)
        document.save(path)


def bind_circle_signal(tmp_path, name, **fixture_options):
    import hashlib

    from prepare_route_specs import native_spec

    root = tmp_path / "source"
    root.mkdir(exist_ok=True)
    source = root / name
    make_circle_signal_pdf(source, **fixture_options)
    spec = native_spec({"path": name, "page": 1, "previewCrop": None,
                        "sha256": hashlib.sha256(source.read_bytes()).hexdigest(), "role": "source"},
                       root, "flowchart-80mm-8pt", preserve_skeleton=True)
    spec.update(id="synthetic", synthetic=True)
    spec["policy"].update(strict_route="flowchart-80mm-8pt", column="single", targetWidthMm=80, maxWidthMm=80)
    return spec


@pytest.fixture
def circle_signal_renderer(tmp_path):
    import json
    from io import BytesIO

    import pymupdf
    from fontTools.ttLib import TTFont
    from journal_pdf.assets import Assets
    from journal_pdf.fonts import FontRegistry
    from journal_pdf.render import render_one

    # Use PyMuPDF's bundled font in the temporary fixture, with a PDF name for FontRegistry.
    font = tmp_path / "test-font.ttf"
    with TTFont(BytesIO(pymupdf.Font("cjk").buffer)) as face:
        face["name"].setName("DroidSansFallback", 6, 3, 1, 0x409)
        face.save(font)
    profile = tmp_path / "test-font.json"
    profile.write_text(json.dumps({"version": 1, "purpose": "preview", "faces": {
        role: {"path": str(font)} for role in ("cn", "punct", "latin", "latin_italic")}}))
    registry = FontRegistry(profile, tmp_path / "font-cache")
    assets = Assets()
    output = tmp_path / "output"

    def render(spec):
        result = render_one(spec, registry, assets, tmp_path / "source", output, write_preview=False)
        return output / result["output_pdf"], result

    try:
        yield render
    finally:
        assets.close()
        registry.close()


@pytest.mark.parametrize(("external_arrow", "terminal_arrow"),
                         [(False, False), (True, False), (False, True)])
def test_circle_and_external_signal_use_compact_route(tmp_path, circle_signal_renderer,
                                                      external_arrow, terminal_arrow):
    import json

    import pymupdf
    from figure_physical_gate import audit
    from journal_pdf.common import FigureError

    arrows = {"external_arrow": external_arrow, "terminal_arrow": terminal_arrow}
    spec = bind_circle_signal(tmp_path, "source.pdf", **arrows)
    unsafe = bind_circle_signal(tmp_path, "misaligned.pdf", misaligned=True, **arrows)
    assert len(spec["compact_links"]) == 2
    pdf, result = circle_signal_renderer(spec)
    with pytest.raises(FigureError, match="无法保留紧凑框图端标或外部信号线"):
        circle_signal_renderer(unsafe)
    spec_path = tmp_path / "figure.spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    checked = audit(pdf, result, 80, spec_path=spec_path)
    assert checked["ok"], checked
    with pymupdf.open(pdf) as document:
        assert set(document[0].get_text().split()) == {"A", "B", "C"}
        drawings = document[0].get_drawings()
        assert sum(drawing["type"] == "f" for drawing in drawings) == 1 + external_arrow + terminal_arrow
        assert sum(drawing["type"] == "fs" for drawing in drawings) == 1


def test_ambiguous_circle_still_stops_compact_route(tmp_path):
    from journal_pdf.ingest_native import pdf_pages

    source = tmp_path / "source.pdf"
    make_circle_signal_pdf(source, ambiguous=True)
    with pytest.raises(ValueError, match="flow-circle-shaft-ambiguous"):
        compact_flow_spec(pdf_pages(source, None, write_preview=False)[0])


@pytest.mark.parametrize(("fixture_options", "reason"), [
    pytest.param({"obstacle": True},
                 r"compact-flow-source-link-collision:p1-path-\d+:p1-path-\d+",
                 id="lead-crosses-unrelated-frame"),
    pytest.param({"stray_caption": True}, r"flow-text-owner-ambiguous:p1-text-\d+-\d+",
                 id="unbound-free-caption"),
    pytest.param({"rounding": .003}, r"compact-flow-source-link-not-straight:p1-path-\d+",
                 id="offset-exceeds-rounding-budget"),
    pytest.param({"curved_external": True}, r"compact-flow-source-link-not-straight:p1-path-\d+",
                 id="curved-external-lead"),
    pytest.param({"external": False}, r"flow-circle-external-signal-missing:p1-path-\d+",
                 id="circle-without-external-lead"),
])
def test_unsafe_circle_signal_stops_at_source_binding(tmp_path, fixture_options, reason):
    with pytest.raises(ValueError, match=f"^{reason}$"):
        bind_circle_signal(tmp_path, "source.pdf", **fixture_options)


def test_compacted_lead_collision_stops_before_export(tmp_path, circle_signal_renderer):
    from journal_pdf.common import FigureError

    # In the source, the lead clears the small frame. Equal-height layout puts
    # the small frame in its path.
    spec = bind_circle_signal(tmp_path, "source.pdf", obstacle=True, lead_y=22)
    with pytest.raises(FigureError, match="端标或信号线会覆盖其他图元") as error:
        circle_signal_renderer(spec)
    assert error.value.code == "compact-flow-link-collision"
    assert not (tmp_path / "output").exists()


def test_physical_gate_rejects_residual_dashed_axis(tmp_path, circle_signal_renderer):
    import hashlib
    import json

    import pymupdf
    from figure_physical_gate import audit

    spec = bind_circle_signal(tmp_path, "source.pdf")
    pdf, result = circle_signal_renderer(spec)
    spec_path = tmp_path / "figure.spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    checked = audit(pdf, result, 80, spec_path=spec_path)
    assert checked["ok"], checked

    damaged_pdf = tmp_path / "residual-axis.pdf"
    with pymupdf.open(pdf) as document:
        page = document[0]
        x = page.rect.width / 2
        y = page.rect.height / 2
        page.draw_line((x - 10, y), (x + 10, y), width=.5, dashes="[3 2] 0")
        document.save(damaged_pdf)
    # Keep the report bound to the bytes under test so the PDF geometry is checked.
    result = {**result, "pdf_sha256": hashlib.sha256(damaged_pdf.read_bytes()).hexdigest()}
    checked = audit(damaged_pdf, result, 80, spec_path=spec_path)
    assert checked["ok"] is False
    assert {"code": "compact-flow-physical-audit", "detail": "compact-flow-export-path-count"} in checked["issues"]


@pytest.mark.parametrize("terminal_arrow", [False, True])
def test_render_replaces_source_dashed_axis(tmp_path, circle_signal_renderer, terminal_arrow):
    import pymupdf

    spec = bind_circle_signal(tmp_path, "source.pdf", terminal_arrow=terminal_arrow)
    with pymupdf.open(tmp_path / "source" / "source.pdf") as source:
        old_axis, = [path for path in source[0].get_drawings() if path["dashes"] == "[ 5.25 3.75 ] 0"]
        _, old_start, old_end = old_axis["items"][0]

    pdf, _ = circle_signal_renderer(spec)
    with pymupdf.open(pdf) as document:
        drawings = document[0].get_drawings()
        axis, = [path for path in drawings if path["dashes"] not in (None, "[] 0")]
        (operator, start, end), = axis["items"]
        assert operator == "l"
        assert abs(end - start) < abs(old_end - old_start) - 1
        ring, = [path["rect"] for path in drawings if path["type"] == "fs"]
        assert ring.width / 2 == pytest.approx(1.4, abs=.01)
        assert tuple(start) == pytest.approx((ring.x1, (ring.y0 + ring.y1)/2), abs=.01)
        right_frame = min(path["rect"].x0 for path in drawings
                          if path["items"][0][0] == "re" and path["rect"].x0 > ring.x1)
        assert end.x == pytest.approx(right_frame - (2.2 if terminal_arrow else 0), abs=.01)
        assert end.y == pytest.approx(start.y, abs=.01)


@pytest.mark.parametrize("keep_new_shaft", [True, False])
def test_renderer_stops_if_old_dashed_axis_is_painted(tmp_path, circle_signal_renderer,
                                                       monkeypatch, keep_new_shaft):
    from journal_pdf import render
    from journal_pdf.common import FigureError

    spec = bind_circle_signal(tmp_path, "source.pdf")
    draw_path = render.draw_path

    def paint_old_axis(page, path):
        if not path["dash"] or keep_new_shaft:
            draw_path(page, path)
        if path["dash"]:
            x, y = path["points"][0]
            page.draw_line((x, y), (x + 34, y), width=.5, dashes="[5.25 3.75] 0")

    monkeypatch.setattr(render, "draw_path", paint_old_axis)
    with pytest.raises(FigureError, match="导出的.*虚线") as error:
        circle_signal_renderer(spec)
    assert error.value.code == ("compact-flow-export-dashed-count" if keep_new_shaft
                                else "compact-flow-export-dashed-shaft")
    assert not list((tmp_path / "output").rglob("*.pdf"))
    assert not list((tmp_path / "output").rglob("report.json"))


def test_renderer_stops_before_importing_old_axis_as_source_layer(tmp_path, circle_signal_renderer):
    from journal_pdf.common import FigureError

    spec = bind_circle_signal(tmp_path, "source.pdf")
    spec["columns"][1]["blocks"][-1]["icon"] = {
        "path": "source.pdf", "source_kind": "pdf", "clip": [57, 33, 87, 37], "width_pt": 12,
    }
    with pytest.raises(FigureError, match="无法确认源素材层已清除旧虚线轴") as error:
        circle_signal_renderer(spec)
    assert error.value.code == "compact-flow-source-layer"
    assert not (tmp_path / "output").exists()


@pytest.mark.parametrize("options", [
    pytest.param({"captions": True, "external_arrow": True}, id="external-captions"),
    pytest.param({"rounding": .001}, id="sub-point-rounding"),
    pytest.param({"terminal_arrow": True, "mixed_gap": True}, id="shared-column-gap"),
    pytest.param({"terminal_arrow": True, "hollow": True}, id="hollow-triangle"),
    pytest.param({"captions": True, "external_arrow": True, "rounding": .001,
                  "terminal_arrow": True, "hollow": True, "mixed_gap": True}, id="combined"),
])
def test_compact_signal_source_fidelity(tmp_path, circle_signal_renderer, options):
    import json

    import pymupdf
    from figure_physical_gate import audit

    spec = bind_circle_signal(tmp_path, "source.pdf", **options)
    pdf, result = circle_signal_renderer(spec)
    spec_path = tmp_path / "figure.spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    checked = audit(pdf, result, 80, spec_path=spec_path)
    assert checked["ok"], checked
    with pymupdf.open(pdf) as document:
        page = document[0]
        drawings = page.get_drawings()
        if options.get("captions"):
            assert {"输入", "输出"} <= set(page.get_text().split())
        if options.get("rounding"):
            shaft, = [d for d in drawings if d["dashes"] not in (None, "[] 0")]
            _, start, end = shaft["items"][0]
            assert start.y == pytest.approx(end.y, abs=.0001)
        if options.get("mixed_gap"):
            edge, = [p for p in result["layout"]["paths"] if p["exact_terminal"]
                     and p["points"][0][1] == p["points"][-1][1]]
            from journal_pdf.editorial import ARROW_LENGTH
            assert pymupdf.Point(edge["points"][-2]).distance_to(edge["points"][-1]) == pytest.approx(ARROW_LENGTH)
        if options.get("hollow"):
            head, = [d for d in drawings if d["type"] == "s" and len(d["items"]) == 3]
            assert head["fill"] is None
            shaft, = [d for d in drawings if d["dashes"] == "[ 5.25 3.75 ] 0"]
            _, start, end = shaft["items"][0]
            assert abs(end - start) >= 5.25 + 3.75 + 5.25 / 2 - .01
            assert end.x == pytest.approx(head["rect"].x0, abs=.01)
