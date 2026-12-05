"""Compile source-bound routing receipts into existing Direct PDF render inputs."""
from __future__ import annotations

import csv
from hashlib import file_digest
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

import pymupdf
from figure_raster_binding import dpi_grade, rasterize_single_pdf
from figure_raster_treatment import placement

TARGET_WIDTHS = {"flowchart-80mm-8pt": 80, "chart-60mm-8pt": 60, "process-raster-to-pdf": 80}


def read(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def write(path: Path, value) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf8")


def checked(path: Path, expected: str, root: Path) -> dict:
    path = path.resolve(strict=True)
    if not path.is_relative_to(root):
        raise ValueError("source-outside-root")
    with path.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != expected.lower():
            raise ValueError("source-hash-mismatch")
    return {"path": path.relative_to(root).as_posix(), "sha256": expected.lower(), "role": "source"}


def intermediate(row: dict, root: Path, article_dir: Path | None = None) -> dict | None:
    """Use the receipt's actual PDF path, never derive a cache directory name."""
    pairing = row.get("pairing", {})
    receipts = [*pairing.get("conversions", []), row.get("wordPreviewConversion", {})]
    digest = row.get("evidence", {}).get("sha256")
    for receipt in receipts:
        if receipt.get("sourceSha256") != digest or not receipt.get("pdfs"):
            continue
        pdf = receipt["pdfs"][0]
        binding = checked(Path(pdf["path"]), pdf["sha256"], root)
        page = pairing.get("sourcePage", 1 if pdf["pages"] == 1 else None)
        with pymupdf.open(pdf["path"]) as document:
            if len(document) != pdf["pages"] or type(page) is not int or not 1 <= page <= len(document):
                raise ValueError("intermediate-page-unverified")
        return {**binding, "page": page, "previewCrop": pairing.get("previewCrop"),
                "cropCoordinateSpace": "trimmed-preview-relative" if pairing.get("previewCrop") else None}
    if article_dir is not None and pairing.get("status") == "confirmed" and digest:
        names = row.get("attachments", [])
        selected = row.get("selectedAttachment") or (names[0] if len(names) == 1 else None)
        if selected and Path(selected).suffix.lower() == ".pdf":
            source = article_dir / selected
            binding = checked(source, digest, root)
            with pymupdf.open(source) as document:
                page = pairing.get("sourcePage", 1 if len(document) == 1 else None)
                if type(page) is not int or not 1 <= page <= len(document):
                    raise ValueError("original-pdf-page-unverified")
            return {**binding, "page": page, "previewCrop": pairing.get("previewCrop"),
                    "cropCoordinateSpace": "trimmed-preview-relative" if pairing.get("previewCrop") else None}
    return None


def raster_spec(receipt: dict, root: Path, identifier: str, width: int, *, resolution_evidence: dict | None = None, treatment: dict | None = None) -> dict:
    if not receipt:
        raise ValueError("missing-route-raster-binding")
    if receipt["page"] != 1 or receipt["widthMm"] != width:
        raise ValueError("raster-binding-page-or-width-mismatch")
    binding = checked(Path(receipt["path"]), receipt["sha256"], root)
    sources = [binding]
    if receipt.get("originPdf"):
        sources.append(checked(Path(receipt["originPdf"]), receipt["originPdfSha256"], root))
    clip = receipt["clip"]
    cw, ch = clip[2]-clip[0], clip[3]-clip[1]
    if min(cw, ch) <= 0 or min(clip) < 0 or any(
            edge > size for edge, size in zip(clip[2:], receipt["pixels"])):
        raise ValueError("invalid-raster-binding-crop")
    dpi = cw*25.4/width
    grade = dpi_grade(dpi)
    if resolution_evidence is not None:
        resolution_evidence.update(effectiveDpi=dpi, grade=grade)
    if grade == "red":
        raise ValueError("bitmap-effective-dpi-under-150")
    from journal_pdf.editorial import EXPORT_PAD
    clip, masks, placement_width = placement(receipt, treatment, width, grade)
    cw, ch = clip[2]-clip[0], clip[3]-clip[1]
    target = placement_width*72/25.4
    ink_width = target-2*EXPORT_PAD
    ink_height = ink_width*ch/cw
    placed_dpi = cw*72/ink_width
    if dpi_grade(placed_dpi) == 'red':
        raise ValueError('bitmap-effective-dpi-under-150')
    if resolution_evidence is not None:
        resolution_evidence.update(placedDpi=placed_dpi, placementWidthMm=placement_width)
    return {"version": 1, "id": identifier, "author": "trial", "kind": "scene", "sources": sources,
            "width_pt": target, "height_pt": ink_height+2*EXPORT_PAD,
            "policy": {"column": "single", "design_font_size_pt": 8,
                       "bitmap_resolution": {"effectiveDpi": dpi, "grade": grade, "placedDpi": placed_dpi}},
            "assets": [{"id": "bitmap", "path": binding["path"], "source_kind": "raster", "clip": clip,
                        "gray": True, **({"masks": masks, "approved_empty_regions": masks, "reviewed_non_content_masks": True} if masks else {}),
                        "target": [EXPORT_PAD, EXPORT_PAD, target-EXPORT_PAD, ink_height+EXPORT_PAD]}]}


def vector_spec(decision: dict, root: Path, prepared: dict | None, identifier: str, route: str) -> dict:
    """Reuse an existing semantic specification only when its source and page are bound."""
    bound = decision.get("boundSpec")
    if not bound:
        raise ValueError("missing-bound-vector-layout-semantics")
    path = Path(bound["path"])
    checked(path, bound["sha256"], root)
    spec = read(path)
    if (spec.get("kind") == "chart") != (route == "chart-60mm-8pt"):
        raise ValueError("bound-spec-route-mismatch")
    expected = prepared["sha256"] if prepared else decision.get("evidence", {}).get("sha256")
    sources = spec.get("sources", [])
    for source in sources:
        checked(root / source["path"], source["sha256"], root)
    if not expected or not any(source["sha256"] == expected for source in sources):
        raise ValueError("bound-spec-source-mismatch")
    if prepared and prepared["page"] > 1:
        page = prepared["page"] - 1
        uses_page = [asset for asset in spec.get("assets", []) if asset.get("path") == prepared["path"]]
        if uses_page:
            page_ok = all(asset.get("page", 0) == page for asset in uses_page)
        else:
            page_ok = spec.get("source") == prepared["path"] and spec.get("page", 0) == page
        if not page_ok:
            raise ValueError("bound-spec-page-mismatch")
    spec.update(id=identifier, author="trial")
    spec["policy"] = spec.get("policy", {}) | {"design_font_size_pt": 8}
    return spec


def native_spec(prepared: dict | None, root: Path, route: str, *, preserve_skeleton=False, chart_review: dict | None = None) -> dict:
    if not prepared or prepared["previewCrop"]:
        raise ValueError("native-pdf-page-or-crop-unverified")
    from journal_pdf.ingest_native import pdf_pages
    from native_chart_binding import chart_spec
    from native_flow_binding import compact_flow_spec, flow_spec

    if preserve_skeleton:
        page = pdf_pages(root / prepared["path"],None,write_preview=False)[prepared["page"]-1]
    else:
        with TemporaryDirectory() as temp:
            page = pdf_pages(root / prepared["path"], Path(temp))[prepared["page"]-1]
    if route == "chart-60mm-8pt":
        from journal_pdf.fonts import FontRegistry
        profile = os.environ.get("JFW_ROUTE_FONT_PROFILE")
        if not profile:
            raise ValueError("native-chart-font-profile-required")
        if chart_review is not None:
            checked(root / prepared["path"],prepared["sha256"],root)
            if (chart_review.get("source_sha256")!=prepared["sha256"]
                    or chart_review.get("source_page")!=prepared["page"]):
                raise ValueError("native-chart-review-source-page-mismatch")
        registry=FontRegistry(profile)
        try:
            spec = chart_spec(page,registry,review=chart_review)
        finally:
            registry.close()
    else:
        if preserve_skeleton:
            spec = compact_flow_spec(page)
        else:
            try:
                spec = flow_spec(page)
            except ValueError as error:
                profile = os.environ.get("JFW_ROUTE_FONT_PROFILE")
                if str(error) != "flow-nested-container-layout-unverified" or not profile:
                    raise
                from journal_pdf.fonts import FontRegistry

                registry = FontRegistry(profile)
                try:
                    spec = flow_spec(page, registry=registry)
                finally:
                    registry.close()
    if "nested_source_layout" in spec:
        spec["nested_source_layout"].update(source_id=prepared["path"], source_sha256=prepared["sha256"],
                                            source_page=prepared["page"])
    return spec | {"version": 1, "author": "trial",
                                "sources": [{k: prepared[k] for k in ("path", "sha256", "role")}],
                                "policy": spec.get("policy", {}) | {"design_font_size_pt": 8}}


def original_svg_spec(decision: dict, article: Path, root: Path) -> dict | None:
    names = decision.get("attachments", [])
    name = decision.get("selectedAttachment") or (names[0] if len(names) == 1 else "")
    if Path(name).suffix.lower() != ".svg" or decision.get("pairing",{}).get("status") != "confirmed":
        return None
    source = article / name
    binding = checked(source,decision["evidence"]["sha256"],root)
    from native_svg_binding import matplotlib_spec
    spec = matplotlib_spec(source,binding,axes_id=decision.get("sourceAxesId"),
                           title_ref=decision.get("sourcePlotTitleRef"))
    if spec is not None:
        spec.update(version=1,author="trial",sources=[binding],
                    policy={"design_font_size_pt":8})
    return spec


def prepare(report: dict, rows: list[dict], root: Path, output: Path, excluded_articles: set[str],
            native_ids: frozenset[str] = frozenset(), *, split_word: bool = False, skeleton_ids: frozenset[str] = frozenset()) -> list[dict]:
    figures = {(a["folder"], str(f["paragraph"]), f["number"]): f for a in report["manifests"]
               for f in read(Path(a["evidence"]))["figures"]}
    article_dirs = {a["folder"]: Path(a["word"]).parent for a in report["manifests"]}
    decisions = {(r["folder"], str(r["paragraph"]), r["number"]): r for r in report["routeDecisions"]}
    output.mkdir(parents=True, exist_ok=False)
    if split_word:
        from word_panel_routes import child_routes
        panel_rows, panel_evidence = [], []
        manifest_by_article = {a["folder"]: a for a in report["manifests"]}
        verified_articles = set()
        for row in rows:
            article,_,paragraph = row["id"].split("/")
            key = article,paragraph[2:],row["figure"]
            if article in excluded_articles or row.get("finalRoute") != "review-and-split-panels":
                continue
            if decisions[key]["reason"] != "multiple-word-media":
                continue
            if article not in verified_articles:
                manifest = manifest_by_article[article]
                checked(Path(manifest["word"]),manifest["sha256"],root)
                verified_articles.add(article)
            children, routes = child_routes(article_dirs[article],[figures[key]],{row["figure"]},
                                            word=Path(manifest_by_article[article]["word"]))
            for child, decision in zip(children,routes,strict=True):
                number = child["number"]
                child_key = article,paragraph[2:],number
                if child_key in figures:
                    raise ValueError("word-panel-number-conflict")
                figures[child_key],decisions[child_key] = child,decision
                new_row = row | {"id":f"{article}/fig-{number}/{paragraph}","figure":number,
                                 "caption":child["caption"],"finalStage":decision["stage"],
                                 "finalRoute":decision.get("route")}
                panel_rows.append(new_row)
                panel_evidence.append({"row":new_row,"panel":child,"decision":decision})
        write(output / "word-panel-routing.json",panel_evidence)
        rows = panel_rows
    result = []
    for row in rows:
        route = row["finalRoute"]
        if row["finalStage"] != "route-selected" or route not in TARGET_WIDTHS or row["id"].split("/", 1)[0] in excluded_articles:
            continue
        key, _, paragraph = row["id"].split("/")
        key = key, paragraph[2:], row["figure"]
        figure, decision = figures[key], decisions[key]
        width = TARGET_WIDTHS[route]
        identifier = row["id"].replace("/", "-")
        record = {"id": identifier, "route": route, "widthMm": width,
                  "manuscript": row.get("manuscript"), "figure": row["figure"]}
        try:
            if row["figure"] != str(figure["number"]) or row["caption"] != figure["caption"]:
                raise ValueError("word-figure-identity-mismatch")
            svg = (original_svg_spec(decision, article_dirs[key[0]], root)
                   if identifier in native_ids and route == "chart-60mm-8pt" else None)
            record["intermediate"] = (None if svg is not None else
                                      intermediate(decision, root, article_dirs[key[0]]))
            if svg is not None:
                record["originalSvg"] = svg["sources"][0]
            if route == "process-raster-to-pdf":
                treatment = decision.get("rasterTreatment")
                record["rasterBinding"] = decision.get("rasterBinding")
                if isinstance(treatment, dict) and treatment.get("kind") == "citespace-burst-table" and not record["rasterBinding"]:
                    source_pdf = record["intermediate"]
                    if (not source_pdf or source_pdf.get("previewCrop")
                            or treatment.get("sourceSha256") != source_pdf["sha256"]):
                        raise ValueError("burst-table-pdf-binding-unconfirmed")
                    if not output.resolve().is_relative_to(root):
                        raise ValueError("burst-table-derived-source-must-be-inside-source-root")
                    record["rasterBinding"] = rasterize_single_pdf(
                        root / source_pdf["path"], source_pdf["sha256"], source_pdf["page"], output, width,
                    )
                    treatment = treatment | {"sourceSha256": record["rasterBinding"]["sha256"]}
                record["rasterResolution"] = {}
                spec = raster_spec(record["rasterBinding"], root, identifier, width,
                                   resolution_evidence=record["rasterResolution"], treatment=treatment)
            elif route=="flowchart-80mm-8pt" and (identifier in skeleton_ids or decision.get("nativeLayout") in ("preserve-skeleton","compact-topology")):
                spec = native_spec(record["intermediate"],root,route,preserve_skeleton=True) | {"id":identifier}
                record["nativeLayout"]="compact-topology"
            elif identifier in native_ids:
                spec = (svg if svg is not None else native_spec(record["intermediate"], root, route, chart_review=decision.get("nativeChartReview"))) | {"id": identifier}
            else:
                spec = vector_spec(decision, root, record["intermediate"], identifier, route)
            policy = spec["policy"]
            mode = decision.get("column", policy.get("column", "auto" if route == "flowchart-80mm-8pt" else "single"))
            max_width = decision.get("maxWidthMm", policy.get("maxWidthMm", 80 if mode == "single" else 160))
            policy.update(strict_route=route,column=mode,targetWidthMm=width,maxWidthMm=max_width)
            spec["articleId"] = key[0]
            if "widthGroup" in decision:
                spec["widthGroup"] = decision["widthGroup"]
            from journal_pdf.journal_rules import column_tiers
            column_tiers(mode,spec,spec["kind"])
            record.update(column=mode,targetWidthMm=width,maxWidthMm=max_width)
            path = output / f"{identifier}.json"
            write(path, spec)
            with path.open("rb") as stream:
                spec_hash = file_digest(stream, "sha256").hexdigest()
            record |= {"status": "ready", "render": {"number": row["figure"],
                       "sourceRoot": str(root), "spec": {"path": str(path), "sha256": spec_hash}}}
        except (OSError, ValueError) as error:
            record |= {"status": "blocked", "reason": str(error)}
        result.append(record)
    write(output / "route-spec-receipt.json", result)
    with (output / "raster-dpi-red.csv").open("w", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["id", "manuscript", "figure", "grade", "effectiveDpi", "reason"])
        for row in result:
            resolution = row.get("rasterResolution", {})
            if resolution.get("grade") == "red":
                writer.writerow([row["id"], row["manuscript"], row["figure"], "red",
                                 resolution["effectiveDpi"], row["reason"]])
    return result


if __name__ == "__main__":
    report_path, table_path, root_path, output_path = map(Path, sys.argv[1:5])
    with table_path.open(encoding="utf-8-sig", newline="") as stream:
        exclusions = set(arg for arg in sys.argv[5:] if not arg.startswith(("native=","skeleton=")) and arg!="split-word")
        native_ids = frozenset(arg.removeprefix("native=") for arg in sys.argv[5:] if arg.startswith("native="))
        prepare(read(report_path), list(csv.DictReader(stream)), root_path.resolve(), output_path.resolve(),
                exclusions, native_ids, split_word="split-word" in sys.argv[5:],
                skeleton_ids=frozenset(arg.removeprefix("skeleton=") for arg in sys.argv[5:] if arg.startswith("skeleton=")))
