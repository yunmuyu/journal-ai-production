import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image
from headless.produce import main, produce


def write_office(path: Path, prefix: str, count: int) -> None:
    with zipfile.ZipFile(path, 'w') as package:
        for index in range(count):
            package.writestr(f'{prefix}image{index}.png', b'png')


def test_raster_screenshot_lands_in_the_author_folder(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    Image.new('RGB', (30, 20), (180, 20, 40)).save(author / '张三-图1.png')
    report = produce(issue)
    delivered = author / '张三-图1.jpg'
    assert delivered.is_file()
    assert (author / '张三-图1.png').is_file()
    assert report['figures'][0]['status'] == 'delivered'
    assert report['figures'][0]['text_legibility_check'] is False
    with Image.open(delivered) as image:
        assert image.mode == 'L'


def test_web_page_hint_is_not_redrawn(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '李四'
    author.mkdir(parents=True)
    Image.new('RGB', (20, 20), (10, 20, 200)).save(author / '页面.png')
    job = tmp_path / 'job.json'
    job.write_text('{"figures":{"李四-图1":{"hint":"网页截图"}}}', encoding='utf-8')
    report = produce(issue, tmp_path / 'out', job)
    assert report['figures'][0]['route']['route'] == 'raster-only'
    assert report['figures'][0]['route']['redraw'] is False


def test_raster_only_run_still_succeeds(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    Image.new('RGB', (30, 20), (180, 20, 40)).save(author / '张三-图1.png')
    code = main(['--input', str(issue), '--output', str(tmp_path / 'out')])
    assert code == 0
    assert (tmp_path / 'out' / '张三-图1.jpg').is_file()


def test_vector_pdf_is_blocked_instead_of_an_intermediate(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    (author / '张三-图1.pdf').write_bytes(b'%PDF-1.4\n')
    out = tmp_path / 'out'
    report = produce(issue, out)
    row = report['figures'][0]
    assert row['status'] == 'blocked'
    assert '正式出 PDF' in row['error']
    assert 'intermediate_pdf' not in row
    assert not (out / '张三-图1.pdf').exists()
    assert list((out / '.headless-work').rglob('*.pdf')) == []
    assert (author / '张三-图1.pdf').is_file()


def test_svg_and_docx_stop_before_a_fake_delivery(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    (author / '张三-图1.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding='utf-8')
    write_office(author / '张三-图2.docx', 'word/media/', 1)
    report = produce(issue, tmp_path / 'out')
    assert [row['status'] for row in report['figures']] == ['blocked', 'blocked']
    assert all('正式出 PDF' in row['error'] for row in report['figures'])
    assert list((tmp_path / 'out').glob('*.pdf')) == []


def test_duplicate_figure_numbers_block_every_copy(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    Image.new('RGB', (20, 20), (1, 2, 3)).save(author / '张三-图1.png')
    Image.new('RGB', (20, 20), (4, 5, 6)).save(author / '张三-图1-副本.png')
    Image.new('RGB', (20, 20), (7, 8, 9)).save(author / '张三-图2.png')
    out = tmp_path / 'out'
    report = produce(issue, out)
    blocked = [row for row in report['figures'] if row['id'] == '张三-图1']
    assert len(blocked) == 2
    assert {row['status'] for row in blocked} == {'blocked'}
    assert all('一份都不做' in row['error'] for row in blocked)
    assert not (out / '张三-图1.jpg').exists()
    delivered = next(row for row in report['figures'] if row['id'] == '张三-图2')
    assert delivered['status'] == 'delivered'
    assert (out / '张三-图2.jpg').is_file()


def test_unnumbered_files_do_not_silently_share_figure_1(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '李四'
    author.mkdir(parents=True)
    Image.new('L', (10, 10), 20).save(author / '甲.png')
    Image.new('L', (10, 10), 40).save(author / '乙.png')
    report = produce(issue, tmp_path / 'out')
    assert [row['id'] for row in report['figures']] == ['李四-图1', '李四-图1']
    assert {row['status'] for row in report['figures']} == {'blocked'}
    assert list((tmp_path / 'out').glob('*.jpg')) == []


def test_visio_powerpoint_and_old_excel_are_reported_instead_of_dropped(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    (author / '张三-图1.vsdx').write_bytes(b'visio')
    (author / '张三-图2.pptx').write_bytes(b'ppt')
    (author / '张三-图3.xls').write_bytes(b'xls')
    (author / '张三-图4.vsd').write_bytes(b'visio')
    (author / '张三-图5.ppt').write_bytes(b'ppt')
    (author / '张三-图6.VSDX').write_bytes(b'visio')
    (author / '备注.txt').write_text('不是图', encoding='utf-8')
    report = produce(issue, tmp_path / 'out')
    by_name = {Path(row['source']).name: row for row in report['figures']}
    assert set(by_name) == {
        '张三-图1.vsdx', '张三-图2.pptx', '张三-图3.xls', '张三-图4.vsd', '张三-图5.ppt', '张三-图6.VSDX',
    }
    assert by_name['张三-图1.vsdx']['status'] == 'blocked'
    assert 'Visio' in by_name['张三-图1.vsdx']['error']
    assert '没有丢掉' in by_name['张三-图1.vsdx']['error']
    assert 'PowerPoint' in by_name['张三-图2.pptx']['error']
    assert '没有丢掉' in by_name['张三-图5.ppt']['error']
    assert 'Visio' in by_name['张三-图6.VSDX']['error']
    assert '不是可直接抽出图片的文档' in by_name['张三-图3.xls']['error']
    assert list((tmp_path / 'out').glob('*.pdf')) == []


def test_office_package_splits_every_picture_and_drops_none(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    write_office(author / '张三-图1.docx', 'word/media/', 2)
    write_office(author / '张三-图2.xlsx', 'xl/media/', 3)
    write_office(author / '张三-图3.docx', 'word/media/', 0)
    write_office(author / '张三-图4.xlsx', 'xl/media/', 1)
    (author / '张三-图5.docx').write_bytes(b'PK')
    write_office(author / '张三-图6.2.docx', 'word/media/', 2)
    report = produce(issue, tmp_path / 'out')
    grouped = {}
    for row in report['figures']:
        grouped.setdefault(Path(row['source']).name, []).append(row)
    docx = grouped['张三-图1.docx']
    assert [row['id'] for row in docx] == ['张三-图1.1', '张三-图1.2']
    assert all(row['status'] == 'blocked' and '正式出 PDF' in row['error'] and '没有丢掉' in row['error'] for row in docx)
    excel = grouped['张三-图2.xlsx']
    assert [row['id'] for row in excel] == ['张三-图2.1', '张三-图2.2', '张三-图2.3']
    assert all('正式出 PDF' in row['error'] for row in excel)
    assert '没有可抽出的图片' in grouped['张三-图3.docx'][0]['error']
    assert grouped['张三-图4.xlsx'][0]['id'] == '张三-图4'
    assert '正式出 PDF' in grouped['张三-图4.xlsx'][0]['error']
    assert '不是可直接抽出图片的文档' in grouped['张三-图5.docx'][0]['error']
    nested = grouped['张三-图6.2.docx'][0]
    assert nested['id'] == '张三-图6.2'
    assert nested['status'] == 'blocked'
    assert '字母号' in nested['error']
    assert all('.A' not in row['id'] and not any(char.isalpha() for char in row['id'].split('-图', 1)[-1]) for row in report['figures'])
    assert list((tmp_path / 'out').rglob('*.pdf')) == []


def test_emf_is_blocked_with_the_local_tool_reason(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    (author / '张三-图1.emf').write_bytes(b'not-a-real-emf')
    report = produce(issue, tmp_path / 'out')
    assert len(report['figures']) == 1
    assert report['figures'][0]['status'] == 'blocked'
    assert 'Inkscape' in report['figures'][0]['error']
    assert not (tmp_path / 'out' / '张三-图1.pdf').exists()


def test_approved_dense_chart_is_not_reported_as_finished(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    (author / '张三-图1.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding='utf-8')
    job = tmp_path / 'job.json'
    job.write_text(
        json.dumps({'figures': {'张三-图1': {'point_count': 500, 'bitmap_plot_vector_text': True}}}, ensure_ascii=False),
        encoding='utf-8',
    )
    out = tmp_path / 'out'
    code = main(['--input', str(issue), '--output', str(out), '--job', str(job)])
    report = json.loads((out / 'produce-report.json').read_text(encoding='utf-8'))
    row = report['figures'][0]
    assert code == 1
    assert row['status'] == 'blocked'
    assert row['route']['route'] == 'bitmap-plot-vector-text'
    assert '没有写出成品' in row['error']
    assert list(out.glob('*.pdf')) == []
    assert list(out.glob('*.jpg')) == []


def test_dense_chart_without_approval_still_asks(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    (author / '张三-图1.svg').write_text('<svg xmlns="http://www.w3.org/2000/svg"/>', encoding='utf-8')
    job = tmp_path / 'job.json'
    job.write_text(json.dumps({'figures': {'张三-图1': {'point_count': 500}}}), encoding='utf-8')
    report = produce(issue, tmp_path / 'out', job)
    assert report['figures'][0]['status'] == 'needs-owner-approval'
    assert report['figures'][0]['route']['route'] == 'needs-owner-approval'


def test_one_blocked_figure_fails_the_run_even_when_another_is_delivered(tmp_path):
    issue = tmp_path / 'issue'
    author = issue / '张三'
    author.mkdir(parents=True)
    Image.new('RGB', (30, 20), (10, 20, 30)).save(author / '张三-图1.png')
    (author / '张三-图2.pdf').write_bytes(b'%PDF-1.4\n')
    out = tmp_path / 'out'
    code = main(['--input', str(issue), '--output', str(out)])
    assert code == 1
    assert (out / '张三-图1.jpg').is_file()
    assert not (out / '张三-图2.pdf').exists()
