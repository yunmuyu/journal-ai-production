"""Folder in, PDF or JPG out. No november-data.js and no workbench."""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

from production_rules.load import load_rules
from production_rules.names import figure_stem
from production_rules.routing import route_dense_chart, route_source
from production_rules.width import column_tiers

from .intake import discover, expand_office_figures, refusal_for_unconverted, single_office_image


_JOURNAL_PDF_NOT_WIRED = (
    '这是矢量或文档来源。无头生产还没有接上期刊正式出 PDF，'
    '不能把中间文件当成成品。作者目录里不会出现这张图的 PDF。'
)


def _stop_before_intermediate(source: Path, office_member: str | None = None) -> None:
    suffix = source.suffix.lower()
    if suffix == '.docx' or suffix in {'.xlsx', '.xls'}:
        if office_member:
            from .intake import office_media_names
            names = office_media_names(source) or []
            if office_member not in names:
                raise RuntimeError('拆出来的那一张在文档里找不到了，没有交成品。')
            raise RuntimeError(_JOURNAL_PDF_NOT_WIRED + ' 这一张是从文档里单独拆出来的，没有丢掉。')
        prefix = 'word/media/' if suffix == '.docx' else 'xl/media/'
        single_office_image(source, prefix)
        raise RuntimeError(_JOURNAL_PDF_NOT_WIRED)
    if suffix in {'.pdf', '.svg'}:
        raise RuntimeError(_JOURNAL_PDF_NOT_WIRED)
    raise RuntimeError(refusal_for_unconverted(suffix))


def _read_job(path: Path | None) -> dict:
    if path is None:
        return {'version': 1, 'figures': {}}
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    data.setdefault('version', 1)
    data.setdefault('figures', {})
    data.setdefault('unit_decisions', [])
    data.setdefault('owner_decisions', [])
    return data


def _density(figure_job: dict, approved: bool) -> tuple[int, int]:
    """Read the count the route needs. An unapproved count stops before the table is drawn."""
    from .bitmap_plot import series_counts
    declared = 'point_count' in figure_job or 'line_count' in figure_job
    if not approved and declared:
        return int(figure_job.get('point_count') or 0), int(figure_job.get('line_count') or 0)
    counts = series_counts(figure_job['series']) if 'series' in figure_job else None
    points = figure_job.get('point_count')
    lines = figure_job.get('line_count')
    if counts is not None and points is not None and int(points) != counts['points']:
        raise RuntimeError(f'任务里写的点数是 {points}，数值表里是 {counts["points"]}。对不上，没有画出图面。')
    if counts is not None and lines is not None and int(lines) != counts['lines']:
        raise RuntimeError(f'任务里写的线数是 {lines}，数值表里是 {counts["lines"]}。对不上，没有画出图面。')
    if points is None:
        points = counts['points'] if counts else 0
    if lines is None:
        lines = counts['lines'] if counts else 0
    return int(points), int(lines)


def _write_approved_plot(figure_job: dict, job: dict, staged: Path, width_mm: float, rules: dict) -> dict:
    from .bitmap_plot import PlotRefusal, compose_pdf, font_file_for, render_surface, series_counts
    series = figure_job.get('series')
    if not series:
        raise PlotRefusal(
            '任务里已经批准用位图图面加矢量文字，但没有绑定数值表。'
            '不能凭点数编造图面，没有写出成品。'
        )
    series_counts(series)
    texts = figure_job.get('texts')
    if not texts:
        raise PlotRefusal('数值表可以画图面，但没有给出要保留的矢量文字。不把只有点的位图当成成品。')
    profile = figure_job.get('font_profile') or job.get('font_profile')
    if not profile:
        raise PlotRefusal(
            '数值表和文字都在，但没有字体方案，矢量文字叠不上去。'
            '依赖本机字体/素材/Adobe 环境，待本机 Windows 实稿复核。'
            '没有把这张图当成期刊成品。'
        )
    normative = rules['normative']
    surface, meta = render_surface(
        series,
        width_mm=width_mm,
        stroke_pt=float(normative['stroke_pt']),
        dpi=int(normative['raster_floor_dpi_when_resampled']),
    )
    font = font_file_for(Path(profile), texts if isinstance(texts, list) else [])
    pdf = compose_pdf(
        surface,
        width_mm=meta['width_mm'],
        height_mm=meta['height_mm'],
        stroke_pt=float(normative['stroke_pt']),
        margin_pt=float(normative['margin_pt']),
        texts=texts,
        font_file=font,
    )
    staged.write_bytes(pdf)
    return meta


def _write_screenshot_chart(figure_job: dict, job: dict, source: Path, staged: Path, width_mm: float, rules: dict) -> None:
    from .bitmap_plot import PlotRefusal, compose_pdf, crop_screenshot, font_file_for
    texts = figure_job.get('texts')
    if not isinstance(texts, list) or not texts:
        raise PlotRefusal('已经看到图区，但没有给出要改成矢量的文字。看不清就不重绘，没有交成品。')
    clears = []
    for index, row in enumerate(texts, 1):
        if not isinstance(row, dict) or 'clear_px' not in row:
            raise PlotRefusal(f'第 {index} 条文字没有原文字区域。看不清就不重绘，没有交成品。')
        clears.append(row['clear_px'])
    profile = figure_job.get('font_profile') or job.get('font_profile')
    if not profile:
        raise PlotRefusal(
            '图区和文字都在，但没有字体方案，矢量文字叠不上去。'
            '依赖本机字体/素材/Adobe 环境，待本机 Windows 实稿复核。'
            '没有把这张图当成期刊成品。'
        )
    surface, meta = crop_screenshot(source, figure_job.get('crop'), clears, width_mm=width_mm)
    font = font_file_for(Path(profile), texts)
    normative = rules['normative']
    pdf = compose_pdf(
        surface,
        width_mm=meta['width_mm'],
        height_mm=meta['height_mm'],
        stroke_pt=float(normative['stroke_pt']),
        margin_pt=float(normative['margin_pt']),
        texts=texts,
        font_file=font,
        draw_frame=False,
    )
    staged.write_bytes(pdf)


def _inventory_report(staged: Path, source_texts: list[str], source_nodes, source_edges, output_nodes, output_edges) -> dict:
    import sys
    direct = Path(__file__).resolve().parents[1] / 'direct-pdf'
    if str(direct) not in sys.path:
        sys.path.insert(0, str(direct))
    import pymupdf as fitz
    from figure_audit.guard_checks import inventory_leaks
    from figure_audit.guard_core import spans_of
    document = fitz.open(staged)
    try:
        written = [span['text'] for span in spans_of(document[0])]
    finally:
        document.close()
    report = inventory_leaks(
        {'texts': source_texts, 'nodes': source_nodes, 'edges': source_edges},
        {'texts': written, 'nodes': output_nodes, 'edges': output_edges},
    )
    if not report['ok']:
        staged.unlink(missing_ok=True)
        names = {'texts': '文字', 'numbers': '数字', 'nodes': '节点', 'edges': '连线'}
        leaked = '、'.join(names[key] for key in report['leaked'])
        raise RuntimeError(f'成品和来源对不上：{leaked}。没有放进作者目录。')
    return report


def _column_mm(job, rules) -> float:
    mode = job.get('column') or 'auto'
    tiers = column_tiers(mode, {'policy': job, 'series': job.get('series') or []}, job.get('kind'))
    return float(tiers[0])


def _raster(source: Path, destination: Path, width_mm: float) -> dict:
    import sys
    portable = Path(__file__).resolve().parents[1]
    if str(portable) not in sys.path:
        sys.path.insert(0, str(portable))
    from PIL import Image
    from task_quality.storage import ref
    from raster import render
    with Image.open(source) as image:
        dpi = image.info.get('dpi') or (300, 300)
        physical = image.width / float(dpi[0]) * 25.4
    width = min(physical, width_mm)
    plan = {
        'version': 1,
        'inputs': [{**ref(source), 'crop': None}],
        'layout': {'mode': 'single', 'gap_px': 0},
        'output': str(destination),
        'width_mm': width,
        'quality': 95,
    }
    rules = load_rules()['normative']
    if physical > width_mm + 1e-6:
        plan['target_dpi'] = int(rules['raster_floor_dpi_when_resampled'])
    return render(plan)


def _deliver(source: Path, author: str, number: str, suffix: str, output_root: Path | None, input_root: Path) -> Path:
    stem = figure_stem(author, number)
    folder = output_root if output_root is not None else source.parent
    # Default is the author's own folder. An explicit --output replaces that.
    if output_root is None and source.parent.resolve() != input_root.resolve():
        folder = source.parent
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / f'{stem}{suffix}'
    if destination.exists():
        raise FileExistsError(f'输出已存在，不覆盖：{destination}')
    if destination.resolve() == source.resolve():
        raise FileExistsError('不能覆盖来源文件')
    return destination


def produce(input_dir: Path, output_dir: Path | None = None, job_path: Path | None = None) -> dict:
    if sys.platform == 'linux' and not input_dir.is_dir():
        raise NotADirectoryError(f'输入目录不存在或不可用：{input_dir}')
    rules = load_rules()
    job = _read_job(job_path)
    figures = expand_office_figures(discover(input_dir, job))
    grouped: dict[str, list[str]] = {}
    for figure in figures:
        grouped.setdefault(figure['id'], []).append(figure['path'])
    duplicate_ids = {ident for ident, paths in grouped.items() if len(paths) > 1}
    rows = []
    work = (output_dir or input_dir) / '.headless-work'
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    for figure in figures:
        if figure['id'] in duplicate_ids:
            paths = grouped[figure['id']]
            rows.append({
                'id': figure['id'],
                'source': figure['path'],
                'status': 'blocked',
                'error': (
                    f'有 {len(paths)} 份来源都被收成「{figure["id"]}」。'
                    '这次一份都不做，避免悄悄只用其中一份。请在文件名里写清图号。'
                ),
                'colliding_sources': paths,
            })
            continue
        if figure.get('office_blocked'):
            rows.append({
                'id': figure['id'],
                'source': figure['path'],
                'status': 'blocked',
                'error': figure['office_blocked'],
            })
            continue
        figure_job = (job.get('figures') or {}).get(figure['id'], {})
        hint = figure_job.get('hint')
        decision = route_source(figure['path'], hint)
        approved_plot = figure_job.get('bitmap_plot_vector_text') is True
        row = {'id': figure['id'], 'source': figure['path'], 'route': decision, 'status': 'skipped'}
        source = Path(figure['path'])
        try:
            if (
                'point_count' in figure_job or 'line_count' in figure_job
                or 'series' in figure_job or approved_plot
            ) and decision['route'] != 'raster-only':
                points, lines = _density(figure_job, approved_plot)
                decision = route_dense_chart(points, lines, approved=approved_plot)
                row['route'] = decision
            if decision['route'] == 'raster-only':
                destination = _deliver(source, figure['author'], figure['number'], '.jpg', output_dir, input_dir)
                staged = work / f"{figure['id']}.jpg"
                evidence = _raster(source, staged, _column_mm(job, rules))
                shutil.copyfile(staged, destination)
                row.update(status='delivered', output=str(destination), tool='public-raster',
                           automatic_qa=['format', 'size', 'grayscale'], text_legibility_check=False,
                           width_mm=evidence['output']['width_mm'],
                           fidelity={'skipped': True, 'reason': '纯灰度缩放，不核对文字、数字、节点和连线'})
            elif decision['route'] == 'screenshot-chart':
                if figure_job.get('crop') is None:
                    row.update(status='needs-vector-redraw',
                               message='单独统计图截图要裁出图区并重做文字。本轮不凭空造数据。请在 job.json 给出图区。')
                else:
                    destination = _deliver(source, figure['author'], figure['number'], '.pdf', output_dir, input_dir)
                    staged = work / f"{figure['id']}.pdf"
                    _write_screenshot_chart(figure_job, job, source, staged, _column_mm(job, rules), rules)
                    fidelity = _inventory_report(
                        staged,
                        [item['text'] for item in figure_job['texts'] if isinstance(item, dict) and isinstance(item.get('text'), str)],
                        None, None, None, None,
                    )
                    shutil.copyfile(staged, destination)
                    row.update(
                        status='delivered', output=str(destination), tool='screenshot-chart',
                        automatic_qa=['format', 'grayscale', 'vector-text'],
                        text_legibility_check=False, redraw=True, fidelity=fidelity,
                        font_note='截图文字改成了矢量。正式宋体、汉仪中宋简和 Times New Roman 仍要在本机 Windows 上复核。',
                    )
            elif decision['route'] == 'needs-owner-approval':
                row.update(status='needs-owner-approval', message=decision['reason'],
                           approval_field=decision.get('approval_field'))
            elif decision['route'] == 'bitmap-plot-vector-text':
                destination = _deliver(source, figure['author'], figure['number'], '.pdf', output_dir, input_dir)
                staged = work / f"{figure['id']}.pdf"
                meta = _write_approved_plot(figure_job, job, staged, _column_mm(job, rules), rules)
                from .bitmap_plot import series_counts
                counts = series_counts(figure_job['series'])
                fidelity = _inventory_report(
                    staged,
                    [row['text'] for row in figure_job['texts'] if isinstance(row, dict) and isinstance(row.get('text'), str)],
                    counts['points'], counts['segments'], meta['points'], meta['segments'],
                )
                shutil.copyfile(staged, destination)
                row.update(
                    status='delivered', output=str(destination), tool='bitmap-plot-vector-text',
                    automatic_qa=['format', 'grayscale', 'vector-text', 'frame-stroke'],
                    text_legibility_check=False, bitmap_marks_are_vector=False,
                    stroke_pt=meta['stroke_pt'], bitmap_mark_stroke_px=meta['stroke_px'],
                    points=meta['points'], segments=meta['segments'], fidelity=fidelity,
                    font_note='矢量文字用的是任务里已经配好的字体方案。正式宋体、汉仪中宋简和 Times New Roman 仍要在本机 Windows 上复核。',
                )
            else:
                # PDF、SVG、Word、Excel 以前只转出临时 PDF 就报完成。正式出图还没接上，不能把半成品交出去。
                _stop_before_intermediate(source, figure.get('office_member'))
            row['unit_decisions'] = job.get('unit_decisions') or []
        except Exception as error:
            row.update(status='blocked', error=str(error))
        if 'fidelity' not in row:
            row['fidelity'] = {'skipped': True, 'reason': '没有矢量成品，对账没有可比较的成稿'}
        rows.append(row)
    report = {
        'version': 1,
        'rules_version': rules.get('version'),
        'input': str(input_dir),
        'output': str(output_dir) if output_dir else 'author-folder',
        'workbench': False,
        'figures': rows,
        'open_questions': [item['id'] for item in rules.get('open_questions') or []],
    }
    report_path = (output_dir or input_dir) / 'produce-report.json'
    if output_dir is None and report_path.exists():
        report_path = input_dir / 'produce-report.json'
    # The report is not a source figure. Replace only this generated file.
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    report['report'] = str(report_path)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='无头生产：不启动工作台，不读 november-data.js')
    parser.add_argument('--input', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--job', type=Path)
    args = parser.parse_args(argv)
    report = produce(args.input.resolve(), args.output.resolve() if args.output else None, args.job.resolve() if args.job else None)
    print(json.dumps({key: report[key] for key in ('report', 'output', 'figures')}, ensure_ascii=False))
    if any(row['status'] == 'blocked' for row in report['figures']):
        return 1
    return 0
