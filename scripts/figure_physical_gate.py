"""Verify strict route-bound output before the production runner returns a PDF."""
from __future__ import annotations

from hashlib import sha256

import json
from pathlib import Path
import sys

import pymupdf

PDF_WIDTH_ROUNDING_MM = .0001
BODY_TOLERANCE_PT = .02
ABSOLUTE_MAX_WIDTH_MM = 160


def text_geometry(page: pymupdf.Page) -> list[dict]:
    """Check visible text ink against page edges, other lines and stroked boxes."""
    issues = []
    lines = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", ()):
            if any(span["text"].strip() for span in line["spans"]):
                box = pymupdf.Rect(line["bbox"])
                # Font ascenders/descenders extend beyond the measured visible ink.
                inset = min(box.width, box.height) * .18
                lines.append((box + (inset, inset, -inset, -inset), "".join(s["text"] for s in line["spans"])))
    frames = []
    for drawing in page.get_drawings():
        if drawing.get("color") is None:
            continue
        for item in drawing["items"]:
            if item[0] == "re" and min(item[1].width, item[1].height) >= 10:
                frames.append(item[1])
    for index, (box, label) in enumerate(lines):
        for other, neighbor in lines[:index]:
            overlap = box & other
            if min(overlap.width, overlap.height) > .65 and overlap.get_area() >= .18*min(box.get_area(), other.get_area()):
                issues.append({"code": "text-block-overlap", "text": label, "other": neighbor})
        for frame in frames:
            if not box.intersects(frame) or frame.contains(box):
                continue
            overlap = box & frame
            if min(overlap.width, overlap.height) > .65:
                issues.append({"code": "text-crosses-frame", "text": label, "frame": list(frame)})
    return issues


def audit(pdf: Path, report: dict, width_mm: int, *, bitmap: bool = False, spec_path: Path | None = None) -> dict:
    issues = []
    decision=report.get("layout",{}).get("layout_evidence",{}).get("widthDecision")
    if (type(width_mm) not in (int,float) or not 0 < width_mm <= ABSOLUTE_MAX_WIDTH_MM
            or decision is not None and (width_mm != decision.get("acceptedTierMm")
                or width_mm > decision.get("maxWidthMm",0)
                or decision.get("column") == "single" and width_mm > 80)):
        return {"ok":False,"issues":[{"code":"invalid-approved-width","maxWidthMm":width_mm}]}
    clearance={}
    stroke_audit={}
    spec_file=spec_path or pdf.with_name("figure.spec.json")
    if spec_path is not None or spec_file.is_file():
        spec=json.loads(spec_file.read_text(encoding="utf-8"))
    else:
        spec={}
    skeleton=spec.get("native_skeleton")
    body_pt=8
    with pymupdf.open(pdf) as document:
        if len(document) != 1:
            return {"ok": False, "issues": [{"code": "page-count", "actual": len(document)}]}
        page = document[0]
        actual_width = page.mediabox.width * 25.4 / 72
        if not 0 < actual_width <= width_mm + PDF_WIDTH_ROUNDING_MM:
            issues.append({"code": "physical-width", "actualMm": round(actual_width, 4), "maxWidthMm": width_mm})
        if page.rotation or page.mediabox != page.cropbox or page.rect != page.cropbox:
            issues.append({"code": "physical-viewport"})
        if skeleton:
            direct=Path(__file__).resolve().parents[1]/"portable-production"/"direct-pdf"
            if str(direct) not in sys.path:
                sys.path.insert(0,str(direct))
            from journal_pdf.common import digest_json
            from journal_pdf.native_skeleton import verify_paths
            evidence=report.get("layout",{}).get("layout_evidence",{}).get("native_skeleton",{})
            try:
                body_pt=evidence["bodyFontPt"]
                if (not 6<=body_pt<=8 or evidence["designFontPt"]!=8
                        or evidence["multilineInkGapPt"]!=3 or evidence["edges"]!=skeleton["edges"]
                        or report.get("spec_hash")!=digest_json(spec)
                        or report.get("pdf_sha256")!=sha256(pdf.read_bytes()).hexdigest()):
                    raise ValueError("skeleton-report-binding")
                if page.get_image_info():
                    raise ValueError("skeleton-raster-layer")
                stroke_audit=verify_paths(page,evidence)
            except (ValueError,TypeError,KeyError) as error:
                issues.append({"code":"skeleton-physical-audit","detail":str(error)})
                body_pt=8
        spans = [span for span in page.get_texttrace() if span["opacity"] and span["type"] != 3]
        if not spans and not bitmap:
            issues.append({"code": "editable-text-missing"})
        styles = report.get("pdf_audit", {}).get("text_font_styles", {})
        declared = report.get("layout", {}).get("texts", [])
        exceptions = set()
        for row in declared:
            for run in row.get("runs", []):
                if run.get("script") in {"sub", "sup"} and "size" in run:
                    exceptions.add(round(run["size"], 3))
        for span in spans:
            size = span["size"]
            if abs(size - body_pt) > BODY_TOLERANCE_PT and not (
                styles.get("ok") and round(size, 3) in exceptions
            ):
                issues.append({"code": "editable-font-size", "actualPt": round(size, 3),
                               "bbox": list(span["bbox"])})
            for unicode, _, _, bounds in span["chars"]:
                box = pymupdf.Rect(bounds)
                if not chr(unicode).isspace() and (box.tl + box.br) * .5 not in page.rect:
                    issues.append({"code": "off-page-text", "character": chr(unicode), "bbox": list(bounds)})
        warnings = report.get("warnings", [])
        # A raster-only page has no base text to shrink. Verify the PDF itself
        # has an image and no editable spans before disregarding that warning.
        raster_font_inapplicable = (
            bitmap and not spans and bool(page.get_image_info()) and bool(warnings)
            and all(warning.get("code") == "base_font_below_8_requires_review" for warning in warnings)
        )
        if (not report.get("mechanical_checks_passed")
                or not (report.get("overall_checks_passed") or raster_font_inapplicable)
                or (spans and (not styles.get("ok") or not declared))):
            issues.append({"code": "renderer-geometry-or-text-evidence",
                           "status": report.get("status"), "warnings": report.get("warnings", [])})
        issues.extend(text_geometry(page))
        if "raster_chart_protection" in spec:
            from raster_chart_reletter import audit_plot_clearance
            direct=Path(__file__).resolve().parents[1]/"portable-production"/"direct-pdf"
            if str(direct) not in sys.path:
                sys.path.insert(0,str(direct))
            from journal_pdf.common import digest_json
            try:
                if report.get("spec_hash")!=digest_json(spec):
                    raise ValueError("raster-chart-clearance-evidence: spec digest mismatch")
                if report.get("pdf_sha256")!=sha256(pdf.read_bytes()).hexdigest():
                    raise ValueError("raster-chart-clearance-evidence: PDF digest mismatch")
                clearance=audit_plot_clearance(page,report,spec)
            except (ValueError,TypeError,KeyError,StopIteration) as error:
                issues.append({"code":"raster-chart-label-clearance","detail":str(error)})
    return {"ok": not issues, "issues": issues, "actualWidthMm": round(actual_width, 4),
            "maxWidthMm": width_mm, "editableSpans": len(spans), **clearance, **({"skeletonStrokeAudit":stroke_audit} if stroke_audit else {}), **({"widthDecision":decision} if decision else {})}


if __name__ == "__main__":
    pdf, report, width, route, *spec = sys.argv[1:]
    print(json.dumps(audit(Path(pdf), json.loads(Path(report).read_text(encoding="utf-8")), int(width),
                           bitmap=route == "process-raster-to-pdf", spec_path=Path(spec[0]) if spec else None), ensure_ascii=True))
