"""Extract Word figure evidence for all named manuscript folders in one pass."""
from __future__ import annotations

from collections import Counter
from importlib import import_module
from importlib.metadata import PackageNotFoundError, version
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
from time import perf_counter
from xml.etree.ElementTree import ParseError, fromstring
from zipfile import BadZipFile

from extract_docx import extract


def find_manuscripts(folder: Path) -> list[Path]:
    return [file for file in folder.glob("*.docx") if file.is_file()
            and not file.is_symlink() and not file.name.startswith("~$")]


def editable_svg_hints(folder: Path, member_counts: dict[str, int]) -> list[dict]:
    """Identify source candidates by figure number and actual SVG objects."""
    matches: dict[str, list[Path]] = {}
    for path in folder.rglob("*.svg"):
        if path.name.startswith((".", "~")) or not path.resolve().is_relative_to(folder):
            continue
        match = re.match(r"图\s*(\d+)(?=$|[ _－-])", path.stem)
        if match and match[1] in member_counts:
            matches.setdefault(match[1], []).append(path)
    hints = []
    for number, candidates in sorted(matches.items()):
        if len(candidates) != 1:
            continue
        path = candidates[0]
        try:
            data = path.read_bytes()
            if b"<!DOCTYPE" in data.upper():
                continue
            tree = fromstring(data)
        except (OSError, ParseError):
            continue
        tags = Counter(element.tag.rsplit("}", 1)[-1] for element in tree.iter())
        geometry = sum(tags[tag] for tag in ("rect", "path", "line", "circle", "ellipse", "polyline", "polygon"))
        if tree.tag != "{http://www.w3.org/2000/svg}svg" or not tags["text"] or not geometry or tags["image"]:
            continue
        hints.append({
            "number": number, "source": path.relative_to(folder).as_posix(),
            "sha256": sha256(data).hexdigest(), "textObjects": tags["text"],
            "geometryObjects": geometry, "wordMembers": member_counts[number],
            "route": "verify-vector-panels-first" if member_counts[number] > 1 else "verify-vector-source-first",
        })
    return hints


def prepare_batch(root: Path, output: Path, preview_cache: Path | None = None) -> dict:
    """Produce a complete local record and a compact list of decisions still needed."""
    from figure_source_routes import plan_routes

    started = perf_counter()
    if output.is_relative_to(root):
        raise ValueError("过程目录须放在稿件目录之外。")
    output.mkdir(parents=True, exist_ok=True)
    ready = 0
    figures = 0
    articles = 0
    reused = 0
    exceptions = []
    manifests = []
    source_hints = []
    route_decisions = []
    version = sha256()
    for script in ("prepare_figure_batch.py", "extract_docx.py", "legacy_caption.py"):
        version.update(Path(__file__).with_name(script).read_bytes())

    root_manuscripts = find_manuscripts(root)
    folders = [root] if root_manuscripts else sorted(root.iterdir())
    for folder in folders:
        if not folder.is_dir() or folder.is_symlink():
            continue
        manuscripts = root_manuscripts if folder == root else find_manuscripts(folder)
        if len(manuscripts) != 1:
            exceptions.append({"folder": folder.name, "code": "manuscript-not-unique",
                               "files": sorted(file.name for file in manuscripts)})
            continue
        manuscript = manuscripts[0]
        articles += 1
        digest = sha256(manuscript.read_bytes()).hexdigest()
        article_output = output / folder.name / version.hexdigest() / digest
        report = article_output / "word-figures.json"
        try:
            if report.is_file():
                evidence = json.loads(report.read_text(encoding="utf-8"))
                if evidence["articleHash"] != digest or any(
                    not (asset := Path(member["source"]).resolve()).is_relative_to(article_output)
                    or sha256(asset.read_bytes()).hexdigest() != member["sha256"]
                    for figure in evidence["figures"] for member in figure["members"]
                ):
                    raise ValueError("源对象提取记录与实际文件不符，请使用新的过程目录重新提取。")
                reused += 1
            else:
                evidence = extract(manuscript, article_output)
            if evidence["articleHash"] != digest or sha256(manuscript.read_bytes()).hexdigest() != digest:
                raise ValueError("Word 在提取期间有改动，请重新运行。")
        except (OSError, ValueError, KeyError, BadZipFile, ParseError) as error:
            exceptions.append({"folder": folder.name, "code": "word-extraction-failed", "message": str(error)})
            continue

        counts = Counter(figure["number"] for figure in evidence["figures"])
        member_counts = {figure["number"]: len(figure["members"]) for figure in evidence["figures"]
                         if counts[figure["number"]] == 1 and figure["members"]}
        svg_hints = editable_svg_hints(folder, member_counts)
        source_hints.extend({"folder": folder.name, **hint} for hint in svg_hints)
        route_decisions.extend({"folder": folder.name, **row}
                               for row in plan_routes(folder, evidence["figures"], svg_hints, preview_cache))
        for figure in evidence["figures"]:
            figures += 1
            if figure["status"] == "ready" and counts[figure["number"]] == 1:
                ready += 1
            else:
                exceptions.append({"folder": folder.name, "number": figure["number"],
                                   "caption": figure["caption"], "code": "review-source-pairing-or-layout"})
        exceptions.extend({"folder": folder.name, "code": issue["type"], "evidence": issue}
                          for issue in evidence["issues"])
        if not report.exists():
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=article_output, delete=False) as handle:
                json.dump(evidence, handle, ensure_ascii=False, indent=2)
                temporary = Path(handle.name)
            temporary.replace(report)
        manifests.append({"folder": folder.name, "word": str(manuscript), "sha256": digest, "evidence": str(report)})

    conversions = [entry for row in route_decisions for entry in row.get("pairing", {}).get("conversions", [])]
    conversions.extend(row["wordPreviewConversion"] for row in route_decisions if "wordPreviewConversion" in row)
    conversion_time = sum(entry["conversionSeconds"] for entry in conversions)
    elapsed = perf_counter() - started
    return {
        "articles": articles, "reusedArticles": reused, "figures": figures, "uniquelyPaired": ready,
        "manifests": manifests, "sourceHints": source_hints, "routeDecisions": route_decisions,
        "exceptions": exceptions,
        "elapsedSeconds": round(elapsed, 3), "previewConversionSeconds": round(conversion_time, 3),
        "routeWithoutConversionSeconds": round(max(0, elapsed - conversion_time), 3),
        "previewConversions": len(conversions), "previewCacheHits": sum(entry["cacheHit"] for entry in conversions),
    }


def pairing_runtime() -> dict[str, object]:
    """Check the actual interpreter before any manuscript is classified."""
    modules = {
        "Pillow": "PIL.Image",
        "PyMuPDF": "fitz",
        "numpy": "numpy",
        "opencv-python-headless": "cv2",
        "ImageHash": "imagehash",
        "CairoSVG": "cairosvg",
    }
    diagnostics: dict[str, str] = {}
    versions: dict[str, str] = {}
    for package, module in modules.items():
        try:
            imported = import_module(module)
            try:
                versions[package] = version(package)
            except PackageNotFoundError:
                versions[package] = str(getattr(imported, "__version__", "unknown"))
        except (ImportError, OSError) as error:
            diagnostics[package] = str(error)
    if diagnostics:
        raise SystemExit(
            f"pairing-runtime-unavailable: {sys.executable}: {diagnostics}. "
            "使用 --pairing-python 或 JFW_PAIRING_PYTHON 指定已按 "
            "scripts/requirements-figure-pairing.txt 配置的 Python。"
        )
    office_com_importable = False
    if sys.platform == "win32":
        try:
            import_module("win32com.client")
            office_com_importable = True
        except (ImportError, OSError):
            pass
    return {
        "python": sys.executable,
        "versions": versions,
        "officeComImportable": office_com_importable,
    }


if __name__ == "__main__":
    if len(sys.argv) < 3 or len(sys.argv[3:]) % 2:
        raise SystemExit("Usage: prepare_figure_batch.py INPUT OUTPUT [--preview-cache DIR] [--review-thumbnails DIR]")
    options = dict(zip(sys.argv[3::2], sys.argv[4::2]))
    preview_cache = Path(options["--preview-cache"]).resolve() if "--preview-cache" in options else None
    if preview_cache and preview_cache.is_relative_to(Path(sys.argv[1]).resolve()):
        raise SystemExit("预览缓存须放在稿件目录之外。")
    runtime = pairing_runtime() if options.get("--check-runtime") == "1" else None
    report = prepare_batch(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), preview_cache)
    if runtime is not None:
        report["pairingRuntime"] = runtime | {"previewCache": str(preview_cache) if preview_cache else None}
    if "--review-thumbnails" in options:
        from figure_route_review import make_review_sheets
        thumbnails = Path(options["--review-thumbnails"]).resolve()
        if thumbnails.is_relative_to(Path(sys.argv[1]).resolve()):
            raise SystemExit("核对缩略图须放在稿件目录之外。")
        report["visualReview"] = make_review_sheets(report, thumbnails)
    print(json.dumps(report, ensure_ascii=False))
    if not report["manifests"]:
        sys.exit("未能提取任何稿件。请指定直接包含唯一 Word 的作者目录，或每篇稿件分放作者子目录的批次根目录，并查看 exceptions。")
