"""Verify strict route-bound output before the production runner returns a PDF."""
from __future__ import annotations

from hashlib import sha256

import json
import re
from pathlib import Path
import sys

import pymupdf

DIRECT_PDF = Path(__file__).resolve().parents[1] / "portable-production" / "direct-pdf"
if str(DIRECT_PDF) not in sys.path:
    sys.path.insert(0, str(DIRECT_PDF))
from journal_pdf.common import FigureError
from journal_pdf.export_padding import (
    DEFAULT_PADDING_PT, MARGIN_TOLERANCE_PT, MEASURE_DPI, measure_ink_margins,
)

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


def audit_compact_grid(page: pymupdf.Page, report: dict, spec: dict) -> dict:
    """Check exported vector paths and prove the declared endpoint mapping survived layout."""
    layout = report["layout"]
    blocks = [block for column in spec["columns"] for block in column["blocks"]]
    edges = spec["edges"]
    from journal_pdf.compact_flow_links import link_geometry, verify_clearance
    from journal_pdf.connection_layout import terminal_points
    from journal_pdf.scene import arrow_shaft_trim, path_arrow_vertices
    from native_flow_binding import circular_terminal

    links = spec.get("compact_links", [])
    frames = {block["id"] for block in blocks}
    rings = {port["circle"]: (link["id"], port["node"])
             for link in links for port in link["ports"] if port and "circle" in port}
    nodes = {node["id"]: node for node in layout["nodes"]}
    paths = {path["id"]: path for path in layout["paths"]}
    if nodes.keys() != frames | rings.keys() or paths.keys() != {edge["id"] for edge in edges+links}:
        raise ValueError("compact-flow-topology-count")
    captions = {caption["id"]: caption["text"] for link in links for caption in link.get("captions", [])}
    texts = {text["id"]: text for text in layout["texts"]}
    if texts.keys() != {block["id"]+":text" for block in blocks} | captions.keys():
        raise ValueError("compact-flow-label-count")
    if any(texts[ident]["text"] != value or texts[ident]["owner"] is not None
           for ident, value in captions.items()):
        raise ValueError("compact-flow-caption-content")
    for edge in edges:
        path = paths[edge["id"]]
        ends = [{"node":edge[key],"side":edge[key+"_port"],"fraction":.5} for key in ("from","to")]
        if (path["endpoint_nodes"] != ends or not path["arrow"] or path["both"] or path["dash"]
                or len(path["points"]) not in ((2, 3) if links else (2,)) or not path["exact_terminal"]):
            raise ValueError(f"compact-flow-topology-endpoint:{edge['id']}")
        points = path["points"]
        expected = terminal_points([points[0], points[-1]], arrow=True, both=False, size=8)
        if (len(points) != len(expected)
                or any(pymupdf.Point(a).distance_to(b) > .01 for a, b in zip(points, expected))):
            raise ValueError(f"compact-flow-topology-endpoint:{edge['id']}")
    scale = layout["layout_evidence"].get("whole_artwork_scale", 1)
    for link in links:
        path = paths[link["id"]]
        points, ends, circles, dash = link_geometry(link, nodes, layout["width_pt"], layout["height_pt"], scale)
        actual_ends = path["endpoint_nodes"]
        same_ends = isinstance(actual_ends, list) and len(actual_ends) == 2 and all(
            actual == expected or (isinstance(actual, dict) and isinstance(expected, dict)
                                  and "fraction" in expected and "fraction" in actual
                                  and actual | {"fraction": expected["fraction"]} == expected
                                  and abs(actual["fraction"]-expected["fraction"]) < 1e-8)
            for actual, expected in zip(actual_ends, ends))
        if (not same_ends or path["arrow"] != (link["arrow_at"] is not None) or path["both"]
                or path["arrow_style"] != link.get("arrow_style", "standard") or len(path["dash"]) != len(dash)
                or any(abs(a-b) > 1e-8 for a, b in zip(path["dash"], dash))
                or len(path["points"]) != 2 or any(
                    pymupdf.Point(a).distance_to(b) > .01 for a, b in zip(path["points"], points))):
            raise ValueError(f"compact-flow-topology-endpoint:{link['id']}")
        for ident, rect in circles.items():
            node = nodes[ident]
            if node["kind"] != "ellipse" or node.get("fill") != 1 or any(
                abs(a-b) > .01 for a, b in zip(node["rect"], rect)
            ):
                raise ValueError(f"compact-flow-topology-circle:{ident}")
    if links:
        verify_clearance(layout["nodes"], layout["paths"], (t["ink_bounds"] for t in layout["texts"]),
                         {ident: (*binding, nodes[ident]["rect"]) for ident, binding in rings.items()})
    if page.get_image_info():
        raise ValueError("compact-flow-raster-layer")
    drawings = page.get_drawings()
    strokes = [drawing for drawing in drawings if "s" in drawing["type"]]
    heads = [drawing for drawing in drawings if drawing["type"] == "f"]
    if (len(drawings) != len(strokes)+len(heads) or len(strokes) != len(nodes)+len(paths)
            +sum(p["arrow_style"] == "triangle-outline" for p in paths.values())
            or len(heads) != sum(p["arrow"] and p["arrow_style"] != "triangle-outline" for p in paths.values())):
        raise ValueError("compact-flow-export-path-count")

    # Match each drawing in the renderer's paint order after the common crop translation.
    plain = [path for path in layout["paths"] if not path["arrow"]]
    arrows = [path for path in layout["paths"] if path["arrow"]]
    frame_nodes = [node for node in layout["nodes"] if node["id"] in frames]
    circle_nodes = [node for node in layout["nodes"] if node["id"] in rings]
    shift = drawings[len(plain)]["rect"].tl - pymupdf.Point(frame_nodes[0]["rect"][:2])

    def matches(actual, point):
        return abs(actual-(pymupdf.Point(point)+shift)) <= .01

    def check_node(drawing, node):
        box = drawing["rect"]
        if not (matches(box.tl, node["rect"][:2]) and matches(box.br, node["rect"][2:])):
            raise ValueError(f"compact-flow-export-frame:{node['id']}")
        if node["id"] in rings:
            # The predicate checks quarter-arc topology and expects source-size circles.
            normalized = pymupdf.Rect(0, 0, 2, 2)
            factor = 2/box.width
            items = [[item[0], *((point-box.tl)*factor for point in item[1:])]
                     for item in drawing["items"] if item[0] == "c"]
            if (drawing["type"] != "fs" or drawing["fill"] != (1., 1., 1.)
                    or drawing["fill_opacity"] != 1 or drawing["dashes"] != "[] 0"
                    or len(items) != len(drawing["items"]) or not circular_terminal(items, normalized)):
                raise ValueError(f"compact-flow-export-circle:{node['id']}")

    def check_shaft(drawing, path):
        points = list(map(pymupdf.Point, path["points"]))
        if path["arrow"]:
            leg = points[-1]-points[-2]
            points[-1] -= leg*(arrow_shaft_trim(path)/abs(leg))
        items = drawing["items"]
        pattern, _, phase = drawing["dashes"].partition("]")
        dash = [float(value) for value in pattern[1:].split()]
        if (len(items) != len(points)-1 or any(
                item[0] != "l" or not matches(item[1], a) or not matches(item[2], b)
                for item, a, b in zip(items, points, points[1:]))
                or float(phase) != 0 or len(dash) != len(path["dash"])
                or any(abs(a-b) > .001 for a,b in zip(dash, path["dash"]))):
            raise ValueError(f"compact-flow-export-shaft:{path['id']}")

    paint = iter(drawings)
    for path in plain:
        check_shaft(next(paint), path)
    for node in frame_nodes:
        check_node(next(paint), node)
    for path in arrows:
        check_shaft(next(paint), path)
        head = next(paint)
        expected = path_arrow_vertices(path)
        hollow = path["arrow_style"] == "triangle-outline"
        if (head["type"] != ("s" if hollow else "f")
                or (hollow and head["dashes"] != "[] 0")
                or [item[0] for item in head["items"]] != ["l"]*len(expected)
                or any(not matches(item[1], a) or not matches(item[2], b)
                       for item, a, b in zip(head["items"], expected, expected[1:]+expected[:1]))):
            raise ValueError(f"compact-flow-export-arrow:{path['id']}")
    for node in circle_nodes:
        check_node(next(paint), node)
    for index, stroke in enumerate(strokes):
        if abs(stroke["width"]-.5) > .005 + 1e-7:
            raise ValueError(f"compact-flow-stroke-width:path {index+1} is {stroke['width']:.4f} pt")
    return {"nodes":len(blocks), "edges":len(edges),
            "horizontalEdges":sum(edge["from_port"]=="right" for edge in edges),
            "verticalEdges":sum(edge["from_port"]=="bottom" for edge in edges),
            "strokesChecked":len(strokes), "fillOnlyArrowheads":len(heads),
            "circleTerminals":len(rings), "externalSignals":sum(None in link["ports"] for link in links),
            "targetPt":.5, "tolerancePt":.005}


def audit_native_chart(page: pymupdf.Page, spec: dict) -> dict:
    """Measure saved series paths and all visible stroke widths after PDF crop."""
    proof=spec["native_chart_topology"]
    if page.get_image_info():
        raise ValueError("native-chart-raster-layer")
    strokes=[item for item in page.get_drawings() if "s" in item["type"]]
    if not strokes or any(abs(item["width"]-.5)>.005 for item in strokes):
        raise ValueError("native-chart-stroke-size")
    expected=spec["paths"]
    if len(expected)!=len(strokes):
        raise ValueError("native-chart-stroke-count")
    frame_i=next(i for i,path in enumerate(expected) if path["id"]=="plot-frame")
    frame=proof["mappedFrame"]
    shift=strokes[frame_i]["rect"].tl-pymupdf.Point(frame[:2])
    if abs(strokes[frame_i]["rect"].br-(pymupdf.Point(frame[2:])+shift))>.015:
        raise ValueError("native-chart-plot-frame-geometry")
    ids={i for series in proof["series"] for i in series["sourcePaths"]}
    count=0
    for i,path in enumerate(expected):
        if path["id"] not in ids:
            continue
        segments=strokes[i]["items"]
        points=path["points"]
        if len(segments)!=len(points)-1 or any(
                item[0]!="l" or abs(item[1]-(pymupdf.Point(a)+shift))>.015
                or abs(item[2]-(pymupdf.Point(b)+shift))>.015
                for item,a,b in zip(segments,points,points[1:])):
            raise ValueError(f"native-chart-curve-geometry:{path['id']}")
        count+=len(segments)
    return {"seriesCount":len(proof["series"]),"curveSegmentsMeasured":count,
            "strokesChecked":len(strokes),"strokePt":.5}


def missing_embedded_cap_heights(page: pymupdf.Page) -> list[int]:
    """Find embedded TrueType descriptors missing CapHeight, including in Forms."""
    document = page.parent
    missing: set[int] = set()
    for font in page.get_fonts(full=True):
        xref = font[0]
        if font[2] == "Type0":
            kind, children = document.xref_get_key(xref, "DescendantFonts")
            refs = re.findall(r"(\d+)\s+\d+\s+R", children) if kind == "array" else []
            if len(refs) != 1:
                continue
            xref = int(refs[0])
        kind, reference = document.xref_get_key(xref, "FontDescriptor")
        if kind != "xref":
            continue
        descriptor = int(reference.split()[0])
        if (document.xref_get_key(descriptor, "FontFile2")[0] == "xref"
                and document.xref_get_key(descriptor, "CapHeight")[0] == "null"):
            missing.add(descriptor)
    return sorted(missing)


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
    margin_audit = {}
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
        for descriptor in missing_embedded_cap_heights(page):
            issues.append({
                "code": "pdf-embedded-font-cap-height-missing",
                "xref": descriptor,
                "detail": "从嵌入字体实测 CapHeight 后重导并用 InDesign 置入复验，勿用猜测值。",
            })
        actual_width = page.mediabox.width * 25.4 / 72
        if not 0 < actual_width <= width_mm + PDF_WIDTH_ROUNDING_MM:
            issues.append({"code": "physical-width", "actualMm": round(actual_width, 4), "maxWidthMm": width_mm})
        if page.rotation or page.mediabox != page.cropbox or page.rect != page.cropbox:
            issues.append({"code": "physical-viewport"})
        if skeleton:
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
        if spec.get("policy",{}).get("compact_native_grid") is True:
            from journal_pdf.common import digest_json
            try:
                body_pt=report["layout"]["layout_evidence"]["final_font_size_pt"]
                if (not 6<=body_pt<=8 or report.get("spec_hash")!=digest_json(spec)
                        or report.get("pdf_sha256")!=sha256(pdf.read_bytes()).hexdigest()
                        or not report.get("mechanical_checks_passed")):
                    raise ValueError("compact-flow-report-binding")
                clearance["compactFlowAudit"]=audit_compact_grid(page,report,spec)
            except (ValueError, TypeError, KeyError) as error:
                issues.append({"code":"compact-flow-physical-audit","detail":str(error)})
                body_pt=8
        spans = [span for span in page.get_texttrace() if span["opacity"] and span["type"] != 3]
        # The journal padding policy applies to vector PDF, including mixed
        # charts with editable labels. Raster-only output keeps its own policy.
        if (not bitmap or spans) and not page.rotation and page.rect == page.cropbox == page.mediabox:
            margin_audit = {"targetPt": DEFAULT_PADDING_PT, "tolerancePt": MARGIN_TOLERANCE_PT,
                            "measurementDpi": MEASURE_DPI}
            try:
                margins = dict(zip(("left", "top", "right", "bottom"), measure_ink_margins(page), strict=True))
            except FigureError as error:
                issues.append({"code": "physical-ink-margin-unmeasurable", "detail": error.code})
            else:
                margin_audit["measuredPt"] = margins
                bad_edges = [edge for edge, value in margins.items()
                             if abs(value - DEFAULT_PADDING_PT) > MARGIN_TOLERANCE_PT + 1e-9]
                if bad_edges:
                    issues.append({"code": "physical-ink-margin", "edges": bad_edges})
        if not spans and not bitmap:
            issues.append({"code": "editable-text-missing"})
        styles = report.get("pdf_audit", {}).get("text_font_styles", {})
        declared = report.get("layout", {}).get("texts", [])
        exceptions = set()
        for row in declared:
            for run in row.get("runs", []):
                if run.get("script") in {"sub", "sup"} and "size" in run:
                    exceptions.add(round(run["size"], 3))
        if styles.get("ok") and report.get("pdf_sha256")==sha256(pdf.read_bytes()).hexdigest():
            for row in declared:
                content=row.get("content")
                if not isinstance(content,list) or abs(row.get("font_size_pt",0)-body_pt)>BODY_TOLERANCE_PT:
                    continue
                for part in content:
                    shift=part.get("baseline_shift_pt",0)
                    scale=part.get("scale",1)
                    if (0<scale<1 and (part.get("script")=="superscript" and shift<0
                                       or part.get("script")=="subscript" and shift>0)):
                        exceptions.add(round(body_pt*scale,3))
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
            from journal_pdf.common import digest_json
            try:
                if report.get("spec_hash")!=digest_json(spec):
                    raise ValueError("raster-chart-clearance-evidence: spec digest mismatch")
                if report.get("pdf_sha256")!=sha256(pdf.read_bytes()).hexdigest():
                    raise ValueError("raster-chart-clearance-evidence: PDF digest mismatch")
                clearance=audit_plot_clearance(page,report,spec)
            except (ValueError,TypeError,KeyError,StopIteration) as error:
                issues.append({"code":"raster-chart-label-clearance","detail":str(error)})
        if "native_chart_topology" in spec:
            from journal_pdf.common import digest_json
            try:
                if report.get("spec_hash")!=digest_json(spec) or report.get("pdf_sha256")!=sha256(pdf.read_bytes()).hexdigest():
                    raise ValueError("native-chart-report-binding")
                clearance["nativeChartAudit"]=audit_native_chart(page,spec)
            except (ValueError,TypeError,KeyError,StopIteration) as error:
                issues.append({"code":"native-chart-topology","detail":str(error)})
        if "raster_legend_reuse" in spec:
            from journal_pdf.common import digest_json
            from raster_chart_legend_reuse import audit_legend_layer
            try:
                if report.get("spec_hash")!=digest_json(spec) or report.get("pdf_sha256")!=sha256(pdf.read_bytes()).hexdigest():
                    raise ValueError("raster-legend-reuse-report-binding")
                legend_audit = audit_legend_layer(page, report, spec)
                legend_audit.pop("pixelEquality")
                if "raster_chart_protection" not in spec:
                    raise ValueError("raster-chart-axis-vector-text-missing")
                clearance.update(legend_audit)
            except (ValueError,TypeError,KeyError) as error:
                issues.append({"code":"raster-legend-reuse","detail":str(error)})
    return {"ok": not issues, "issues": issues, "actualWidthMm": round(actual_width, 4),
            "maxWidthMm": width_mm, "editableSpans": len(spans), "inkMarginAudit": margin_audit, **clearance, **({"skeletonStrokeAudit":stroke_audit} if stroke_audit else {}), **({"widthDecision":decision} if decision else {})}


if __name__ == "__main__":
    pdf, report, width, route, *spec = sys.argv[1:]
    print(json.dumps(audit(Path(pdf), json.loads(Path(report).read_text(encoding="utf-8")), int(width),
                           bitmap=route == "process-raster-to-pdf", spec_path=Path(spec[0]) if spec else None), ensure_ascii=True))
