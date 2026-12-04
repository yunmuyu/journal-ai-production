"""Source-hashed PDF intermediates for deterministic figure pairing."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from time import perf_counter
from zipfile import ZipFile

OFFICE = {".pptx", ".vsdx", ".emf", ".wmf", ".xlsx", ".xls"}


@contextmanager
def office_stage(source: Path, stage: str):
    logger = logging.getLogger(__name__)
    logger.debug("Office conversion %s: %s", source.name, stage)
    try:
        yield
    except Exception as error:
        hresult = getattr(error, "hresult", None)
        info = getattr(error, "excepinfo", None)
        diagnostic = {"stage": stage, "errorType": type(error).__name__,
                      "hresult": f"0x{hresult & 0xFFFFFFFF:08X}" if isinstance(hresult, int) else None,
                      "message": str(error)}
        if info:
            diagnostic["comSource"] = info[1]
            diagnostic["comDescription"] = info[2]
            diagnostic["comScode"] = f"0x{info[5] & 0xFFFFFFFF:08X}" if isinstance(info[5], int) else None
        error.office_diagnostic = diagnostic
        logger.warning("Office conversion %s: %s", source.name, json.dumps(diagnostic, ensure_ascii=False))
        raise


def svg_pdf(data: bytes, output: Path) -> None:
    from cairosvg.surface import PDFSurface
    from tinycss2 import parse_component_value_list, serialize
    from defusedxml.ElementTree import fromstring
    from xml.etree.ElementTree import tostring

    def embedded_only(url: str, resource_type: str) -> bytes:
        from cairosvg.url import fetch

        if not url.startswith("data:"):
            raise ValueError("SVG external resources are unavailable")
        return fetch(url, resource_type)

    if b"light-dark(" in data or b"var(" in data:
        def light_mode(tokens):
            converted = []
            for token in tokens:
                name = getattr(token, "lower_name", None)
                if name in {"light-dark", "var"}:
                    separator = next((i for i, arg in enumerate(token.arguments)
                                      if arg.type == "literal" and arg.value == ","), None)
                    if name == "light-dark":
                        converted.extend(light_mode(token.arguments[:separator]))
                    elif separator is not None and serialize(token.arguments[:separator]).strip() in {
                        "--ge-adaptive-bg", "--ge-dark-color",
                    }:
                        converted.extend(light_mode(token.arguments[separator + 1:]))
                    else:
                        converted.append(token)
                else:
                    if hasattr(token, "content"):
                        token.content = light_mode(token.content)
                    converted.append(token)
            return converted

        tree = fromstring(data)
        for node in tree.iter():
            for name, value in list(node.attrib.items()):
                if "light-dark(" in value or "var(" in value:
                    node.set(name, serialize(light_mode(parse_component_value_list(value))).strip())
            if node.tag.endswith("}style") and node.text and ("light-dark(" in node.text or "var(" in node.text):
                node.text = serialize(light_mode(parse_component_value_list(node.text)))
        data = tostring(tree, encoding="utf-8")
    rendered = PDFSurface.convert(bytestring=data, url_fetcher=embedded_only)
    output.write_bytes(rendered)


def powerpoint_pdf(source: Path, folder: Path) -> list[Path]:
    from win32com.client import DispatchEx

    # Only the EMF branch receives the new diagnostic handling.
    if source.suffix.lower() == ".emf":
        return emf_pdf(source, folder)
    app = DispatchEx("PowerPoint.Application")
    document = None
    try:
        app.AutomationSecurity = 3
        app.DisplayAlerts = 1
        if source.suffix.lower() == ".pptx":
            document = app.Presentations.Open(str(source), -1, 0, 0)
        else:
            document = app.Presentations.Add(0)
            slide = document.Slides.Add(1, 12)
            picture = slide.Shapes.AddPicture(str(source), 0, -1, 0, 0, -1, -1)
            document.PageSetup.SlideWidth = picture.Width
            document.PageSetup.SlideHeight = picture.Height
            picture.Left = picture.Top = 0
        output = folder / "pages.pdf"
        document.SaveAs(str(output), 32)
        return [output]
    finally:
        if document is not None:
            document.Close()
        # PowerPoint may share the user's instance. Close only our presentation.


def emf_pdf(source: Path, folder: Path) -> list[Path]:
    with office_stage(source, "powerpoint.dispatch"):
        from win32com.client import DispatchEx
        app = DispatchEx("PowerPoint.Application")
    document = None
    try:
        with office_stage(source, "powerpoint.settings"):
            app.AutomationSecurity = 3
            app.DisplayAlerts = 1
        with office_stage(source, "powerpoint.presentation-add"):
            document = app.Presentations.Add(0)
        with office_stage(source, "powerpoint.slide-add"):
            slide = document.Slides.Add(1, 12)
        # Office can reject existing files at the long Word evidence path.
        # AddPicture embeds the bytes (LinkToFile=0), so the copy can then go away.
        with TemporaryDirectory(prefix="jfw-emf-") as temporary:
            staged = Path(temporary) / "source.emf"
            with office_stage(source, "powerpoint.stage-emf"):
                copyfile(source, staged)
            with office_stage(source, "powerpoint.add-picture"):
                picture = slide.Shapes.AddPicture(str(staged), 0, -1, 0, 0, -1, -1)
        with office_stage(source, "powerpoint.page-size-and-position"):
            document.PageSetup.SlideWidth = picture.Width
            document.PageSetup.SlideHeight = picture.Height
            picture.Left = picture.Top = 0
        output = folder / "pages.pdf"
        with office_stage(source, "powerpoint.save-as-pdf"):
            document.SaveAs(str(output), 32)
        return [output]
    finally:
        if document is not None:
            try:
                with office_stage(source, "powerpoint.close"):
                    document.Close()
            except Exception:
                pass  # Cleanup never replaces the conversion failure.


def visio_pdf(source: Path, folder: Path) -> tuple[list[Path], str]:
    from pywintypes import com_error
    from win32com.client import DispatchEx

    output = folder / "pages.pdf"
    app = document = None
    try:
        with office_stage(source, "visio.dispatch"):
            app = DispatchEx("Visio.InvisibleApp")
        with office_stage(source, "visio.alert-response"):
            app.AlertResponse = 7
        with office_stage(source, "visio.open-ex"):
            document = app.Documents.OpenEx(str(source), 2 | 64 | 128)
        with office_stage(source, "visio.export-fixed-format"):
            document.ExportAsFixedFormat(1, str(output), 1, 0)
        return [output], "visio-com"
    except com_error:
        with ZipFile(source) as archive:
            embedded = [name for name in archive.namelist() if name.startswith("visio/media/")
                        and name.lower().endswith((".svg", ".svg+xml"))]
            if len(embedded) != 1:
                return [], "visio-no-unique-embedded-svg"
            with office_stage(source, "visio.embedded-svg"):
                svg_pdf(archive.read(embedded[0]), output)
            return [output], "visio-embedded-svg"
    finally:
        if document is not None:
            try:
                with office_stage(source, "visio.close"):
                    document.Close()
            except (com_error, AttributeError):
                pass
        if app is not None:
            try:
                with office_stage(source, "visio.quit"):
                    app.Quit()
            except (com_error, AttributeError):
                pass


def excel_pdf(source: Path, folder: Path) -> list[Path]:
    from win32com.client import DispatchEx

    excel = DispatchEx("Excel.Application")
    book = None
    powerpoint = None
    outputs = []
    try:
        excel.AutomationSecurity = 3
        excel.DisplayAlerts = False
        book = excel.Workbooks.Open(str(source), 0, True)
        for chart in book.Charts:
            output = folder / f"chart-{len(outputs) + 1}.pdf"
            chart.ExportAsFixedFormat(0, str(output))
            outputs.append(output)
        for sheet in book.Worksheets:
            for item in sheet.ChartObjects():
                if powerpoint is None:
                    powerpoint = DispatchEx("PowerPoint.Application")
                    powerpoint.DisplayAlerts = 1
                item.Chart.CopyPicture(1, -4147)
                document = powerpoint.Presentations.Add(0)
                try:
                    document.PageSetup.SlideWidth = item.Width
                    document.PageSetup.SlideHeight = item.Height
                    shape = document.Slides.Add(1, 12).Shapes.PasteSpecial(2).Item(1)
                    shape.Left = shape.Top = 0
                    shape.Width, shape.Height = item.Width, item.Height
                    output = folder / f"chart-{len(outputs) + 1}.pdf"
                    document.SaveAs(str(output), 32)
                    outputs.append(output)
                finally:
                    document.Close()
        return outputs
    finally:
        if book is not None:
            book.Close(False)
        excel.Quit()


def convert(source: Path, folder: Path) -> tuple[list[Path], str]:
    suffix = source.suffix.lower()
    if suffix == ".svg":
        output = folder / "vector.pdf"
        svg_pdf(source.read_bytes(), output)
        return [output], "cairosvg"
    if suffix in OFFICE and os.name != "nt":
        raise ValueError("office_source_requires_windows: Office COM 取源需在 Windows 工作机完成。")
    if suffix == ".vsdx":
        return visio_pdf(source, folder)
    if suffix in {".xls", ".xlsx"}:
        return excel_pdf(source, folder), "excel-com"
    if suffix in OFFICE:
        return powerpoint_pdf(source, folder), "powerpoint-com"
    return [], "unsupported"


def cached_preview(source: Path, cache: Path) -> dict:
    """Reuse only validated file bytes and record backend and timings."""
    import pymupdf

    started = perf_counter()
    data_hash = sha256(source.read_bytes()).hexdigest()
    engine_hash = sha256(Path(__file__).read_bytes()).hexdigest()
    key = sha256(f"{source.suffix.lower()}:{data_hash}:{engine_hash}".encode()).hexdigest()
    destination = cache / key
    meta = destination / "receipt.json"
    if meta.is_file():
        try:
            receipt = json.loads(meta.read_text(encoding="utf-8"))
            if (receipt["sourceSha256"] == data_hash and receipt["pdfs"] and all(
                row["name"] == "preview.pdf" and
                sha256((destination / row["name"]).read_bytes()).hexdigest() == row["sha256"]
                for row in receipt["pdfs"]
            )):
                return receipt | {"cacheHit": True, "conversionSeconds": 0,
                                  "lookupSeconds": round(perf_counter() - started, 4)}
        except (OSError, ValueError, KeyError, TypeError):
            pass
    cache.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="jfw-preview-", dir=cache) as temp:
        work = Path(temp)
        pdfs, backend = convert(source, work)
        if not pdfs:
            return {"backend": backend, "sourceSha256": data_hash, "cacheHit": False, "pdfs": [],
                    "conversionSeconds": round(perf_counter() - started, 4)}
        combined = work / "preview.pdf"
        with pymupdf.open() as output:
            for pdf in pdfs:
                with pymupdf.open(pdf) as document:
                    output.insert_pdf(document)
            if not len(output):
                raise ValueError("Preview has no pages")
            output.save(combined)
            rows = [{"name": combined.name, "sha256": sha256(combined.read_bytes()).hexdigest(),
                     "pages": len(output), "path": str(destination / combined.name)}]
        receipt = {"backend": backend, "sourceSha256": data_hash, "pdfs": rows,
                   "cacheHit": False, "conversionSeconds": round(perf_counter() - started, 4)}
        destination.mkdir(exist_ok=True)
        os.replace(combined, destination / combined.name)
        staged = work / "receipt.json"
        staged.write_text(json.dumps(receipt, ensure_ascii=False), encoding="utf-8")
        os.replace(staged, meta)
        return receipt
