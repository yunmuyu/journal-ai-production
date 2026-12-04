import json
import sys
from pathlib import Path

import pymupdf as fitz
from fontTools.fontBuilder import FontBuilder
from fontTools.pens.ttGlyphPen import TTGlyphPen
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from headless.bitmap_plot import PlotRefusal, compose_pdf, font_file_for, mark_stroke_px, render_surface, series_counts
from headless.produce import produce
from production_rules.load import load_rules


def _font(path: Path, chars: str) -> None:
    builder = FontBuilder(1000, isTTF=True)
    cmap = {ord(char): f'uni{ord(char):04X}' for char in chars}
    order = ['.notdef', *cmap.values()]
    builder.setupGlyphOrder(order)
    blank = TTGlyphPen(None).glyph()
    glyphs = {'.notdef': blank}
    for name in cmap.values():
        pen = TTGlyphPen(None)
        pen.moveTo((80, 0))
        pen.lineTo((80, 700))
        pen.lineTo((520, 700))
        pen.lineTo((520, 0))
        pen.closePath()
        glyphs[name] = pen.glyph()
    builder.setupCharacterMap(cmap)
    builder.setupGlyf(glyphs)
    builder.setupHorizontalMetrics({name: (600, 80) for name in order})
    builder.setupHorizontalHeader(ascent=800, descent=-200)
    builder.setupNameTable({
        'familyName': 'Fixture', 'styleName': 'Regular', 'uniqueFontIdentifier': 'Fixture',
        'fullName': 'Fixture Regular', 'psName': 'Fixture', 'version': '1.0',
    })
    builder.setupOS2(fsType=0)
    builder.setupPost()
    builder.save(path)


def _profile(folder: Path, font: Path, *, chinese: bool = False) -> Path:
    faces = {'latin': {'path': font.name}}
    if chinese:
        faces['cn'] = {'path': font.name}
    path = folder / 'fonts.json'
    path.write_text(json.dumps({'version': 1, 'faces': faces}), encoding='utf-8')
    return path


def _series(count=500):
    return [{'points': [[index, index % 5] for index in range(count)]}]


def test_mark_thickness_follows_the_journal_stroke():
    rules = load_rules()['normative']
    assert mark_stroke_px(rules['stroke_pt'], rules['raster_floor_dpi_when_resampled']) == 2
    surface, meta = render_surface(
        [{'points': [[0, 0], [10, 0]]}],
        width_mm=80, stroke_pt=0.5, dpi=300,
    )
    assert meta['stroke_pt'] == 0.5 and meta['stroke_px'] == 2 and meta['bitmap_marks_are_vector'] is False
    image = Image.open(__import__('io').BytesIO(surface))
    assert image.mode == 'L'
    dark = [row for row in range(image.height) if any(image.getpixel((col, row)) < 128 for col in range(image.width))]
    assert len(dark) == 2


def test_surface_refuses_to_invent_points():
    try:
        series_counts([])
    except PlotRefusal as error:
        assert '没有写出成品' in str(error)
    else:
        raise AssertionError('empty table')
    try:
        series_counts([{'points': [[True, 1], [2, 3]]}])
    except PlotRefusal as error:
        assert '普通数字' in str(error)
    else:
        raise AssertionError('bool')


def test_compose_keeps_vector_text_and_a_half_point_frame(tmp_path):
    font = tmp_path / 'fixture.ttf'
    _font(font, 'A12')
    rules = load_rules()['normative']
    surface, meta = render_surface(_series(40), width_mm=80, stroke_pt=rules['stroke_pt'], dpi=72)
    pdf = compose_pdf(
        surface, width_mm=meta['width_mm'], height_mm=meta['height_mm'],
        stroke_pt=rules['stroke_pt'], margin_pt=rules['margin_pt'],
        texts=[{'text': 'A12', 'x_mm': 4, 'y_mm': 6}], font_file=font,
    )
    document = fitz.open(stream=pdf, filetype='pdf')
    page = document[0]
    assert 'A12' in page.get_text()
    drawings = page.get_drawings()
    assert [item['width'] for item in drawings] == [0.5]
    frame = drawings[0]['rect']
    assert abs((frame.x0 - rules['stroke_pt'] / 2) - rules['margin_pt']) < 1e-6
    assert len(page.get_images()) == 1
    pixmap = page.get_pixmap(dpi=1200, colorspace=fitz.csRGB, alpha=False)
    assert pixmap.pixel(0, 0) == (255, 255, 255)
    document.close()


def test_missing_chinese_face_does_not_substitute_latin(tmp_path):
    font = tmp_path / 'fixture.ttf'
    _font(font, 'A')
    profile = _profile(tmp_path, font)
    try:
        font_file_for(profile, [{'text': '中文', 'x_mm': 1, 'y_mm': 4}])
    except PlotRefusal as error:
        assert '依赖本机字体' in str(error)
        assert 'cn' in str(error)
    else:
        raise AssertionError('substituted')


def _issue(tmp_path, name='张三-图1.svg'):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    (author / name).write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding='utf-8')
    return issue


def _job(tmp_path, figure, **fields):
    path = tmp_path / 'job.json'
    path.write_text(json.dumps({'figures': {figure: fields}}, ensure_ascii=False), encoding='utf-8')
    return path


def test_approved_table_without_a_font_profile_is_not_delivered(tmp_path):
    issue = _issue(tmp_path)
    job = _job(
        tmp_path, '张三-图1', bitmap_plot_vector_text=True,
        series=_series(), texts=[{'text': 'A12', 'x_mm': 4, 'y_mm': 6}],
    )
    out = tmp_path / 'out'
    report = produce(issue, out, job)
    row = report['figures'][0]
    assert row['status'] == 'blocked'
    assert row['route']['route'] == 'bitmap-plot-vector-text'
    assert '依赖本机字体' in row['error']
    assert '期刊成品' in row['error']
    assert list(out.glob('*.pdf')) == []
    assert list(out.glob('*.jpg')) == []


def test_approved_plot_lands_when_the_profile_font_can_be_read(tmp_path):
    font = tmp_path / 'fixture.ttf'
    _font(font, 'A12')
    profile = _profile(tmp_path, font)
    issue = _issue(tmp_path)
    job = _job(
        tmp_path, '张三-图1', bitmap_plot_vector_text=True, font_profile=str(profile),
        series=_series(), texts=[{'text': 'A12', 'x_mm': 4, 'y_mm': 6}],
    )
    out = tmp_path / 'out'
    report = produce(issue, out, job)
    row = report['figures'][0]
    assert row['status'] == 'delivered'
    assert row['stroke_pt'] == 0.5
    assert row['bitmap_marks_are_vector'] is False
    assert row['text_legibility_check'] is False
    assert row['fidelity']['skipped'] is False and row['fidelity']['ok'] is True
    assert row['fidelity']['texts']['missing'] == {}
    delivered = out / '张三-图1.pdf'
    assert delivered.is_file()
    document = fitz.open(delivered)
    assert 'A12' in document[0].get_text()
    assert document[0].get_drawings()[0]['width'] == 0.5
    document.close()


def test_unapproved_table_is_not_drawn(tmp_path):
    issue = _issue(tmp_path)
    job = _job(tmp_path, '张三-图1', series=_series(), texts=[{'text': 'A12', 'x_mm': 4, 'y_mm': 6}])
    out = tmp_path / 'out'
    report = produce(issue, out, job)
    assert report['figures'][0]['status'] == 'needs-owner-approval'
    assert list(out.glob('*.pdf')) == []
    assert list(out.glob('*.jpg')) == []


def test_declared_count_must_match_the_table(tmp_path):
    issue = _issue(tmp_path)
    job = _job(tmp_path, '张三-图1', bitmap_plot_vector_text=True, point_count=500, series=_series(3))
    report = produce(issue, tmp_path / 'out', job)
    assert report['figures'][0]['status'] == 'blocked'
    assert '对不上' in report['figures'][0]['error']
    assert list((tmp_path / 'out').glob('*.pdf')) == []


def test_unmarked_screenshots_stay_gray_without_a_legibility_check(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '李四'
    author.mkdir(parents=True)
    Image.new('RGB', (16, 10), (10, 20, 200)).save(author / '李四-图1-知识图谱.png')
    Image.new('RGB', (16, 10), (10, 20, 200)).save(author / '李四-图2-普通截图.png')
    Image.new('RGB', (16, 10), (10, 20, 200)).save(author / '李四-图3-照片.png')
    report = produce(issue, tmp_path / 'out')
    assert {row['route']['route'] for row in report['figures']} == {'raster-only'}
    assert all(
        row['status'] == 'delivered' and row['text_legibility_check'] is False and row['route']['redraw'] is False
        and row['fidelity'] == {'skipped': True, 'reason': '纯灰度缩放，不核对文字、数字、节点和连线'}
        for row in report['figures']
    )
    assert len(list((tmp_path / 'out').glob('*.jpg'))) == 3
    assert list((tmp_path / 'out').glob('*.pdf')) == []


def test_standalone_chart_without_a_crop_does_not_invent_one(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    Image.new('L', (30, 16), 40).save(author / '张三-图1.png')
    job = _job(tmp_path, '张三-图1', hint='单独统计图')
    out = tmp_path / 'out'
    report = produce(issue, out, job)
    assert report['figures'][0]['status'] == 'needs-vector-redraw'
    assert report['figures'][0]['route']['redraw'] is True
    assert list(out.glob('*.pdf')) == []
    assert list(out.glob('*.jpg')) == []


def test_standalone_chart_is_cropped_and_relabeled_when_the_font_can_be_read(tmp_path):
    font = tmp_path / 'fixture.ttf'
    _font(font, 'A12')
    profile = _profile(tmp_path, font)
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    image = Image.new('RGB', (40, 20), (180, 20, 40))
    image.putpixel((12, 7), (0, 0, 0))
    image.save(author / '单独统计图截图.png', dpi=(10, 10))
    job = _job(
        tmp_path, '张三-图1', font_profile=str(profile), crop=[10, 5, 30, 15],
        texts=[{'text': 'A12', 'x_mm': 4, 'y_mm': 6, 'clear_px': [1, 1, 6, 6]}],
    )
    out = tmp_path / 'out'
    report = produce(issue, out, job)
    assert report['figures'][0]['status'] == 'delivered'
    assert report['figures'][0]['text_legibility_check'] is False
    assert report['figures'][0]['fidelity']['ok'] is True
    assert report['figures'][0]['fidelity']['nodes'].get('unchecked') == '没有节点清单'
    delivered = out / '张三-图1.pdf'
    document = fitz.open(delivered)
    page = document[0]
    assert 'A12' in page.get_text()
    assert page.get_drawings() == []
    pixmap = fitz.Pixmap(document, page.get_images()[0][0])
    assert (pixmap.width, pixmap.height) == (20, 10)
    assert pixmap.pixel(2, 2) == (255,)
    document.close()
    assert list(out.glob('*.jpg')) == []


def test_standalone_chart_without_a_font_is_not_delivered(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    Image.new('L', (40, 20), 40).save(author / '单独统计图.png')
    job = _job(
        tmp_path, '张三-图1', crop=[0, 0, 20, 10],
        texts=[{'text': 'A12', 'x_mm': 1, 'y_mm': 4, 'clear_px': [0, 0, 4, 4]}],
    )
    out = tmp_path / 'out'
    report = produce(issue, out, job)
    assert report['figures'][0]['status'] == 'blocked'
    assert '依赖本机字体' in report['figures'][0]['error']
    assert list(out.glob('*.pdf')) == []
    assert list(out.glob('*.jpg')) == []


def test_a_photo_stays_raster_even_if_the_plot_flag_is_set(tmp_path):
    from PIL import Image as PILImage
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    PILImage.new('RGB', (20, 12), (20, 40, 80)).save(author / '张三-图1.png')
    job = _job(tmp_path, '张三-图1', bitmap_plot_vector_text=True, point_count=500, series=_series())
    out = tmp_path / 'out'
    report = produce(issue, out, job)
    assert report['figures'][0]['route']['route'] == 'raster-only'
    assert report['figures'][0]['status'] == 'delivered'
    assert (out / '张三-图1.jpg').is_file()
    assert not (out / '张三-图1.pdf').exists()
