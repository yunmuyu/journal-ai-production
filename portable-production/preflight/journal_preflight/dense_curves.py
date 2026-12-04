"""Apply a reviewed local raster substitution inside a PDF curve Form."""

import argparse
import hashlib
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import pymupdf as pdf
from PIL import Image, ImageChops

DPI = 1200
MIN_SEGMENTS = 5000
DIGIT = rb"[-+]?(?:\d+(?:\.\d*)?|\.\d+)"
CLIP = re.compile(rb"(?<!\S)q\s+(?:0\s+G\s+)?(" + DIGIT + rb")\s+(" + DIGIT
                  + rb")\s+(" + DIGIT + rb")\s+(" + DIGIT + rb")\s+re\s+W\*?\s+n")
STATE = re.compile(DIGIT + rb"\s*(?:w|J|j|M|G)\b|/[A-Za-z0-9]+ +gs\b")
TOKEN = re.compile(DIGIT + rb"|/[A-Za-z0-9]+|RG|gs|[mclSwJjMG]")
NUMBER = DIGIT + rb"\s+"
MARKER_STATE = re.compile(
    rb"\s*(" + DIGIT + rb")\s+g\s+(" + DIGIT + rb")\s+(" + DIGIT
    + rb")\s+(" + DIGIT + rb")\s+RG\s+0\s+J\s+" + NUMBER + rb"w\s+"
)
MARKER = re.compile(
    rb"\s*(?P<x>" + DIGIT + rb")\s+(?P<y>" + DIGIT + rb")\s+m\s+"
    + b"".join(b"(" + DIGIT + rb")\s+" for _ in range(6)) + rb"c\s+"
    + rb"(?:" + NUMBER * 6 + rb"c\s+){2}"
    + NUMBER * 4 + rb"(?P=x)\s+(?P=y)\s+c\s+h\s+B\*"
    + rb"(?:\s+(" + DIGIT + rb")\s+(" + DIGIT + rb")\s+m\s+("
    + DIGIT + rb")\s+(" + DIGIT + rb")\s+l\s+S)?"
)


class CurveError(ValueError):
    """The document or its review cannot support a safe local substitution."""


@dataclass(frozen=True, slots=True)
class Scope:
    xref: int
    start: int
    end: int
    body: bytes
    seed: bytes
    clip: pdf.Rect
    segments: int
    kind: str = "curve"
    markers: int = 0

    @property
    def id(self) -> str:
        return f"{self.xref}:{self.start}:{digest(self.body)[:16]}"


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def stroke_segments(body: bytes) -> int:
    """Accept grayscale open strokes and bounded graphics-state changes only."""
    operands: list[bytes] = []
    position = 0
    drawn = pending = 0
    open_path = False
    for match in TOKEN.finditer(body):
        if body[position:match.start()].strip():
            return 0
        position = match.end()
        token = match[0]
        if re.fullmatch(DIGIT, token) or token.startswith(b"/"):
            operands.append(token)
            continue
        count = {b"m": 2, b"l": 2, b"c": 6, b"S": 0, b"RG": 3, b"gs": 1}.get(token, 1)
        if len(operands) != count or any(
            not (value.startswith(b"/") if token == b"gs" else re.fullmatch(DIGIT, value))
            for value in operands
        ):
            return 0
        if token == b"RG" and len({float(value) for value in operands}) != 1:
            return 0
        if token == b"m":
            open_path = True
        if token in (b"l", b"c"):
            if not open_path:
                return 0
            pending += 1
        if token == b"S":
            if pending < 10:
                return 0
            drawn += pending
            pending = 0
            open_path = False
        operands.clear()
    return drawn if not open_path and not operands and not body[position:].strip() else 0


def scatter_markers(body: bytes, maximum_radius: float) -> int:
    """Match closed four-cubic markers, with an optional tiny center stroke."""
    state = MARKER_STATE.match(body)
    if not state or len(set(map(float, state.groups()[1:]))) != 1:
        return 0
    position = state.end()
    count = 0
    while mark := MARKER.match(body, position):
        # Constrain the optional stroke to a marker center, not an independent line.
        x, y = map(float, mark.groups()[:2])
        opposite, center_y = map(float, mark.groups()[6:8])
        radius = abs(opposite - x)
        if not 0 < radius <= maximum_radius or not .6 * radius <= abs(center_y - y) <= 1.4 * radius:
            return 0
        if mark[9] is not None:
            x1, y1, x2, y2 = map(float, mark.groups()[-4:])
            if (abs(x1 - opposite) > radius * .3 or abs(y1 - y) > radius * .3
                    or abs(x2 - x1) > radius * .3 or abs(y2 - y1) > radius * .3):
                return 0
        position = mark.end()
        count += 1
    return count if not body[position:].strip() else 0


def cairo_filled_markers(page: pdf.Page) -> int:
    """Count repeated small, circular eight-cubic fills, including per-mark clips."""
    counts: dict[tuple, int] = {}
    for drawing in page.get_drawings():
        items = drawing["items"]
        if drawing["type"] != "f" or len(items) != 8 or any(item[0] != "c" for item in items):
            continue
        box = drawing["rect"]
        if not 0 < min(box.width, box.height) <= max(box.width, box.height) <= min(page.rect.width, page.rect.height)*.1:
            continue
        if abs(box.width-box.height) > .05*max(box.width, box.height):
            continue
        center = (box.tl+box.br)/2
        radius = (box.width+box.height)/4
        if not all(abs(abs(item[1]-center)-radius) <= radius*.06
                   and abs(item[-1]-items[(index+1)%8][1]) <= .01
                   for index,item in enumerate(items)):
            continue
        key = (round(radius, 1), drawing["fill"], drawing.get("fill_opacity"))
        counts[key] = counts.get(key, 0)+1
    return sum(count for count in counts.values() if count >= MIN_SEGMENTS//4)


def find_scopes(page: pdf.Page, document: pdf.Document) -> list[Scope]:
    scopes = []
    forms = {item[0] for item in page.get_xobjects()}
    for xref in sorted(forms):
        stream = document.xref_stream(xref)
        seed = b""
        cursor = 1 if stream.startswith(b"q") else 0
        while match := STATE.match(stream, cursor + len(stream[cursor:]) - len(stream[cursor:].lstrip())):
            seed += match[0] + b" "
            cursor = match.end()
        for start in CLIP.finditer(stream):
            end = re.search(rb"(?<!\S)[qQ](?!\S)", stream[start.end():])
            if end is None or end[0] != b"Q":
                continue
            stop = start.end() + end.end()
            body = stream[start.start():stop]
            payload = body[start.end() - start.start():-1]
            x, y, width, height = map(float, start.groups())
            if not (0 < width <= 100000 and 0 < height <= 100000):
                continue
            has_filled_shapes = b"B*" in payload
            markers = scatter_markers(payload, .05 * min(width, height)) if has_filled_shapes else 0
            segments = markers * 4 if has_filled_shapes else stroke_segments(payload)
            if segments < MIN_SEGMENTS:
                continue
            clip = pdf.Rect(x, y, x + width, y + height)
            kind = "scatter" if markers else "curve"
            if (markers and scopes and scopes[-1].kind == kind and scopes[-1].xref == xref
                    and scopes[-1].clip == clip and not stream[scopes[-1].end:start.start()].strip()):
                prior = scopes.pop()
                scopes.append(Scope(xref, prior.start, stop, stream[prior.start:stop], seed,
                                    clip, prior.segments + segments, kind, prior.markers + markers))
            else:
                scopes.append(Scope(xref, start.start(), stop, body, seed, clip, segments, kind, markers))
    return scopes


def substituted(document: pdf.Document, scope: Scope, content: bytes) -> None:
    stream = document.xref_stream(scope.xref)
    document.update_stream(scope.xref, stream[:scope.start] + content + stream[scope.end:])


def page_region(data: bytes, scope: Scope) -> pdf.Rect:
    """Measure the actual nested Form placement using a temporary path probe."""
    box = scope.clip
    probe = b"q .127 .231 .419 rg " + (
        f"{box.x0:.8f} {box.y0:.8f} {box.width:.8f} {box.height:.8f} re f Q"
    ).encode()
    with pdf.open(stream=data, filetype="pdf") as source:
        substituted(source, scope, probe)
        paths = [a for a in source[0].get_drawings()
                 if a["fill"] and len(a["fill"]) == 3
                 and max(abs(u-v) for u, v in zip(a["fill"], (.127, .231, .419))) < .0001]
        if len(paths) != 1 or paths[0]["items"][0][0] != "re":
            raise CurveError("曲线组复用、旋转或无法定位。请选择独立且轴向对齐的曲线组。")
        rect = paths[0]["rect"]
        if not source[0].rect.contains(rect) or rect.is_empty:
            raise CurveError("曲线剪裁区超出图页。请先把原图版面整理到有效范围。")
        return rect


def rasterize(document: pdf.Document, scope: Scope, rect: pdf.Rect) -> None:
    """Render original operators and insert the image in the same paint order."""
    mode, value = document.xref_get_key(scope.xref, "Resources")
    resources = document.xref_object(int(value.split()[0])) if mode == "xref" else value
    if mode not in ("dict", "xref"):
        resources = "<<>>"
    scale = DPI / 72
    left, top = math.floor(rect.x0 * scale), math.floor(rect.y0 * scale)
    right, bottom = math.ceil(rect.x1 * scale), math.ceil(rect.y1 * scale)
    nx, ny = right - left, bottom - top
    sx, sy = rect.width * scale / scope.clip.width, rect.height * scale / scope.clip.height
    x0 = scope.clip.x0 + (left - rect.x0 * scale) / sx
    y0 = scope.clip.y0 + (rect.y1 * scale - bottom) / sy
    if nx * ny > 16_000_000:
        raise CurveError("曲线区域超过栅格预算。请检查图宽或选择更小的独立曲线组。")
    scratch = document.new_page(width=nx, height=ny)
    scratch.draw_rect(scratch.rect, color=None, fill=(1,))
    document.xref_set_key(scratch.xref, "Resources", resources)
    matrix = f"{sx:.12f} 0 0 {sy:.12f} {-x0*sx:.12f} {-y0*sy:.12f} cm ".encode()
    document.update_stream(scratch.get_contents()[0], b"q " + matrix + scope.seed + scope.body + b" Q")
    grid = scratch.get_pixmap(colorspace=pdf.csGRAY, alpha=True)
    image = scratch.insert_image(scratch.rect, pixmap=grid)
    # Clone the resource dictionary so sibling Forms cannot acquire this image.
    resource_xref = document.get_new_xref()
    document.update_object(resource_xref, resources)
    xo_mode, xo_value = document.xref_get_key(resource_xref, "XObject")
    existing = document.xref_object(int(xo_value.split()[0])) if xo_mode == "xref" else xo_value
    xobjects = document.get_new_xref()
    document.update_object(xobjects, existing if xo_mode in ("dict", "xref") else "<<>>")
    document.xref_set_key(xobjects, "JFWCurveLayer", f"{image} 0 R")
    document.xref_set_key(resource_xref, "XObject", f"{xobjects} 0 R")
    document.xref_set_key(scope.xref, "Resources", f"{resource_xref} 0 R")
    paint = f"q {nx/sx:.8f} 0 0 {ny/sy:.8f} {x0:.8f} {y0:.8f} cm /JFWCurveLayer Do Q"
    substituted(document, scope, paint.encode())
    document.delete_page(1)


def audit(original: pdf.Page, output: pdf.Page, rect: pdf.Rect) -> tuple[int, int, float]:
    if original.rect != output.rect or original.get_text("words") != output.get_text("words"):
        raise CurveError("页面尺寸、文字内容或位置改变。请重新选择只含曲线的独立图层。")
    if len(output.get_image_info()) != len(original.get_image_info()) + 1:
        raise CurveError("预期只新增一个曲线位图。请检查是否存在复用的曲线对象。")
    before, after = (sum(len(row["items"]) for row in page.get_drawings())
                     for page in (original, output))
    images = []
    for page in (original, output):
        pix = page.get_pixmap(dpi=DPI, colorspace=pdf.csRGB)
        image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        channels = image.split()
        if max(ImageChops.difference(channels[0], channel).getextrema()[1]
               for channel in channels[1:]) > 2:
            raise CurveError("原图或候选含彩色。请先完成可保留系列差异的灰度规范化。")
        images.append(channels[0])
    diff = ImageChops.difference(*images)
    region = (rect * (DPI / 72)).irect
    exterior = diff.copy()
    exterior.paste(0, (region.x0-2, region.y0-2, region.x1+2, region.y1+2))
    hist = diff.histogram()
    mean = sum(i * count for i, count in enumerate(hist)) / sum(hist)
    outside = exterior.getextrema()[1]
    severe_ratio = sum(hist[76:]) / sum(hist)
    if outside > 2 or mean > .35 or severe_ratio > .0005:
        raise CurveError(f"前后渲染差异超限（区外峰值 {outside}、全页均值 {mean:.3f}、显著差异 {severe_ratio:.3%}）。"
                         "检查曲线遮挡、剪裁和线型，保留原矢量版。")
    return before, after, mean


def render_ms(page: pdf.Page) -> float:
    """Measure warm PDF rendering under identical settings, independently of Adobe."""
    page.get_pixmap(dpi=216, colorspace=pdf.csGRAY)
    timings = []
    for _ in range(5):
        start = perf_counter()
        page.get_pixmap(dpi=216, colorspace=pdf.csGRAY)
        timings.append((perf_counter() - start) * 1000)
    return round(median(timings), 2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("inspect").add_argument("source", type=Path)
    apply = commands.add_parser("apply")
    for name in ("source", "output", "review"):
        apply.add_argument(name, type=Path)
    args = parser.parse_args()
    try:
        data = args.source.read_bytes()
        checksum = digest(data)
        with pdf.open(stream=data, filetype="pdf") as document:
            if document.page_count != 1 or document[0].rotation or max(document[0].rect) > 700:
                raise CurveError("只接受已定稿尺寸的单页、未旋转统计图 PDF。")
            scopes = find_scopes(document[0], document)
            if args.action == "inspect":
                print(json.dumps({"source_sha256": checksum, "candidates": [
                    {"id": item.id, "segments": item.segments, "kind": item.kind,
                     "markers": item.markers} for item in scopes
                ], "cairo_eight_cubic_filled_markers": cairo_filled_markers(document[0]), "next": "比对原图确认数据曲线或散点组并记录实际卡顿。没有安全候选时保留矢量。"}, ensure_ascii=False))
                return
            review = json.loads(args.review.read_text(encoding="utf-8-sig"))
            if (not isinstance(review, dict) or review.get("source_sha256") != checksum
                    or review.get("evidence_kind") not in ("user_report", "reproduced")
                    or not all(isinstance(review.get(key), str) and review[key].strip()
                               for key in ("figure", "performance_evidence"))):
                raise CurveError("复核记录需绑定当前源哈希，填写图号和实测或用户报告的卡顿。")
            chosen = next((item for item in scopes if item.id == review.get("candidate")), None)
            if chosen is None:
                raise CurveError("没有匹配的安全数据组。请重新 inspect，禁止整张图栅格化。")
            if not (review.get("confirmed_data_only") is True or
                    chosen.kind == "curve" and review.get("confirmed_curves_only") is True):
                raise CurveError("请对照原图确认待替换的组仅含数据曲线或散点，再填写 confirmed_data_only。")
            destination = args.output.resolve()
            if destination.exists() or not destination.parent.is_dir():
                raise CurveError("请指定尚不存在的候选目录，且上级目录已存在。")
            rect = page_region(data, chosen)
            rasterize(document, chosen, rect)
            with TemporaryDirectory(dir=destination.parent) as temporary:
                folder = Path(temporary) / "candidate"
                folder.mkdir()
                result = folder / args.source.name
                document.save(result, garbage=4, deflate=True)
                with pdf.open(stream=data, filetype="pdf") as original, pdf.open(result) as output:
                    before, after, mean = audit(original[0], output[0], rect)
                    old_ms, new_ms = render_ms(original[0]), render_ms(output[0])
                if before - after < chosen.segments or after > before * .5:
                    raise CurveError("局部处理未显著降低矢量负担。请保留原稿并检查真正的卡顿来源。")
                record = dict(review, output_sha256=digest(result.read_bytes()), dpi=DPI,
                              kind=chosen.kind, rasterized_markers=chosen.markers,
                              before=before, after=after, mean_pixel_difference=round(mean, 4),
                              pdf_render_ms={"dpi": 216, "before": old_ms, "after": new_ms},
                              must_report=True, status="awaiting_visual_review",
                              report=f"{review['figure']}：{'散点' if chosen.markers else '曲线'}数据层局部位图 {DPI} dpi，"
                                     f"矢量路径项 {before} → {after}，"
                                     f"PDF 渲染 {old_ms} → {new_ms} ms。Illustrator 打开耗时未测，待原图视觉复核。")
                report = json.dumps(record, ensure_ascii=False, indent=2)
                (folder / "dense-curves-report.json").write_text(report, encoding="utf-8")
                if destination.exists():
                    raise CurveError("候选目录已出现。请指定新的目录，避免覆盖其他输出。")
                folder.rename(destination)
            print(report)
    except (CurveError, OSError, ValueError, RuntimeError) as error:
        parser.exit(1, f"密集曲线处理停止：{error}\n")


if __name__ == "__main__":
    main()
