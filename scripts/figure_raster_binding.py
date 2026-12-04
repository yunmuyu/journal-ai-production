"""Bind one production bitmap and its crop in native pixels."""
from pathlib import Path
from hashlib import file_digest, sha256
from math import isfinite
from tempfile import NamedTemporaryFile
from typing import Literal, NotRequired, TypedDict

from PIL import Image
import pymupdf


class RasterBinding(TypedDict):
    path: str
    sha256: str
    page: int
    pixels: tuple[int, int]
    clip: list[int]
    dpi: float
    widthMm: int
    originPdf: NotRequired[str]
    originPdfSha256: NotRequired[str]
    originPage: NotRequired[int]


def dpi_grade(dpi: float | None) -> Literal["green", "yellow", "red"]:
    """Classify effective source resolution at the requested print size."""
    if dpi is None or not isfinite(dpi) or dpi < 150:
        return "red"
    return "green" if dpi >= 300 else "yellow"


def embedded_bitmap(pdf: Path, page_number: int, expected: str) -> tuple[Path, str]:
    """Extract native, untransformed pixels from a verified single-image PDF cache page."""
    if sha256(pdf.read_bytes()).hexdigest() != expected:
        raise ValueError("raster-pdf-source-hash-mismatch")
    with pymupdf.open(pdf) as doc:
        if not 1 <= page_number <= len(doc):
            raise ValueError("raster-pdf-page-unverified")
        page = doc[page_number-1]
        images = page.get_image_info(xrefs=True)
        if page.rotation or len(images) != 1 or [kind for kind,_ in page.get_bboxlog()] != ["fill-image"]:
            raise ValueError("raster-pdf-page-not-single-image")
        image = images[0]
        a,b,c,d,_,_ = image["transform"]
        if not image["xref"] or image.get("has-mask") or min(a,d)<=0 or abs(b)+abs(c)>.001 or not page.rect.contains(image["bbox"]):
            raise ValueError("raster-pdf-image-transform-unverified")
        pixels = pymupdf.Pixmap(doc,image["xref"])
        if pixels.colorspace.n>3:
            pixels = pymupdf.Pixmap(pymupdf.csRGB,pixels)
        data = pixels.tobytes("png")
    digest = sha256(data).hexdigest()
    output = pdf.parent / f"native-raster-{expected[:16]}-p{page_number}-{digest}.png"
    if not output.is_file():
        with NamedTemporaryFile(dir=output.parent,delete=False) as temp:
            temp.write(data)
        Path(temp.name).replace(output)
    return output, digest


def bind_bitmap(candidate, source, pairing, member, width_mm: int, *, allow_cached_pdf: bool = False) -> RasterBinding:
    """Use a matched attachment only when its production crop is known."""
    word_crop = member.get("crop") or [0, 0, 0, 0]
    eligible = (candidate is not None and pairing.get("status") == "confirmed"
                and (not any(word_crop) or pairing.get("previewCrop")))
    use_candidate = eligible and source["kind"] == "bitmap"
    conversions = [output for receipt in pairing.get("conversions", [])
                   if receipt["sourceSha256"] == source.get("sha256")
                   for output in receipt.get("pdfs", [])]
    origin = None
    if use_candidate:
        path, digest = candidate, source["sha256"]
        bounds = pairing.get("previewCrop") or [0, 0, 1, 1]
    elif eligible and allow_cached_pdf and len(conversions) == 1:
        pdf = conversions[0]
        page = pairing.get("sourcePage", 1 if pdf["pages"] == 1 else 0)
        path, digest = embedded_bitmap(Path(pdf["path"]), page, pdf["sha256"])
        bounds = pairing.get("previewCrop") or [0, 0, 1, 1]
        origin = (pdf["path"], pdf["sha256"], page)
    else:
        path, digest = Path(member["source"]), member["sha256"]
        l, t, r, b = word_crop
        bounds = [l, t, 1-r, 1-b]
    with path.open("rb") as stream:
        if file_digest(stream,"sha256").hexdigest() != digest:
            raise ValueError("raster-binding-hash-mismatch")
        stream.seek(0)
        with Image.open(stream) as image:
            w, h = image.size
            if getattr(image, "n_frames", 1) != 1:
                raise ValueError("bitmap-page-unverified")
    if len(bounds) != 4 or not all(0 <= value <= 1 for value in bounds):
        raise ValueError("invalid-bitmap-crop")
    clip = [round(value * (w if i % 2 == 0 else h)) for i, value in enumerate(bounds)]
    cw, ch = clip[2]-clip[0], clip[3]-clip[1]
    if min(cw, ch) <= 0:
        raise ValueError("empty-bitmap-crop")
    result: RasterBinding = {"path": str(path.resolve()), "sha256": digest, "page": 1, "pixels": (w, h),
                             "clip": clip, "dpi": cw*25.4/width_mm, "widthMm": width_mm}
    if origin:
        result["originPdf"],result["originPdfSha256"],result["originPage"] = origin
    return result


def rasterize_single_pdf(
    pdf: Path, expected: str, page_number: int, output: Path, width_mm: int
) -> RasterBinding:
    """Keep an explicitly reviewed single-page table as pixels with source provenance."""
    if file_digest_from_path(pdf) != expected:
        raise ValueError("raster-pdf-source-hash-mismatch")
    with pymupdf.open(pdf) as document:
        if len(document) != 1 or page_number != 1 or document[0].rotation:
            raise ValueError("burst-table-requires-unrotated-single-pdf-page")
        page = document[0]
        if page.rect != page.mediabox or page.rect != page.cropbox:
            raise ValueError("burst-table-pdf-page-viewport-unverified")
        pixels = page.get_pixmap(dpi=360, colorspace=pymupdf.csRGB, alpha=False)
        data = pixels.tobytes("png")
    digest = sha256(data).hexdigest()
    output.mkdir(exist_ok=True)
    path = output / f"burst-table-{digest}.png"
    if not path.exists():
        with NamedTemporaryFile(dir=output, delete=False) as stream:
            stream.write(data)
            staged = Path(stream.name)
        staged.replace(path)
    return {"path": str(path.resolve()), "sha256": digest, "page": 1,
            "pixels": (pixels.width, pixels.height), "clip": [0, 0, pixels.width, pixels.height],
            "dpi": pixels.width * 25.4 / width_mm, "widthMm": width_mm,
            "originPdf": str(pdf), "originPdfSha256": expected, "originPage": page_number}


def file_digest_from_path(path: Path) -> str:
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()
