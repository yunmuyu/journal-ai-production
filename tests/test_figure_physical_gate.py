from pathlib import Path
import sys

import pymupdf

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from figure_physical_gate import audit
from prepare_route_specs import intermediate


def test_route_physical_gate_reports_width_font_and_frame(tmp_path):
    pdf = tmp_path / "final.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page(width=180, height=100)
        page.draw_rect((30, 25, 90, 70))
        page.insert_text((20, 52), "Text crosses", fontsize=10)
        doc.save(pdf)
    result = audit(pdf, {"overall_checks_passed": False}, 80)
    assert {issue["code"] for issue in result["issues"]} >= {
        "physical-width", "editable-font-size", "text-crosses-frame",
    }


def test_intermediate_uses_receipt_path(tmp_path):
    from hashlib import sha256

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
