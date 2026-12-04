"""Bitmap plot surface plus vector text, only after the job already approved it.

Plot marks are grayscale pixels. The frame and the labels stay vector.
The frame uses the journal stroke width. Mark thickness is that same width
turned into pixels at the raster floor, and is not reported as a vector stroke.
Fonts are read only from the profile the caller already supplied.
"""
from __future__ import annotations

import json
import math
from pathlib import Path


class PlotRefusal(RuntimeError):
    """The approved route still must not hand out a figure."""


_FONT_HOLD = (
    '依赖本机字体/素材/Adobe 环境，待本机 Windows 实稿复核。'
    '没有把这张图当成期刊成品。'
)


def _number(value, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise PlotRefusal(f'数值表里的{label}不是普通数字，没有画出图面。')
    return float(value)


def series_counts(series) -> dict:
    """Count points, curves and segments. Refuse a table we cannot draw."""
    if not isinstance(series, list) or not series:
        raise PlotRefusal('没有绑定数值表，不能凭点数编造图面，没有写出成品。')
    points = 0
    segments = 0
    parsed = []
    for index, row in enumerate(series, 1):
        if not isinstance(row, dict) or not isinstance(row.get('points'), list) or not row['points']:
            raise PlotRefusal(f'第 {index} 条曲线没有点，没有画出图面。')
        curve = []
        for pair in row['points']:
            if not isinstance(pair, (list, tuple)) or len(pair) != 2:
                raise PlotRefusal(f'第 {index} 条曲线的点不是横纵坐标，没有画出图面。')
            curve.append((_number(pair[0], '横坐标'), _number(pair[1], '纵坐标')))
        points += len(curve)
        segments += max(0, len(curve) - 1)
        parsed.append(curve)
    return {'points': points, 'lines': len(parsed), 'segments': segments, 'curves': parsed}


def mark_stroke_px(stroke_pt: float, dpi: int) -> int:
    """Pixel thickness of a 0.5pt mark once the bitmap is placed at this dpi."""
    if stroke_pt <= 0 or dpi <= 0:
        raise PlotRefusal('线宽或分辨率无效，没有画出图面。')
    return max(1, int(round(float(stroke_pt) / 72 * int(dpi))))


def render_surface(series, *, width_mm: float, stroke_pt: float, dpi: int) -> tuple[bytes, dict]:
    """Draw the approved curves as a grayscale PNG. No text and no color."""
    counts = series_counts(series)
    if width_mm <= 0:
        raise PlotRefusal('栏宽无效，没有画出图面。')
    curves = counts['curves']
    xs = [point[0] for curve in curves for point in curve]
    ys = [point[1] for curve in curves for point in curve]
    span_x = max(xs) - min(xs) or 1.0
    span_y = max(ys) - min(ys) or 1.0
    height_mm = min(max(width_mm * (span_y / span_x), width_mm * 0.45), width_mm * 1.25)
    width_px = max(1, int(round(width_mm / 25.4 * dpi)))
    height_px = max(1, int(round(height_mm / 25.4 * dpi)))
    stroke_px = mark_stroke_px(stroke_pt, dpi)
    pad = stroke_px + 1
    if width_px <= pad * 2 or height_px <= pad * 2:
        width_px += pad * 2
        height_px += pad * 2

    from PIL import Image, ImageDraw
    image = Image.new('L', (width_px, height_px), 255)
    draw = ImageDraw.Draw(image)
    usable_x = width_px - 2 * pad
    usable_y = height_px - 2 * pad

    def place(point):
        x = pad + (point[0] - min(xs)) / span_x * usable_x
        y = pad + (max(ys) - point[1]) / span_y * usable_y
        return (x, y)

    for curve in curves:
        mapped = [place(point) for point in curve]
        if len(mapped) == 1:
            x, y = mapped[0]
            radius = stroke_px / 2
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=0)
        else:
            draw.line(mapped, fill=0, width=stroke_px)
    import io
    buffer = io.BytesIO()
    image.save(buffer, format='PNG', dpi=(dpi, dpi))
    meta = {
        'mode': image.mode,
        'width_px': width_px,
        'height_px': height_px,
        'width_mm': width_mm,
        'height_mm': height_mm,
        'dpi': dpi,
        'stroke_pt': stroke_pt,
        'stroke_px': stroke_px,
        'points': counts['points'],
        'lines': counts['lines'],
        'segments': counts['segments'],
        'bitmap_marks_are_vector': False,
    }
    return buffer.getvalue(), meta


def _texts(texts, width_mm: float, height_mm: float) -> list[dict]:
    if not isinstance(texts, list) or not texts:
        raise PlotRefusal('数值表可以画图面，但没有给出要保留的矢量文字。不把只有点的位图当成成品。')
    rows = []
    for index, row in enumerate(texts, 1):
        if not isinstance(row, dict):
            raise PlotRefusal(f'第 {index} 条文字说明不完整，没有交成品。')
        text = row.get('text')
        if not isinstance(text, str) or not text.strip():
            raise PlotRefusal(f'第 {index} 条文字是空的，没有交成品。')
        x_mm = _number(row.get('x_mm'), '文字横坐标')
        y_mm = _number(row.get('y_mm'), '文字纵坐标')
        if x_mm < 0 or y_mm < 0 or x_mm > width_mm or y_mm > height_mm:
            raise PlotRefusal(f'第 {index} 条文字落在图面外面，没有交成品。')
        rows.append({'text': text, 'x_mm': x_mm, 'y_mm': y_mm})
    return rows


def font_file_for(profile: Path, texts: list[dict]) -> Path:
    """Use one face from the caller-supplied profile. Never search the machine."""
    import os
    import sys

    lookup = Path
    if sys.platform == 'linux' and os.environ.get('JFW_PATH_MAP_FILE'):
        # The direct PDF engine uses the same mapping for its font profiles.
        engine = str(Path(__file__).resolve().parents[1] / 'direct-pdf')
        if engine not in sys.path:
            sys.path.insert(0, engine)
        from journal_pdf.common import local_path
        lookup = local_path
    profile = lookup(profile)
    try:
        data = json.loads(profile.read_text(encoding='utf-8-sig'))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        raise PlotRefusal('字体方案读不出来。' + _FONT_HOLD) from error
    faces = data.get('faces') if isinstance(data, dict) and data.get('version') == 1 else None
    if not isinstance(faces, dict):
        raise PlotRefusal('字体方案不是现有的第 1 版写法。' + _FONT_HOLD)
    sample = [row for row in texts if isinstance(row, dict) and isinstance(row.get('text'), str)] if isinstance(texts, list) else []
    needs_chinese = any('\u4e00' <= char <= '\u9fff' for row in sample for char in row['text'])
    role = 'cn' if needs_chinese else 'latin'
    face = faces.get(role)
    raw = face.get('path') if isinstance(face, dict) else None
    if not isinstance(raw, str) or not raw.strip() or raw != raw.strip():
        raise PlotRefusal(f'字体方案里没有{role}这一项。' + _FONT_HOLD)
    path = lookup(raw)
    if not path.is_absolute():
        path = profile.parent / path
    if not path.is_file():
        raise PlotRefusal(f'字体方案里的{role}字体读不到。' + _FONT_HOLD)
    return path


def crop_screenshot(source: Path, crop, clears, *, width_mm: float) -> tuple[bytes, dict]:
    """Crop a standalone chart screenshot and blank the text that will be redrawn."""
    if (not isinstance(crop, list) or len(crop) != 4
            or any(isinstance(value, bool) or type(value) is not int for value in crop)):
        raise PlotRefusal('图区要写成四个整数像素：左、上、右、下。没有自己猜，也没有交成品。')
    x0, y0, x1, y1 = crop
    if not isinstance(clears, list) or not clears:
        raise PlotRefusal('已经看到图区，但没有给出要抹掉的原文字区域。看不清就不重绘，没有交成品。')
    from PIL import Image, ImageDraw
    import io
    with Image.open(source) as image:
        if x0 < 0 or y0 < 0 or x1 > image.width or y1 > image.height or x1 <= x0 or y1 <= y0:
            raise PlotRefusal('图区超出图片，没有交成品。')
        cropped = image.crop((x0, y0, x1, y1)).convert('L')
        dpi = image.info.get('dpi') or (300, 300)
        dpi_x = float(dpi[0] or 300)
    draw = ImageDraw.Draw(cropped)
    for index, box in enumerate(clears, 1):
        if (not isinstance(box, list) or len(box) != 4
                or any(isinstance(value, bool) or type(value) is not int for value in box)):
            raise PlotRefusal(f'第 {index} 块原文字区域不是四个整数像素，没有交成品。')
        left, top, right, bottom = box
        if left < 0 or top < 0 or right > cropped.width or bottom > cropped.height or right <= left or bottom <= top:
            raise PlotRefusal(f'第 {index} 块原文字区域超出图区，没有交成品。')
        draw.rectangle((left, top, right - 1, bottom - 1), fill=255)
    physical = cropped.width / dpi_x * 25.4
    if width_mm <= 0:
        raise PlotRefusal('栏宽无效，没有交成品。')
    placed = min(physical, width_mm)
    height_mm = placed * cropped.height / cropped.width
    buffer = io.BytesIO()
    buffer_dpi = int(round(dpi_x))
    cropped.save(buffer, format='PNG', dpi=(buffer_dpi, buffer_dpi))
    return buffer.getvalue(), {
        'width_px': cropped.width,
        'height_px': cropped.height,
        'width_mm': placed,
        'height_mm': height_mm,
        'mode': 'L',
    }


def compose_pdf(surface_png: bytes, *, width_mm: float, height_mm: float, stroke_pt: float,
                margin_pt: float, texts, font_file: Path, draw_frame: bool = True) -> bytes:
    """Place the bitmap and the approved labels. A redrawn frame uses the journal stroke."""
    rows = _texts(texts, width_mm, height_mm)
    if font_file is None or not Path(font_file).is_file():
        raise PlotRefusal('矢量文字没有可用字体。' + _FONT_HOLD)
    import pymupdf as fitz
    pt_per_mm = 72 / 25.4
    content_w = width_mm * pt_per_mm
    content_h = height_mm * pt_per_mm
    inset = float(margin_pt) + (float(stroke_pt) / 2 if draw_frame else 0)
    page_w = content_w + 2 * inset
    page_h = content_h + 2 * inset
    document = fitz.open()
    page = document.new_page(width=page_w, height=page_h)
    rect = fitz.Rect(inset, inset, inset + content_w, inset + content_h)
    page.insert_image(rect, stream=surface_png)
    if draw_frame:
        page.draw_rect(rect, color=(0, 0, 0), width=float(stroke_pt))
    page.insert_font(fontname='plot-label', fontfile=str(font_file))
    for row in rows:
        x = inset + row['x_mm'] * pt_per_mm
        y = inset + row['y_mm'] * pt_per_mm
        page.insert_text((x, y), row['text'], fontname='plot-label', fontsize=8, color=(0, 0, 0))
    payload = document.tobytes()
    document.close()
    _assert_page(payload, rows, margin_pt)
    return payload


def _assert_page(payload: bytes, rows: list[dict], margin_pt: float) -> None:
    import pymupdf as fitz
    document = fitz.open(stream=payload, filetype='pdf')
    try:
        if len(document) != 1:
            raise PlotRefusal('页面不是一张，没有交成品。')
        page = document[0]
        written = page.get_text()
        missing = [row['text'] for row in rows if row['text'] not in written]
        if missing:
            raise PlotRefusal('矢量文字没有写进页面，没有交成品。缺的是：' + '、'.join(missing))
        spans = [span for block in page.get_text('dict')['blocks'] if block.get('type') == 0
                 for line in block.get('lines', []) for span in line['spans'] if span['text'].strip()]
        for span in spans:
            box = span['bbox']
            gap = min(box[0], box[1], page.rect.width - box[2], page.rect.height - box[3])
            if gap < float(margin_pt) - 1e-3:
                raise PlotRefusal('文字碰到了页面边缘，没有交成品。')
    finally:
        document.close()
