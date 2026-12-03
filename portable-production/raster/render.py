"""Deterministic grayscale JPEG production, with explicit crops and composition."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Final

from PIL import Image, ImageOps, TiffImagePlugin

from task_quality.storage import ref


class RasterError(ValueError):
    """A source, plan or output failed a declared production constraint."""


def require(condition: bool, code: str) -> None:
    if not condition:
        raise RasterError(code)


def positive(value, code: str) -> float:
    require(type(value) in (int, float) and math.isfinite(value) and value > 0, code)
    return float(value)


def load_input(item: dict, grayscale_weights=None) -> tuple[Image.Image, dict]:
    require(type(item) is dict and set(item) == {'path', 'sha256', 'crop'}, 'invalid_schema: input')
    source = Path(item['path']).resolve()
    require(ref(source)['sha256'] == item['sha256'], 'source_hash')
    with Image.open(source) as original:
        require(original.format in ('PNG', 'JPEG', 'TIFF', 'BMP', 'WEBP', 'GIF'), 'source_format')
        require(getattr(original, 'n_frames', 1) == 1, 'multiple_frames_require_explicit_selection')
        source_size = list(original.size)
        orientation = original.getexif().get(274, 1)
        corrected = ImageOps.exif_transpose(original)
        oriented_size = list(corrected.size)
        crop = item['crop']
        if crop is not None:
            require(type(crop) is list and len(crop) == 4 and all(type(v) is int for v in crop), 'crop_bounds')
            x0, y0, x1, y1 = crop
            require(0 <= x0 < x1 <= corrected.width and 0 <= y0 < y1 <= corrected.height, 'crop_bounds')
            corrected = corrected.crop(tuple(crop))
        rgba = corrected.convert('RGBA')
        white = Image.new('RGBA', rgba.size, 'white')
        white.alpha_composite(rgba)
        rgb = white.convert('RGB')
        gray = rgb.convert('L') if grayscale_weights is None else rgb.convert('L', tuple(grayscale_weights) + (0,))
    require(ref(source)['sha256'] == item['sha256'], 'source_changed_during_read')
    return gray, dict(source=dict(item), native_pixels=source_size, oriented_pixels=oriented_size,
        exif_orientation=orientation, crop=crop, cropped_pixels=list(gray.size))


SCREEN_WIDTH_MM: Final = 38.5
SCREEN_GAP_MM: Final = 3.0


def looks_like_phone_screen(width: int, height: int) -> bool:
    """Flag narrow sources for layout confirmation without guessing their content."""
    return width >= 240 and 0.40 <= width / height <= 0.58


def compose_screens(images: list[Image.Image], width_mm: float) -> tuple[Image.Image, list[list[int]]]:
    """Fit separate phone screenshots to the shared print-width standard."""
    require(len(images) in (1, 2), 'screen_row_inputs: 请按原图顺序提供一块或两块独立截图；已拼接源请提供独立、明确的裁区')
    count = len(images)
    expected = count * SCREEN_WIDTH_MM + (count - 1) * SCREEN_GAP_MM
    require(math.isclose(width_mm, expected, rel_tol=0, abs_tol=1e-6),
        f'screen_row_width: {count} 块界面要求整图 {expected:g} mm；每块 38.5 mm，两块之间 3 mm。请同步修改计划和路线宽度')
    panel_px = min(image.width for image in images)
    gap = round(panel_px * SCREEN_GAP_MM / SCREEN_WIDTH_MM) if count == 2 else 0
    heights = [max(1, round(image.height * panel_px / image.width)) for image in images]
    width, height = count * panel_px + gap, max(heights)
    require(width * height <= Image.MAX_IMAGE_PIXELS, 'composition_too_large')
    canvas = Image.new('L', (width, height), 255)
    placements = []
    for index, (image, fitted_height) in enumerate(zip(images, heights)):
        x = index * (panel_px + gap)
        panel = image if image.width == panel_px else image.resize((panel_px, fitted_height), Image.Resampling.LANCZOS)
        canvas.paste(panel, (x, 0))
        placements.append([x, 0, x + panel_px, fitted_height])
    return canvas, placements


def compose(images: list[Image.Image], layout: dict) -> tuple[Image.Image, list[list[int]]]:
    require(type(layout) is dict, 'invalid_schema: layout')
    mode = layout.get('mode')
    require(mode in ('single', 'row', 'column', 'column-fit', 'grid'), 'invalid_layout')
    require(set(layout) == ({'mode', 'gap_px', 'columns'} if mode == 'grid' else {'mode', 'gap_px'}), 'invalid_schema: layout')
    gap = layout['gap_px']
    require(type(gap) is int and 0 <= gap <= 10000, 'invalid_gap')
    if mode == 'single':
        require(len(images) == 1 and gap == 0, 'single_requires_one_input_and_zero_gap')
        return images[0], [[0, 0, images[0].width, images[0].height]]
    if mode == 'column-fit':
        width = min(image.width for image in images)
        heights = [max(1, round(image.height * width / image.width)) for image in images]
        height = sum(heights) + (len(images) - 1) * gap
        require(width * height <= Image.MAX_IMAGE_PIXELS, 'composition_too_large')
        result = Image.new('L', (width, height), 255)
        placements = []
        y = 0
        for image, fitted_height in zip(images, heights):
            fitted = image if image.width == width else image.resize((width, fitted_height), Image.Resampling.LANCZOS)
            result.paste(fitted, (0, y))
            placements.append([0, y, width, y + fitted_height])
            y += fitted_height + gap
        return result, placements
    columns = len(images) if mode == 'row' else 1 if mode == 'column' else layout['columns']
    require(type(columns) is int and 1 <= columns <= len(images), 'invalid_columns')
    rows = math.ceil(len(images) / columns)
    cell_w, cell_h = max(i.width for i in images), max(i.height for i in images)
    size = (columns * cell_w + (columns - 1) * gap, rows * cell_h + (rows - 1) * gap)
    require(size[0] * size[1] <= Image.MAX_IMAGE_PIXELS, 'composition_too_large')
    result = Image.new('L', size, 255)
    placements = []
    for index, image in enumerate(images):
        x = (index % columns) * (cell_w + gap) + (cell_w - image.width) // 2
        y = (index // columns) * (cell_h + gap) + (cell_h - image.height) // 2
        result.paste(image, (x, y))
        placements.append([x, y, x + image.width, y + image.height])
    return result, placements


def render(plan: dict) -> dict:
    """Write a new JPEG/PNG pair; source files and existing outputs are never overwritten."""
    required = {'version', 'inputs', 'layout', 'output', 'width_mm'}
    require(type(plan) is dict and required <= set(plan) <= required | {'target_dpi', 'quality', 'grayscale_weights', 'non_screen_basis'}, 'invalid_schema: plan')
    require(type(plan['version']) is int and plan['version'] == 1, 'unsupported_version')
    require(type(plan['inputs']) is list and 1 <= len(plan['inputs']) <= 100, 'invalid_inputs')
    width = positive(plan['width_mm'], 'invalid_width')
    quality = plan.get('quality', 95)
    require(type(quality) is int and 90 <= quality <= 100, 'invalid_quality')
    weights = plan.get('grayscale_weights')
    if 'grayscale_weights' in plan:
        require(type(weights) is list and len(weights) == 3 and
            all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in weights) and
            math.isclose(sum(weights), 1, rel_tol=0, abs_tol=1e-9), 'invalid_grayscale_weights')
    target_dpi = plan.get('target_dpi')
    if target_dpi is not None:
        target_dpi = positive(target_dpi, 'invalid_dpi')
        require(target_dpi >= 300, 'target_dpi_below_300')
    output = Path(plan['output']).resolve()
    require(output.suffix.lower() in ('.jpg', '.jpeg'), 'output_format')
    preview = output.with_suffix('.png')
    report_path = output.with_suffix('.raster.json')
    source_paths = {Path(item['path']).resolve() for item in plan['inputs']}
    require(not source_paths.intersection({output, preview, report_path}), 'source_overwrite')
    require(not any(p.exists() for p in (output, preview, report_path)), 'output_exists_use_new_attempt')
    loaded = [load_input(item, weights) for item in plan['inputs']]
    images, evidence = [row[0] for row in loaded], [row[1] for row in loaded]
    layout = plan['layout']
    require(type(layout) is dict, 'invalid_schema: layout')
    screen_row = layout.get('mode') == 'screen-row'
    basis = plan.get('non_screen_basis')
    if 'non_screen_basis' in plan:
        require(not screen_row and isinstance(basis, str) and bool(basis.strip()), 'non_screen_basis: 请填写核对原图后判定不是手机界面的内容依据')
    looks_like_screens = all(looks_like_phone_screen(*image.size) for image in images)
    if screen_row:
        require(set(layout) == {'mode'}, 'screen_row_layout: 只需 layout.mode=screen-row；块间距由工具计算，请删除 gap_px 等字段')
        require(all(0.32 <= image.width / image.height <= 0.75 for image in images),
            'screen_row_aspect: 请把已拼接的图拆成逐块源截图后再横排')
        canvas, placements = compose_screens(images, width)
    else:
        require(not looks_like_screens or bool(basis),
            'screen_layout_required: 源图为窄幅竖图；手机界面请使用 layout.mode=screen-row（单块整图 38.5 mm，双块 80 mm）；其他窄幅图填写 non_screen_basis')
        canvas, placements = compose(images, layout)
    native_pixels = list(canvas.size)
    effective_source_dpi = canvas.width * 25.4 / width
    for row, placement in zip(evidence, placements):
        row['placement_before_resampling'] = placement
    resampled = target_dpi is not None
    if resampled:
        px = round(width / 25.4 * target_dpi)
        require(px > 0, 'invalid_target_pixels')
        canvas = canvas.resize((px, max(1, round(canvas.height * px / canvas.width))), Image.Resampling.LANCZOS)
    encoded_dpi = canvas.width * 25.4 / width
    exif = Image.Exif()
    exif[282] = TiffImagePlugin.IFDRational(encoded_dpi)
    exif[283] = TiffImagePlugin.IFDRational(encoded_dpi)
    exif[296] = 2
    measured_gap_mm: float | None = None
    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open('xb') as stream:
        canvas.save(stream, format='JPEG', quality=quality, optimize=True, exif=exif)
    with Image.open(output) as actual:
        actual.load()
        require(actual.format == 'JPEG' and actual.mode == 'L', 'output_decode_mismatch')
        from production_rules.gray import assert_grayscale_image, excess_color_pixels
        try:
            assert_grayscale_image(actual)
        except ValueError as error:
            raise RasterError('color_output') from error
        measured_dpi = [float(v) for v in actual.info['dpi']]
        actual_width = actual.width / measured_dpi[0] * 25.4
        require(abs(actual_width - width) <= .05, 'output_width_mismatch')
        if screen_row:
            output_x = [tuple(round(x * actual.width / native_pixels[0]) for x in (box[0], box[2]))
                for box in placements]
            mm_per_pixel = 25.4 / measured_dpi[0]
            for row, (x0, x1) in zip(evidence, output_x):
                panel_mm = (x1 - x0) * mm_per_pixel
                require(abs(panel_mm - SCREEN_WIDTH_MM) <= .06, 'screen_row_measurement: 成品的单块宽度超差')
                row['panel_width_mm'] = panel_mm
            if len(output_x) == 2:
                measured_gap_mm = (output_x[1][0] - output_x[0][1]) * mm_per_pixel
                require(abs(measured_gap_mm - SCREEN_GAP_MM) <= .12, 'screen_row_measurement: 成品的块间净距超差')
        actual.save(preview, format='PNG')
        with Image.open(preview) as preview_image:
            preview_image.load()
            try:
                assert_grayscale_image(preview_image)
            except ValueError as error:
                raise RasterError('color_output') from error
        output_ref = dict(**ref(output), format='jpg', pixels=list(actual.size), dpi=measured_dpi,
            width_mm=actual_width, nonneutral_pixels=excess_color_pixels(actual))
    for item in plan['inputs']:
        require(ref(Path(item['path']))['sha256'] == item['sha256'], 'source_changed_during_render')
    result = dict(version=1, tool='public-raster', inputs=evidence, layout=plan['layout'], grayscale_weights=weights,
        native_composite_pixels=native_pixels, resampled=resampled, requested_target_dpi=target_dpi,
        effective_source_dpi=effective_source_dpi, output=output_ref, preview=ref(preview),
        warnings=['effective_source_resolution_below_300ppi'] if effective_source_dpi < 300 else [],
        review_required=['source_content', 'readability', 'grayscale_semantics'],
        acceptance='candidate_only', no_ocr_font_measurement=True)
    if screen_row:
        result['screen_gap_mm'] = measured_gap_mm
    import json
    with report_path.open('x', encoding='utf-8') as stream:
        json.dump(result, stream, ensure_ascii=False, indent=2, allow_nan=False)
    return result
