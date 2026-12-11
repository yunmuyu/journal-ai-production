"""Uniform visible-ink padding without scaling PDF content."""
from pathlib import Path
import math
import re
import os
import tempfile
import pymupdf as fitz
from PIL import Image, ImageChops, ImageStat
from .common import FigureError
from .journal_rules import load_rules, margin_tolerance_pt
DEFAULT_PADDING_PT = float(load_rules()['normative']['margin_pt'])
MEASURE_DPI = int(load_rules()['normative']['margin_measure_dpi'])
MARGIN_TOLERANCE_PT = margin_tolerance_pt(DEFAULT_PADDING_PT)

def ink_rect(page):
    pix = page.get_pixmap(dpi=MEASURE_DPI, colorspace=fitz.csRGB, alpha=False)
    image = Image.frombytes('RGB', (pix.width, pix.height), pix.samples)
    bounds = ImageChops.difference(image, Image.new('RGB', image.size, 'white')).getbbox()
    if bounds is None:
        raise FigureError('empty_pdf', '裁边前没有可见墨迹')
    return fitz.Rect(*(value * 72 / MEASURE_DPI for value in bounds)) & page.rect

def measure_ink_margins(page: fitz.Page) -> tuple[float, float, float, float]:
    """Measure visible ink from the left, top, right and bottom page edges."""
    ink = ink_rect(page)
    return ink.x0, ink.y0, page.rect.width - ink.x1, page.rect.height - ink.y1


def _normalize_pdf_padding(source: Path, destination: Path, padding=DEFAULT_PADDING_PT, corrections=None):
    """Stage and check page boxes, retaining original content and clipping."""
    required = float(load_rules()['normative']['margin_pt'])
    if isinstance(padding, bool) or not isinstance(padding, (int, float)) or not math.isfinite(padding) or abs(float(padding) - required) > 1e-9:
        raise FigureError('export_crop_padding_invalid', '矢量 PDF 留白只使用规则文件中的 margin_pt', expected=required)
    if source.resolve() == destination.resolve():
        raise FigureError('output_isolation', '先验证裁边副本，不能原位写入')
    pages = []
    with fitz.open(source) as document:
        for page_index,page in enumerate(document):
            if page.rotation:
                raise FigureError('export_rotation_unsupported', '旋转页面须先显式归一化')
            media, crop = fitz.Rect(page.mediabox), fitz.Rect(page.cropbox)
            bounds = ink_rect(page)
            correction=(corrections or {}).get(page_index,[0.,0.,0.,0.])
            wanted = bounds + (-padding-correction[0], -padding-correction[1], padding+correction[2], padding+correction[3])
            wanted = wanted + (crop.x0, crop.y0, crop.x0, crop.y0)
            expanded = fitz.Rect(min(media.x0, wanted.x0), min(media.y0, media.y1-wanted.y1), max(media.x1, wanted.x1), max(media.y1, media.y1-wanted.y0))
            shift_y = expanded.y1-media.y1
            # Preserve the old visible viewport. Expanding MediaBox alone
            # would otherwise reveal objects hidden by an earlier CropBox.
            if not crop.contains(wanted):
                page.wrap_contents()
                contents = page.get_contents()
                prefix, suffix = document.get_new_xref(), document.get_new_xref()
                for xref in (prefix, suffix): document.update_object(xref, '<<>>')
                visible = crop & wanted
                clip = f'q {visible.x0:.8f} {media.y1-visible.y1:.8f} {visible.width:.8f} {visible.height:.8f} re W n\n'
                document.update_stream(prefix, clip.encode('ascii'))
                document.update_stream(suffix, b'\nQ\n')
                document.xref_set_key(page.xref, 'Contents', '['+' '.join(f'{n} 0 R' for n in [prefix,*contents,suffix])+']')
            page.set_mediabox(expanded)
            shift_y = page.mediabox.y1-media.y1
            # Write in PDF coordinates: converting through a float32 Rect
            # can put an edge a fraction of a point outside MediaBox.
            box = page.mediabox
            physical = (max(box.x0, wanted.x0), max(box.y0, media.y1-wanted.y1),
                        min(box.x1, wanted.x1), min(box.y1, media.y1-wanted.y0))
            document.xref_set_key(page.xref, 'CropBox', '['+' '.join(format(n, '.17g') for n in physical)+']')
            page = document.reload_page(page)
            pages.append({'source_media':list(media),'source_crop':list(crop),'source_ink':list(bounds),'crop_box':list(page.cropbox),'media_box':list(page.mediabox),'origin_shift_y_pt':shift_y,'protection_pt':padding,'measurement_adjustment_pt':correction,'rescaled':False})
        document.save(destination, garbage=0, deflate=True)
    mismatches=[]
    with fitz.open(source) as before, fitz.open(destination) as after:
        for index, receipt in enumerate(pages):
            page = after[index]
            margins = list(measure_ink_margins(page))
            receipt['measured_margins_pt'] = margins
            tolerance = margin_tolerance_pt(padding)
            if any(abs(value-padding) > tolerance for value in margins):
                mismatches.append({'actual':margins,'page_index':index})
                continue
            after.xref_set_key(page.xref,'MediaBox',before.xref_get_key(before[index].xref,'MediaBox')[1])
            after.xref_set_key(page.xref,'CropBox',before.xref_get_key(before[index].xref,'CropBox')[1])
            page=after.reload_page(page)
            a = before[index].get_pixmap(dpi=MEASURE_DPI, colorspace=fitz.csRGB, alpha=False)
            b = page.get_pixmap(dpi=MEASURE_DPI, colorspace=fitz.csRGB, alpha=False)
            if (a.width,a.height)!=(b.width,b.height):
                raise FigureError('export_content_changed', '原页面尺寸发生改变')
            first=Image.frombytes('RGB',(a.width,a.height),a.samples)
            second=Image.frombytes('RGB',(b.width,b.height),b.samples)
            difference=ImageChops.difference(first,second)
            inner=(2,2,a.width-2,a.height-2)
            if difference.crop(inner).getbbox():
                raise FigureError('export_content_changed', '裁边改变了原页面内部的实际渲染')
            receipt['source_view_pixels_identical'] = a.samples==b.samples
            receipt['viewport_edge_antialias_only'] = a.samples!=b.samples
            receipt['source_view_mean_pixel_difference'] = sum(ImageStat.Stat(difference).mean) / 3
    tolerance = margin_tolerance_pt(padding)
    if mismatches:
        raise FigureError('export_padding_mismatch','保存后四边留白不符合目标',expected=padding,tolerance_pt=tolerance,mismatches=mismatches)
    return {'method':f'saved-PDF-{MEASURE_DPI}dpi-visible-ink','measurement_dpi':MEASURE_DPI,
            'tolerance_pt':tolerance,'target_padding_pt':padding,
            'pages':pages,'rescaled':False}


def rebase_pdf_page(page: fitz.Page) -> None:
    """Translate the visible PDF viewport and its contents to the same zero origin."""
    if page.rotation:
        raise FigureError('export_rotation_unsupported', '旋转页面须先显式归一化')
    document = page.parent
    kind, raw = document.xref_get_key(page.xref, 'CropBox')
    if kind != 'array':
        # Page.cropbox is top-down while the PDF streams use bottom-up coordinates.
        crop, media = page.cropbox, page.mediabox
        box = fitz.Rect(crop.x0, media.y1 - crop.y1, crop.x1, media.y1 - crop.y0)
    else:
        box = fitz.Rect([float(value) for value in raw[1:-1].split()])
    box &= page.mediabox
    if box.is_empty or box.is_infinite:
        raise FigureError('export_page_box_invalid', 'PDF 可见页面框无效')
    if page.mediabox == box and box.tl == fitz.Point(0, 0):
        return
    page.wrap_contents()
    contents = page.get_contents()
    prefix, suffix = document.get_new_xref(), document.get_new_xref()
    for xref in (prefix, suffix):
        document.update_object(xref, '<<>>')
    translation = f'q 1 0 0 1 {-box.x0:.12f} {-box.y0:.12f} cm\n'
    document.update_stream(prefix, translation.encode('ascii'))
    document.update_stream(suffix, b'\nQ\n')
    viewport = fitz.Rect(0, 0, box.width, box.height)
    page.set_mediabox(viewport)
    _, media_box = document.xref_get_key(page.xref, 'MediaBox')
    document.xref_set_key(page.xref, 'CropBox', media_box)
    document.xref_set_key(page.xref, 'Contents', '[' + ' '.join(
        f'{xref} 0 R' for xref in (prefix, *contents, suffix)
    ) + ']')


def _opaque_ink_inside(page, image, board):
    """White padding can be integral to lossless raster sampling."""
    x = image['xref']
    a, b, c, d, tx, ty = image['transform']
    if not x or b or c or min(a, d) <= 0 or image['bpc'] not in (1, 2, 4, 8):
        return False
    doc = page.parent
    if any(doc.xref_get_key(x, key)[0] != 'null' for key in ('Mask', 'SMask', 'Decode')):
        return False
    pix = fitz.Pixmap(doc, x)
    if pix.n not in (1, 3) or pix.alpha:
        return False
    im = Image.frombytes('L' if pix.n == 1 else 'RGB', (pix.width, pix.height), pix.samples)
    ink = ImageChops.invert(im).getbbox()
    if not ink:
        return False
    bounds = fitz.Rect(ink) * fitz.Matrix(a/pix.width, 0, 0, d/pix.height, tx, ty)
    return board.contains(bounds)


def check_editable_bounds(page):
    # scissor already intersects all ancestors and hides oversized child masks.
    board = page.rect + (-.065, -.065, .065, .065)
    for path in page.get_drawings(extended=True):
        if path['type'] == 'clip':
            for item in path['items']:
                if item[0] == 're' and not board.contains(item[1]):
                    raise FigureError('export_oversized_clip', '存在越界裁切框，请先清理嵌套源页', bounds=list(item[1]))
        elif path['type'] in ('s', 'f', 'fs'):
            box = path['rect']
            if box.x0 < board.x0 or box.y0 < board.y0 or box.x1 > board.x1 or box.y1 > board.y1:
                raise FigureError('export_crossing_path', '路径越过画板，请裁实路径并核对线端', bounds=list(box))
    white_edges = []
    for image in page.get_image_info(xrefs=True):
        if not board.contains(fitz.Rect(image['bbox'])):
            if _opaque_ink_inside(page, image, board):
                white_edges.append(list(image['bbox']))
                continue
            raise FigureError('export_crossing_image', '位图超出画板，请按像素裁实后重新置入', bounds=list(image['bbox']))
    for kind, bbox in page.get_bboxlog():
        if kind in ('stroke-path', 'fill-path', 'fill-image') and not board.intersects(bbox):
            raise FigureError('export_hidden_object', '画板外仍有图形或图片，请清理源对象', bounds=list(bbox))


    return white_edges


def _crop_form_rectangles(document, xref, local):
    """Trim standalone filled backgrounds and rectangular clipped bars only."""
    stream = document.xref_stream(xref)
    if b'BT' in stream or b'BI' in stream:
        return
    rect = rb'(-?[\d.]+) (-?[\d.]+) ([\d.]+) ([\d.]+) re '
    def trim(match):
        prefix, x, y, w, h, op = match.groups()
        x, y, w, h = map(float, (x, y, w, h))
        box = fitz.Rect(x, y, x+w, y+h)
        limit = local
        if b'cm' in prefix:
            flip = re.match(rb'q 1 0 0 -1 0 ([\d.]+) cm ', prefix)
            if not flip:
                return match[0]
            limit = local * fitz.Matrix(1, 0, 0, -1, 0, float(flip[1]))
        region = box & limit
        if region.is_empty or region == box:
            return match[0]
        if op == b'f':
            return prefix + ('%.9f %.9f %.9f %.9f re f' % (region.x0, region.y0, region.width, region.height)).encode()
        # A clipped stroke must stay open at the cut; closing it adds an edge.
        if region.x0 > x and region.y0 == y and region.br == box.br and b' W n ' in prefix and b'[]0 d' in prefix:
            return prefix + ('%.9f %.9f m %.9f %.9f l %.9f %.9f l %.9f %.9f l S' %
                             (region.x0, y, box.x1, y, box.x1, box.y1, region.x0, box.y1)).encode()
        return match[0]
    pattern = rb'(?<!\S)(q (?:1 0 0 -1 0 [\d.]+ cm (?:[-\d.]+ ){4}re W n )?(?:[\d.]+ g |[\d.]+ [\d.]+ [\d.]+ (?:rg|RG)/\w+ gs(?:\[\]0 d q 4 M | )))' + rect + rb'(f|S)(?= Q)'
    changed = re.sub(pattern, trim, stream)
    def clip(m):
        height, x, y, w, h = map(float, m.groups())
        region = fitz.Rect(x, y, x+w, y+h) & (local * fitz.Matrix(1, 0, 0, -1, 0, height))
        if region.is_empty:
            return m[0]
        return m[0].split(b' cm ')[0]+b' cm '+('%.9f %.9f %.9f %.9f re W n' % (region.x0,region.y0,region.width,region.height)).encode()
    changed = re.sub(rb'q 1 0 0 -1 0 ([\d.]+) cm '+rect+rb'W n', clip, changed)
    if changed != stream:
        document.update_stream(xref, changed)


def _trim_page_edges(page, viewport):
    if len(page.get_contents()) != 1:
        return
    stream = page.read_contents()
    if b'BI' in stream or b'BT' in stream:
        return
    # Explicit rectangular page clip followed by an opaque solid background.
    def fill(m):
        x, y, w, h = map(float, m.group(1).split())
        a, b, c, d = map(float, m.group(3).split())
        if a <= x and b <= y and a+c >= x+w and b+d >= y+h:
            region = fitz.Rect(a,b,a+c,b+d) & viewport
            return m[1]+m[2]+('%.9f %.9f %.9f %.9f re f' % (region.x0,region.y0,region.width,region.height)).encode()
        return m[0]
    rect = rb'((?:-?[\d.]+ ){3}[\d.]+)'
    changed = re.sub(rect+rb'( re W n q (?:[\d.]+ ){3}rg )'+rect+rb' re f', fill, stream)
    # Only drop the trailing gap of a horizontal zero-phase dashed stroke.
    def dash(m):
        on, off, start, y, end, y2 = map(float, m.groups())
        length = end-start
        if y != y2 or min(on, off, length) <= 0 or end <= viewport.x1:
            return m[0]
        last = start + math.floor(length/(on+off))*(on+off)+on
        if last <= viewport.x1:
            return m[0][:m.start(5)-m.start()] + f'{last:.9f}'.encode() + m[0][m.end(5)-m.start():]
        return m[0]
    changed = re.sub(rb'q\[([\d.]+) ([\d.]+)\]0 d 1 0 0 1 [-.\d]+ [-.\d]+ cm [\d.]+ G [\d.]+ w ([-.\d]+) ([-.\d]+) m ([-.\d]+) ([-.\d]+) l S Q', dash, changed)
    if changed != stream:
        page.parent.update_stream(page.get_contents()[0], changed)


def _verify_rebased_pdf(source: Path, destination: Path, receipt: dict) -> None:
    """Verify the saved zero-origin layout without changing its text or rendering."""
    with fitz.open(source) as document:
        for page in document:
            viewport = page.rect * ~page.transformation_matrix
            rebase_pdf_page(page)
            # Page boxes alone only hide the source artwork in Adobe editors.
            page.clip_to_rect(page.rect)
            _trim_page_edges(page, viewport)
            # clip_to_rect creates private Form instances. Bound their viewports
            # to the final page, never change a shared resource in place.
            forms = page.get_xobjects()
            for xref, _, parent, bounds in forms:
                if parent or sum(row[0] == xref for row in forms) != 1:
                    continue
                raw = document.xref_get_key(xref, 'Matrix')[1]
                matrix = fitz.Matrix(*map(float, raw[1:-1].split())) if raw.startswith('[') else fitz.Matrix(1,0,0,1,0,0)
                if matrix.b or matrix.c or not matrix.a or not matrix.d:
                    continue
                visible = fitz.Rect(bounds) & viewport
                if not visible.is_empty:
                    _crop_form_rectangles(document, xref, viewport * ~matrix)
                if not visible.is_empty and visible != fitz.Rect(bounds):
                    local = visible * ~matrix
                    document.xref_set_key(xref, 'BBox', '[' + ' '.join(f'{n:.12f}' for n in local) + ']')
        document.save(destination, garbage=3, deflate=True)
    with fitz.open(source) as before, fitz.open(destination) as after:
        for original, page, evidence in zip(before, after, receipt['pages'], strict=True):
            first = original.get_pixmap(dpi=300)
            second = page.get_pixmap(dpi=300)
            if ((first.width, first.height) != (second.width, second.height)
                    or first.samples != second.samples
                    or original.get_text() != page.get_text()
                    or page.mediabox != page.rect or page.cropbox != page.rect):
                raise FigureError('export_page_origin_changed', '坐标归一改变了 PDF 实际内容或页面框')
            evidence['crop_box'] = list(page.cropbox)
            evidence['media_box'] = list(page.mediabox)
            if any(not fitz.Rect(span['bbox']).intersects(page.rect)
                   for span in page.get_texttrace()):
                raise FigureError('export_offpage_text', '裁边后仍有画板外文字，禁止发布')
            evidence['raster_white_overhangs'] = check_editable_bounds(page)
            evidence['zero_origin_verified'] = True
            evidence['offpage_text_removed'] = True


def normalize_pdf_padding(source: Path, destination: Path, padding=DEFAULT_PADDING_PT):
    """Publish the copy only after verification; leave existing outputs untouched on failure."""
    source,destination=Path(source),Path(destination)
    if source.resolve()==destination.resolve():
        raise FigureError('output_isolation','先验证裁边副本，不能原位写入')
    with tempfile.TemporaryDirectory(prefix='.padding-',dir=destination.parent) as folder:
        staged=Path(folder)/'verified.pdf'
        corrections={}
        # Re-render from the unchanged source after bounded per-edge correction.
        # Image interpolation can grow ink after shifting the raster origin.
        # Never relax the target tolerance or scale artwork to make it pass.
        for attempt in range(4):
            try:
                receipt=_normalize_pdf_padding(source,staged,padding,corrections)
            except FigureError as error:
                if error.code!='export_padding_mismatch' or attempt==3:raise
                for mismatch in error.details['mismatches']:
                    index=mismatch['page_index'];actual=mismatch['actual']
                    correction=corrections.setdefault(index,[0.,0.,0.,0.])
                    for edge,value in enumerate(actual):
                        if abs(value-padding)>MARGIN_TOLERANCE_PT:
                            correction[edge]=max(-padding,correction[edge]+padding-value)
                    if any(abs(value)>4*72/MEASURE_DPI+.005 for value in correction):raise
                staged.unlink(missing_ok=True)
                continue
            receipt['normalization_attempts']=attempt+1
            rebased = Path(folder)/'zero-origin.pdf'
            _verify_rebased_pdf(staged, rebased, receipt)
            os.replace(rebased,destination)
            return receipt
