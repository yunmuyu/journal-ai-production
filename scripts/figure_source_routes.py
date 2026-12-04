"""Collect source evidence and prevent lossy routing when evidence conflicts."""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from struct import error as StructError, unpack_from
from zipfile import BadZipFile, ZipFile
from figure_route_queue import PANEL, canvas_features, queue_for

PHASH_MAX = 20
TEMPLATE_MIN = .72

RASTER = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff", ".gif", ".webp"}
OFFICE_PARTS = {".pptx": r"ppt/slides/slide\d+\.xml", ".vsdx": r"visio/pages/page\d+\.xml"}
SUPPORTED = RASTER | set(OFFICE_PARTS) | {".pdf", ".svg", ".emf", ".wmf", ".xlsx", ".xls"}
OTHER_EDITABLE = {".docx", ".ppt", ".vsd", ".ai", ".eps", ".xls", ".xlsx"}
FIGURE_NAME = re.compile(r"^图\s*(\d+)(?=$|[ _－-])")


def classify(path: Path) -> tuple[str, dict]:
    """Check contents to distinguish vector-capable files from raster carriers."""
    ext = path.suffix.lower()
    if ext in RASTER:
        from PIL import Image
        with Image.open(path) as image:
            image.verify()
            return "bitmap", {"pixels": list(image.size)}
    if ext in OFFICE_PARTS:
        with ZipFile(path) as archive:
            pages = sum(bool(re.fullmatch(OFFICE_PARTS[ext], name)) for name in archive.namelist())
        return ("office-container" if pages else "invalid-source"), {"pages": pages}
    if ext in {".xlsx", ".xls"}:
        return "workbook-chart-source", {}
    if ext == ".emf":
        data = path.read_bytes()
        valid = unpack_from("<I", data)[0] == 1 and data[40:44] == b" EMF"
        return ("embedded-metafile" if valid else "invalid-source"), {}
    if ext == ".wmf":
        data = path.read_bytes()
        offset = 22 if data.startswith(b"\xd7\xcd\xc6\x9a") else 0
        kind, header = unpack_from("<HH", data, offset)
        return ("embedded-metafile" if kind in (1, 2) and header == 9 else "invalid-source"), {}
    if ext == ".pdf":
        import pymupdf
        with pymupdf.open(path) as doc:
            if doc.needs_pass or not len(doc):
                return "invalid-source", {}
            page_types = []
            raster_pixels = []
            for page in doc:
                # Ignore invisible OCR and page-sized backgrounds when detecting vector ink.
                paint = [entry for entry in page.get_bboxlog()
                         if entry[0] != "ignore-text" and not pymupdf.Rect(entry[1]).is_empty]
                images = any(kind == "fill-image" for kind, _ in paint)
                vector = any(
                    kind in {"fill-text", "stroke-text", "stroke-path"} or
                    (kind == "fill-path" and not pymupdf.Rect(bounds).contains(page.rect))
                    for kind, bounds in paint
                )
                page_types.append("mixed" if vector and images else "vector" if vector else "raster" if images else "unknown")
                if images and not vector:
                    objects = page.get_image_info()
                    if len(objects) == 1:
                        raster_pixels.append([objects[0]["width"], objects[0]["height"]])
        kind = "pdf-" + page_types[0] if len(set(page_types)) == 1 else "pdf-mixed"
        details = {"pages": len(page_types), "pageKinds": page_types}
        if len(page_types) == len(raster_pixels) == 1:
            details["pixels"] = raster_pixels[0]
        return kind, details
    return "unverified-source", {}


def inspect_source(path: Path) -> dict:
    """Keep malformed or unsupported originals visible to the routing decision."""
    try:
        kind, details = classify(path)
        return {"kind": kind, "sha256": sha256(path.read_bytes()).hexdigest(), **details}
    except ImportError:
        return {"kind": "inspection-unavailable"}
    except (RuntimeError, OSError, ValueError, BadZipFile, StructError):
        return {"kind": "invalid-source"}


def preferred_attachment(paths: list[Path], member: dict, cache: Path | None, references: list[str]):
    """Resolve competing same-number sources by verified content within each tier."""
    tiers = {"editable-svg": 0, "pdf-vector": 0, "embedded-metafile": 0, "pdf-mixed": 0,
             "office-container": 1, "workbook-chart-source": 1, "bitmap": 2, "pdf-raster": 2}
    evidence = []
    for path in paths:
        source = inspect_source(path)
        if path.suffix.lower() == ".svg":
            from defusedxml.ElementTree import parse
            from xml.etree.ElementTree import ParseError
            try:
                tags = {node.tag.rsplit("}", 1)[-1] for node in parse(path).iter()}
                if tags & {"path", "rect", "line", "polygon", "ellipse", "circle", "text"} and "image" not in tags:
                    source["kind"] = "editable-svg"
            except (OSError, ValueError, ParseError):
                pass
        evidence.append((path, source))
    for tier in range(3):
        hits = []
        for path, source in evidence:
            if tiers.get(source["kind"]) != tier:
                continue
            pairing = content_pairing(path, source, member, cache=cache, references=references)
            if pairing["status"] == "confirmed":
                hits.append((path, source, pairing))
        distinct = {(row[1].get("sha256"), row[2].get("sourcePage")) for row in hits}
        if hits:
            return hits[0] if len(distinct) == 1 else None
    return None


def native_panel_labels(path: Path, page: int) -> list[str]:
    if path.suffix.lower() != ".pdf":
        return []
    import pymupdf
    with pymupdf.open(path) as document:
        text = document[page].get_text()
    return sorted({label.lower().replace("（", "(").replace("）", ")").replace(" ", "")
                   for label in PANEL.findall(text)})


def comparison_image(path: Path, page_number: int = 0, *, trim_pdf: bool = True):
    """Decode a single page/image without changing its visible crop."""
    from PIL import Image

    if path.suffix.lower() == ".pdf":
        import pymupdf
        with pymupdf.open(path) as doc:
            page = doc[page_number]
            clip = pymupdf.Rect()
            for kind, bounds in page.get_bboxlog():
                rect = pymupdf.Rect(bounds)
                if kind == "ignore-text" or (kind == "fill-path" and rect.contains(page.rect)):
                    continue
                clip |= rect
            clip &= page.rect
            if clip.is_empty or not trim_pdf:
                clip = page.rect
            scale = 512 / max(clip.width, clip.height)
            pixmap = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip)
            with BytesIO(pixmap.tobytes("png")) as buffer, Image.open(buffer) as image:
                return image.convert("RGBA")
    if path.suffix.lower() in RASTER:
        with Image.open(path) as image:
            try:
                image.thumbnail((800, 800))
                return image.convert("RGBA")
            except MemoryError:
                return None
    if path.suffix.lower() == ".svg":
        from cairosvg.surface import PNGSurface

        def local_only(_url: str, _resource_type: str) -> bytes:
            raise ValueError("External SVG resources are unavailable for pairing")

        rendered = PNGSurface.convert(bytestring=path.read_bytes(), output_width=384, url_fetcher=local_only)
        with BytesIO(rendered) as buffer, Image.open(buffer) as image:
            return image.convert("RGBA")
    return None


def compare_images(left, right, local: bool, *, locate_crop: bool = False) -> dict:
    """Use pHash for full canvases and OpenCV for a bounded local search."""
    import cv2
    import imagehash
    import numpy as np
    from PIL import Image, ImageChops

    def tight(image):
        white = Image.new("RGBA", image.size, "white")
        ink = Image.alpha_composite(white, image).convert("L")
        bounds = ImageChops.difference(ink, white.convert("L")).point(lambda value: 255 if value > 12 else 0).getbbox()
        return ink.crop(bounds) if bounds else ink

    left, right = tight(left), tight(right)
    if min(left.size + right.size) < 8 or any(image.getextrema()[0] == image.getextrema()[1] for image in (left, right)):
        return {"status": "unconfirmed", "method": "insufficient-visual-detail"}
    aspect_delta = abs(left.width * right.height / (right.width * left.height) - 1)
    distance = int(imagehash.phash(left, hash_size=16) - imagehash.phash(right, hash_size=16))
    evidence = {"phashDistance": distance, "hashBits": 256, "aspectDelta": round(aspect_delta, 4)}
    if distance <= PHASH_MAX and not locate_crop:
        return {"status": "confirmed", "method": "perceptual-hash", **evidence}
    if local and min(left.size + right.size) >= 16:
        left.thumbnail((512, 512))
        search, template = np.asarray(left), np.asarray(right)
        best = (0.0, None)
        if float(template.std()) >= 8:
            limit = min(left.width / right.width, left.height / right.height)
            scales = {*np.linspace(.25 * limit, limit, 25), min(1, limit)}
            for factor in sorted(scales):
                width, height = round(right.width * factor), round(right.height * factor)
                if min(width, height) < 16:
                    continue
                sample = cv2.resize(template, (width, height), interpolation=cv2.INTER_AREA)
                _, score, _, (x, y) = cv2.minMaxLoc(cv2.matchTemplate(search, sample, cv2.TM_CCOEFF_NORMED))
                if score > best[0]:
                    best = (score, [x, y, x + width, y + height])
        score, bounds = best
        if score >= (0.92 if locate_crop else TEMPLATE_MIN) and bounds:
            matched = left.crop(tuple(bounds))
            local_distance = int(imagehash.phash(matched, hash_size=16) - imagehash.phash(right, hash_size=16))
            box = [value / (left.width if index % 2 == 0 else left.height) for index, value in enumerate(bounds)]
            return {"status": "confirmed", "method": "opencv-template", "templateScore": round(score, 4),
                    "phashDistance": local_distance, "previewCrop": box}
        evidence["templateScore"] = round(score, 4)
    if distance <= PHASH_MAX:
        return {"status": "confirmed", "method": "perceptual-hash", **evidence}
    return {"status": "unconfirmed", "method": "visual-match-below-threshold", **evidence}


def text_pairing(candidate: Path, page: int, references: list[str]) -> dict:
    """Require distinctive native text corroborated by the caption or referring prose."""
    def normalized(value):
        return re.sub(r"[^\w\u3400-\u9fff]", "", value.lower())

    try:
        if candidate.suffix.lower() == ".svg":
            from defusedxml.ElementTree import parse
            words = ["".join(node.itertext()) for node in parse(candidate).iter()
                     if node.tag.endswith("}text")]
        elif candidate.suffix.lower() == ".pdf":
            import pymupdf
            with pymupdf.open(candidate) as document:
                words = document[page].get_text().splitlines()
        else:
            return {}
    except (ImportError, OSError, RuntimeError, ValueError):
        return {}
    caption, *mentions = map(normalized, references)
    labels = {normalized(word) for word in words}
    matches = sorted((label for label in labels if len(label) >= 4 and not label.isdecimal()
                      and (label in caption or any(label in mention for mention in mentions))), key=lambda s: (-len(s), s))
    distinct = [label for i, label in enumerate(matches) if not any(label in old for old in matches[:i])]
    anchored = any(len(label) >= 6 and label in caption for label in distinct)
    if len(distinct) >= 2 or anchored:
        return {"status": "confirmed", "method": "native-text-overlap", "matchedLabels": distinct[:12]}
    return {}


def content_pairing(candidate: Path, source: dict, member: dict, page_number: int | None = None,
                    cache: Path | None = None, references: list[str] | None = None) -> dict:
    """Confirm exact content and record approximate visual cues for review."""
    if source.get("pages", 1) == 1 and source.get("sha256") and source["sha256"] == member.get("sha256"):
        return {"status": "confirmed", "method": "identical-bytes"}
    if cache is not None:
        from figure_preview_cache import OFFICE, cached_preview

        conversions = []
        word_path = Path(member["source"])
        try:
            if candidate.suffix.lower() in OFFICE | {".svg"}:
                receipt = cached_preview(candidate, cache)
                conversions.append(receipt)
                if not receipt["pdfs"]:
                    return {"status": "unconfirmed", "method": "attachment-conversion-unavailable",
                            "conversions": conversions}
                candidate = Path(receipt["pdfs"][0]["path"])
                source = inspect_source(candidate)
            if word_path.suffix.lower() in {".emf", ".wmf", ".svg"}:
                receipt = cached_preview(word_path, cache)
                conversions.append(receipt)
                if not receipt["pdfs"]:
                    return {"status": "unconfirmed", "method": "word-conversion-unavailable",
                            "conversions": conversions}
                member = member | {"source": receipt["pdfs"][0]["path"]}
                word_path = Path(member["source"])
                if receipt["pdfs"][0]["pages"] != 1:
                    return {"status": "unconfirmed", "method": "word-conversion-not-single-page",
                            "conversions": conversions}
        except Exception as error:
            failure = {"status": "unconfirmed", "method": "conversion-unavailable",
                       "conversionError": type(error).__name__, "conversions": conversions}
            if diagnostic := getattr(error, "office_diagnostic", None):
                failure["conversionDiagnostic"] = diagnostic
            return failure
        if conversions:
            return content_pairing(candidate, source, member, references=references) | {"conversions": conversions}
    if page_number is None and source.get("pages", 1) != 1 and candidate.suffix.lower() == ".pdf":
        rows = [content_pairing(candidate, source, member, page, references=references) | {"sourcePage": page + 1}
                for page in range(source["pages"])]
        hits = [row for row in rows if row["status"] == "confirmed"]
        if len(hits) == 1:
            return hits[0]
        return {"status": "unconfirmed", "method": "source-page-not-unique",
                "matchingPages": [row["sourcePage"] for row in hits]}
    if source["kind"] == "office-container" and member.get("sha256"):
        prefix = "ppt/media/" if candidate.suffix.lower() == ".pptx" else "visio/media/"
        try:
            with ZipFile(candidate) as archive:
                matches = [info.filename for info in archive.infolist()
                           if info.filename.startswith(prefix) and not info.is_dir()
                           and info.file_size == member.get("size")
                           and sha256(archive.read(info)).hexdigest() == member["sha256"]]
        except (OSError, RuntimeError, BadZipFile):
            return {"status": "unconfirmed", "method": "office-media-unavailable"}
        if matches:
            return {"status": "unconfirmed", "method": "same-office-media-page-content-unproven",
                    "matchingMedia": sorted(matches)}
    if source["kind"] not in {"bitmap", "pdf-vector", "pdf-raster", "pdf-mixed", "editable-svg"}:
        return {"status": "unconfirmed", "method": "no-comparable-preview"}
    crop = member.get("crop", ())
    try:
        left = comparison_image(candidate, page_number or 0)
        right = comparison_image(Path(member["source"]), trim_pdf=not any(crop))
    except (ImportError, RuntimeError, OSError, ValueError):
        return {"status": "unconfirmed", "method": "preview-unavailable"}
    if left is None or right is None:
        return {"status": "unconfirmed", "method": "no-comparable-preview"}

    if any(crop):
        if len(crop) != 4 or min(crop) < 0 or crop[0] + crop[2] >= 1 or crop[1] + crop[3] >= 1:
            return {"status": "unconfirmed", "method": "unsupported-word-crop"}
        width, height = right.size
        right = right.crop((round(width * crop[0]), round(height * crop[1]),
                            round(width * (1 - crop[2])), round(height * (1 - crop[3]))))
        if not right.width or not right.height:
            return {"status": "unconfirmed", "method": "unsupported-word-crop"}
    try:
        match = compare_images(left, right, local=bool(any(crop) or page_number is not None),
                               locate_crop=bool(any(crop) and source["kind"] == "bitmap")) | {"wordCrop": list(crop)}
        if match["status"] != "confirmed" and references and source["kind"] in {"pdf-vector", "pdf-mixed", "editable-svg"}:
            match |= text_pairing(candidate, page_number or 0, references)
        return match
    except ImportError:
        return {"status": "unconfirmed", "method": "pairing-dependencies-unavailable"}


def plan_routes(folder: Path, figures: list[dict], svg_hints: list[dict], cache: Path | None = None,
                *, word_only: bool = False) -> list[dict]:
    """Prefer corroborated vectors and keep unverified semantic choices in review."""
    attachments = defaultdict(list)
    combined = defaultdict(list)
    for path in (() if word_only else folder.rglob("*")):
        if (path.suffix.lower() not in SUPPORTED | OTHER_EDITABLE or path.name.startswith((".", "~"))
                or not path.is_file() or not path.resolve().is_relative_to(folder)):
            continue
        if path.parent == folder and path.suffix.lower() == ".docx":
            continue  # The batch entry has already identified the unique manuscript here.
        match = FIGURE_NAME.match(path.stem)
        if match:
            attachments[match[1]].append(path)
        # Only a leading list identifies a shared source. “图5 …示意图1”
        # names a panel of figure 5, not a source shared with figure 1.
        listing = re.match(r"^图\s*\d+(?:[ +、,，&_-]*图\s*\d+)+", path.stem)
        numbered = re.findall(r"图\s*(\d+)", listing[0]) if listing else []
        if len(numbered) > 1:
            for number in dict.fromkeys(numbered):
                combined[number].append(path.relative_to(folder).as_posix())
    counts = Counter(figure["number"] for figure in figures)
    member_counts = Counter(member.get("sha256") for figure in figures for member in figure["members"])
    vectors = {hint["number"]: hint for hint in svg_hints}
    result = []
    for figure in figures:
        number = figure["number"]
        members = figure["members"]
        candidate_paths = sorted(attachments[number])
        candidate = candidate_paths[0] if len(candidate_paths) == 1 else None
        record = {"number": number, "caption": figure["caption"], "paragraph": figure["paragraph"],
                  "wordMembers": len(members), "attachments": [p.relative_to(folder).as_posix() for p in candidate_paths],
                  "panelScope": "unconfirmed"}
        if counts[number] != 1:
            result.append(record | {"stage": "review", "reason": "conflicting-source-or-figure-number"})
            continue
        if len(members) >= 2:
            result.append(record | {"stage": "action-assigned", "reason": "multiple-word-media",
                                    "route": "review-and-split-panels"})
            continue
        word_vector = None
        if number in combined:
            record["sharedAttachmentsPendingPage"] = combined[number]
            if not candidate_paths and len(members) == 1 and figure["status"] == "ready":
                member = members[0]
                path = Path(member["source"])
                digest = member.get("sha256")
                if (digest and member_counts[digest] == 1 and not any(member.get("crop") or [])
                        and path.suffix.lower() in {".emf", ".pdf", ".svg"}):
                    inspected = inspect_source(path)
                    if (inspected.get("sha256") == digest
                            and inspected["kind"] in {"embedded-metafile", "pdf-vector", "editable-svg"}
                            and inspected.get("pages", 1) == 1):
                        word_vector = inspected
            if word_vector is None:
                result.append(record | {"stage": "review", "reason": "conflicting-source-or-figure-number"})
                continue
            record["sourceOrigin"] = "unique-word-vector"
        references = [figure["caption"], *figure.get("mentions", [])]
        selected = None
        if len(candidate_paths) > 1:
            selected = preferred_attachment(candidate_paths, members[0], cache, references) if members else None
            if selected is None:
                result.append(record | {"stage": "review", "reason": "conflicting-source-or-figure-number"})
                continue
            candidate, source, _ = selected
            record["selectedAttachment"] = candidate.relative_to(folder).as_posix()
        if word_vector is not None:
            source = word_vector
        elif selected:
            pass
        elif candidate and number in vectors and candidate.suffix.lower() == ".svg":
            source = {"kind": "editable-svg", "sha256": vectors[number]["sha256"]}
        elif candidate:
            source = inspect_source(candidate)
        elif len(members) == 1:
            source = inspect_source(Path(members[0]["source"]))
        else:
            source = {"kind": "unknown"}
        kind = source["kind"]
        route = {
            "editable-svg": "inspect-vector-source", "pdf-vector": "inspect-vector-source",
            "embedded-metafile": "convert-metafile-preserving-vector", "office-container": "inspect-office-objects",
            "workbook-chart-source": "inspect-workbook-charts",
            "bitmap": "review-bitmap-content", "pdf-raster": "review-bitmap-content",
        }.get(kind)
        if len(members) != 1 or figure["status"] != "ready":
            stage, reason = "review", "panel-or-page-pairing-unconfirmed"
        elif candidate:
            pairing = selected[2] if selected else content_pairing(candidate, source, members[0], cache=cache,
                                                                  references=references)
            record["pairing"] = pairing
            if pairing["status"] == "confirmed" and route and route != "review-bitmap-content":
                stage, reason = "source-preparation", "attachment-content-paired"
            elif pairing["status"] == "confirmed":
                stage, reason = "review", "paired-source-needs-content-route"
            else:
                stage, reason = "review", "attachment-content-pairing-unconfirmed"
        elif kind == "embedded-metafile":
            stage, reason = "source-preparation", "word-bound-metafile"
        else:
            stage, reason = "review", "bitmap-content-or-source-unconfirmed"
        paired = record.get("pairing", {})
        same_canvas = len(members) == 1 and figure["status"] == "ready" and (
            paired.get("status") == "confirmed" if candidate else True
        )
        if same_canvas:
            word_path = Path(members[0]["source"])
            preview, page = candidate or word_path, paired.get("sourcePage", 1) - 1
            if not candidate and kind == "embedded-metafile" and cache is not None:
                from figure_preview_cache import cached_preview
                try:
                    receipt = cached_preview(word_path, cache)
                    record["wordPreviewConversion"] = receipt
                    if receipt["pdfs"] and receipt["pdfs"][0]["pages"] == 1:
                        preview = Path(receipt["pdfs"][0]["path"])
                        source["previewEvidence"] = inspect_source(preview)
                except (ImportError, OSError, RuntimeError, ValueError) as error:
                    record["wordPreviewError"] = type(error).__name__
                    if diagnostic := getattr(error, "office_diagnostic", None):
                        record["wordPreviewDiagnostic"] = diagnostic
                except Exception as error:
                    if type(error).__name__ != "com_error":
                        raise
                    record["wordPreviewError"] = "com_error"
                    if diagnostic := getattr(error, "office_diagnostic", None):
                        record["wordPreviewDiagnostic"] = diagnostic
            if paired.get("conversions"):
                for receipt in paired["conversions"]:
                    if receipt.get("sourceSha256") == source.get("sha256") and receipt.get("pdfs"):
                        preview = Path(receipt["pdfs"][0]["path"])
                        rendered = inspect_source(preview)
                        kind = rendered["kind"]
                        source["previewEvidence"] = rendered
                        break
            page_kinds = source.get("previewEvidence", source).get("pageKinds", [])
            if 0 <= page < len(page_kinds):
                kind = "pdf-" + page_kinds[page]
            try:
                image = comparison_image(preview, page)
                if image is None:
                    image = comparison_image(word_path)
                features = canvas_features(image) if image is not None else {}
                labels = native_panel_labels(preview, page)
                if len(labels) >= 2:
                    features |= {"panelBand": True, "nativePanelLabels": labels}
            except (ImportError, OSError, RuntimeError, ValueError, IndexError):
                features = {}
            if word_vector is not None and kind == "pdf-raster":
                result.append(record | {"stage": "review", "reason": "word-vector-preview-is-raster",
                                        "evidence": source})
                continue
            dpi = None
            if kind in {"bitmap", "pdf-raster"}:
                from figure_raster_binding import bind_bitmap, dpi_grade
                try:
                    binding = bind_bitmap(candidate, source, paired, members[0], 80, allow_cached_pdf=kind == "pdf-raster")
                    record["rasterBinding"] = binding
                    dpi = binding["dpi"]
                    record["rasterDpiGrade"] = dpi_grade(dpi)
                except (OSError, ValueError) as error:
                    record["rasterBindingError"] = str(error)
            record["features"] = features | {"dpiAt80mm": round(dpi, 1) if dpi else None,
                                              "dpiAt160mm": round(dpi / 2, 1) if dpi else None}
            record["effectiveSourceKind"] = kind
            if features:
                stage, reason, route = queue_for(figure["caption"], kind, features, dpi, same_canvas=True)
                if stage == "review" and reason == "missing-original-chart-data":
                    stage, route = "action-assigned", "request-original-chart-data"
                elif stage == "review" and reason == "redraw-or-request-editable-source":
                    stage, route = "action-assigned", "redraw-or-request-editable-source"
                elif stage == "review" and reason == "possible-multiple-panels" and (
                    kind in {"pdf-vector", "embedded-metafile", "editable-svg"} or features.get("nativePanelLabels")
                ):
                    stage, route = "action-assigned", "review-and-split-panels"
                if stage == "route-selected":
                    record["panelScope"] = "single-no-panel-signal"
        result.append(record | {"stage": stage, "route": route, "reason": reason, "evidence": source})
    return result
