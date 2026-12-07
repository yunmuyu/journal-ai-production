from pathlib import Path
import sys

import pytest
import pymupdf
from PIL import Image
from hashlib import sha256

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from figure_physical_gate import audit
from prepare_route_specs import intermediate
from figure_raster_binding import bind_bitmap, dpi_grade


def test_route_physical_gate_reports_width_font_and_frame(tmp_path):
    pdf = tmp_path / "final.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=230, height=100)
        page.draw_rect((30, 25, 90, 70))
        page.insert_text((20, 52), "Text crosses", fontsize=10)
        doc.save(pdf)
    result = audit(pdf, {"overall_checks_passed": False}, 80)
    assert {issue["code"] for issue in result["issues"]} >= {
        "physical-width", "editable-font-size", "text-crosses-frame",
    }


def test_intermediate_uses_receipt_path(tmp_path):
    arbitrary = tmp_path / "month-specific-intermediates"
    arbitrary.mkdir()
    pdf = arbitrary / "source.pdf"
    with pymupdf.open() as doc:
        doc.new_page()
        doc.new_page()
        doc.save(pdf)
    row = {"evidence": {"sha256": "original"},
           "pairing": {"sourcePage": 2, "conversions": [{"sourceSha256": "original", "pdfs": [
               {"path": str(pdf), "sha256": sha256(pdf.read_bytes()).hexdigest(), "pages": 2}
           ]}]}}
    result = intermediate(row, tmp_path)
    assert result["path"] == "month-specific-intermediates/source.pdf"
    assert result["page"] == 2


def test_raster_gate_accepts_compact_width_and_ignores_inapplicable_font_warning(tmp_path):
    pdf = tmp_path / "bitmap.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=79.66 * 72 / 25.4, height=100)
        pixels = pymupdf.Pixmap(pymupdf.csGRAY, 2, 2, bytes([0, 96, 192, 255]), False)
        page.insert_image(page.rect, pixmap=pixels)
        doc.save(pdf)
    report = {"mechanical_checks_passed": True, "overall_checks_passed": False,
              "warnings": [{"code": "base_font_below_8_requires_review"}]}
    assert audit(pdf, report, 80, bitmap=True)["ok"]
    assert not audit(pdf, report, 60, bitmap=True)["ok"]
    report["warnings"].append({"code": "unrelated-warning"})
    assert not audit(pdf, report, 80, bitmap=True)["ok"]


def test_bitmap_binds_proven_attachment_crop_and_keeps_word_crop_if_unlocated(tmp_path):
    linked, inline = tmp_path / "attachment.png", tmp_path / "word.png"
    Image.new("L", (1200, 1000)).save(linked)
    Image.new("L", (400, 300)).save(inline)
    source = {"kind": "bitmap", "sha256": sha256(linked.read_bytes()).hexdigest()}
    member = {"source": str(inline), "sha256": sha256(inline.read_bytes()).hexdigest(),
              "crop": [.1, .2, .1, .2]}
    pair = {"status": "confirmed", "previewCrop": [.05, .1, .95, .9]}
    bound = bind_bitmap(linked, source, pair, member, 80)
    assert bound["path"] == str(linked)
    assert bound["clip"] == [60, 100, 1140, 900]
    assert bound["dpi"] > 300
    bound = bind_bitmap(linked, source, {"status": "confirmed"}, member, 80)
    assert bound["path"] == str(inline)
    assert bound["clip"] == [40, 60, 360, 240]
    assert bound["dpi"] < 300


def test_bitmap_dpi_grade_does_not_round_across_cutoffs():
    assert [dpi_grade(n) for n in (None, 149.999, 150, 299.999, 300)] == [
        "red", "red", "yellow", "yellow", "green",
    ]

@pytest.mark.parametrize("mode,target,maximum,accepted,actual,expected", [
    ("single", 60, 80, 80, 75, True),
    ("auto", 80, 160, 160, 123, True),
    ("single", 80, 80, 80, 81, False),
    ("double", 80, 160, 160, 161, False),
], ids=["chart-single-fallback", "flowchart-auto-double", "single-overflow", "absolute-overflow"])
def test_approved_width_tiers_at_actual_pdf_mediabox(tmp_path, mode, target, maximum, accepted, actual, expected):
    from production_rules.width import column_tiers

    spec = {"policy": {"column": mode, "targetWidthMm": target, "maxWidthMm": maximum}}
    assert column_tiers(mode, spec, "scene")[-1] == accepted
    pdf = tmp_path / "width.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=actual*72/25.4, height=100)
        page.draw_rect((.5, .5, page.rect.width - .5, 99.5), width=.5)
        page.insert_text((30, 30), "Test", fontsize=8)
        doc.save(pdf)
    decision = {**spec["policy"], "acceptedTierMm": accepted}
    report = {"mechanical_checks_passed": True, "overall_checks_passed": True,
              "pdf_audit": {"text_font_styles": {"ok": True}},
              "layout": {"texts": [{}], "layout_evidence": {"widthDecision": decision}}}
    assert audit(pdf, report, accepted)["ok"] is expected


def test_skeleton_physical_gate_measures_strokes_even_when_renderer_claims_pass(tmp_path):
    from journal_pdf.common import digest_json
    from journal_pdf.native_skeleton import _records

    edges=[]
    spec={"native_skeleton":{"edges":edges}}
    spec_path=tmp_path/"figure.spec.json"
    import json
    spec_path.write_text(json.dumps(spec),encoding="utf8")
    for width in (.504,.506):
        pdf=tmp_path/f"stroke-{width}.pdf"
        with pymupdf.open() as doc:
            page=doc.new_page(width=170,height=90)
            page.draw_line((.25,.502),(169.75,.502),width=width)
            page.draw_polyline([(150,89.75),(145,87),(145,83),(150,89.75)],color=None,fill=(0,))
            page.insert_text((20,65),"Editable",fontsize=8)
            paths=_records(page.get_drawings())
            doc.save(pdf)
        evidence={"bodyFontPt":8,"designFontPt":8,"multilineInkGapPt":3,"edges":edges,
                  "paths":paths,"stroke_exceptions":[{"index":1,"reason":"fill-only"}]}
        report={"spec_hash":digest_json(spec),"pdf_sha256":sha256(pdf.read_bytes()).hexdigest(),
                "mechanical_checks_passed":True,"overall_checks_passed":True,
                "pdf_audit":{"text_font_styles":{"ok":True},"effective_path_strokes_05pt":True},
                "layout":{"texts":[{}],"layout_evidence":{"native_skeleton":evidence}}}
        result=audit(pdf,report,80,spec_path=spec_path)
        if width<.505:
            assert result["ok"] and result["skeletonStrokeAudit"]["strokesChecked"]==1
        else:
            assert not result["ok"] and "skeleton-stroke-width" in result["issues"][0]["detail"]


@pytest.mark.parametrize(("kind", "expected_edges"), [
    ("aligned", []),
    ("clipped-stroke", ["right"]),
    ("tilted-glyph", ["left"]),
    ("excess", ["bottom"]),
])
def test_gate_remeasures_visible_ink_despite_passing_renderer_receipt(tmp_path, kind, expected_edges):
    pdf = tmp_path / "ink.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=120, height=60)
        page.draw_rect((.5, .5, 119.5, 59.5 if kind != "excess" else 59), width=.5)
        page.insert_text((20, 30), "Label", fontsize=8)
        if kind == "clipped-stroke":
            page.draw_line((119.9, 10), (119.9, 20), width=.5)
        if kind == "tilted-glyph":
            anchor = pymupdf.Point(0, 36)
            page.insert_text(anchor, "H", fontsize=8, morph=(anchor, pymupdf.Matrix(45)))
        doc.save(pdf)
    report = {"mechanical_checks_passed": True, "overall_checks_passed": True,
              "pdf_audit": {"text_font_styles": {"ok": True}},
              "layout": {"texts": [{}]},
              "export_padding_audit": {"pages": [{"measured_margins_pt": [.25] * 4}]}}
    result = audit(pdf, report, 60)
    margin = result["inkMarginAudit"]
    assert (margin["measurementDpi"], margin["targetPt"], margin["tolerancePt"]) == (1200, .25, .065)
    actual_edges = [edge for issue in result["issues"] if issue["code"] == "physical-ink-margin"
                    for edge in issue["edges"]]
    assert actual_edges == expected_edges
    assert result["ok"] is (not expected_edges)


def test_saved_embedded_font_missing_cap_height_is_blocked(tmp_path):
    pdf = tmp_path / "missing-cap-height.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=200, height=100)
        page.insert_font(fontname="probe", fontbuffer=pymupdf.Font("cjk").buffer)
        page.insert_text((20, 30), "测试", fontname="probe", fontsize=8)
        font_xref = page.get_fonts()[0][0]
        child = int(doc.xref_get_key(font_xref, "DescendantFonts")[1].lstrip("[").split()[0])
        descriptor = int(doc.xref_get_key(child, "FontDescriptor")[1].split()[0])
        doc.xref_set_key(descriptor, "CapHeight", "null")
        doc.save(pdf)

    result = audit(pdf, {"mechanical_checks_passed": True}, 80)
    assert not result["ok"]
    assert "pdf-embedded-font-cap-height-missing" in {item["code"] for item in result["issues"]}
