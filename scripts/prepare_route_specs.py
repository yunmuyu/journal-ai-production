"""Compile source-bound routing receipts into existing Direct PDF render inputs."""
from __future__ import annotations

import csv
from hashlib import file_digest
import json
from pathlib import Path
import sys

from PIL import Image
import pymupdf

WIDTHS = {"flowchart-80mm-8pt": 80, "chart-60mm-8pt": 60, "process-raster-to-pdf": 80}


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


def intermediate(row: dict, root: Path) -> dict | None:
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
    return None


def raster_spec(members: list[dict], root: Path, identifier: str, width: int) -> dict:
    if len(members) != 1:
        raise ValueError("bitmap-panel-scope-unverified")
    member = members[0]
    path = Path(member["source"])
    binding = checked(path, member["sha256"], root)
    with Image.open(path) as image:
        w, h = image.size
    l, t, r, b = member.get("crop") or [0, 0, 0, 0]
    clip = [round(l*w), round(t*h), round((1-r)*w), round((1-b)*h)]
    cw, ch = clip[2]-clip[0], clip[3]-clip[1]
    if min(clip) < 0 or clip[2] > w or clip[3] > h or min(cw, ch) <= 0:
        raise ValueError("invalid-word-crop")
    if cw*25.4/width < 300:
        raise ValueError("bitmap-effective-dpi-under-300")
    from journal_pdf.editorial import EXPORT_PAD
    target = width*72/25.4
    ink_width = target-2*EXPORT_PAD
    ink_height = ink_width*ch/cw
    return {"version": 1, "id": identifier, "author": "trial", "kind": "scene", "sources": [binding],
            "width_pt": target, "height_pt": ink_height+2*EXPORT_PAD,
            "policy": {"column": "single", "design_font_size_pt": 8},
            "assets": [{"id": "bitmap", "path": binding["path"], "source_kind": "raster", "clip": clip,
                        "gray": True, "target": [EXPORT_PAD, EXPORT_PAD, target-EXPORT_PAD, ink_height+EXPORT_PAD]}]}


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
    spec["policy"] = spec.get("policy", {}) | {"column": "single", "design_font_size_pt": 8}
    return spec


def prepare(report: dict, rows: list[dict], root: Path, output: Path, excluded_articles: set[str]) -> list[dict]:
    figures = {(a["folder"], str(f["paragraph"])): f for a in report["manifests"]
               for f in read(Path(a["evidence"]))["figures"]}
    decisions = {(r["folder"], str(r["paragraph"])): r for r in report["routeDecisions"]}
    output.mkdir(parents=True, exist_ok=False)
    result = []
    for row in rows:
        route = row["finalRoute"]
        if row["finalStage"] != "route-selected" or route not in WIDTHS or row["id"].split("/", 1)[0] in excluded_articles:
            continue
        key, _, paragraph = row["id"].split("/")
        key = key, paragraph[2:]
        figure, decision = figures[key], decisions[key]
        width = WIDTHS[route]
        identifier = row["id"].replace("/", "-")
        record = {"id": identifier, "route": route, "widthMm": width}
        try:
            if row["figure"] != str(figure["number"]) or row["caption"] != figure["caption"]:
                raise ValueError("word-figure-identity-mismatch")
            record["intermediate"] = intermediate(decision, root)
            spec = (raster_spec(figure["members"], root, identifier, width) if route == "process-raster-to-pdf"
                    else vector_spec(decision, root, record["intermediate"], identifier, route))
            spec["policy"]["strict_route"] = route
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
    return result


if __name__ == "__main__":
    report_path, table_path, root_path, output_path = map(Path, sys.argv[1:5])
    with table_path.open(encoding="utf-8-sig", newline="") as stream:
        prepare(read(report_path), list(csv.DictReader(stream)), root_path.resolve(), output_path.resolve(), set(sys.argv[5:]))
