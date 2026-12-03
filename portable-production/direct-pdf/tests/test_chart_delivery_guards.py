import pytest
from journal_pdf.axis_units import validate_chart_axis_title
from journal_pdf.charts import chart
from journal_pdf.common import FigureError


@pytest.mark.parametrize("axis_title", ["终端负载（节点数）", "终端负载/节点数", "终端负载/(节点数)"])
def test_count_cannot_be_formatted_as_a_unit(axis_title):
    with pytest.raises(FigureError, match="终端节点数"):
        validate_chart_axis_title(axis_title, "x")


def test_axis_semantics_require_evidence_only_where_a_unit_is_ambiguous():
    validate_chart_axis_title("终端节点数", "x")
    validate_chart_axis_title("端到端延迟(ms)", "y")
    with pytest.raises(FigureError, match="尚未核实"):
        validate_chart_axis_title("终端负载（类别）", "x")


def test_chart_panels_require_separate_exports_by_default():
    with pytest.raises(FigureError, match="拆成独立图件"):
        chart({"panels": [{}, {}, {}, {}]}, None, 8, None, None)

def test_chart_fit_rebuilds_plot_at_eight_points(monkeypatch):
    from journal_pdf import render
    from journal_pdf.scene import Scene

    calls = []
    def fake_chart(spec, reg, size, assets, root):
        width = spec.get("plot_width_pt", 230)
        calls.append((width, size))
        return Scene(reg, size).finish(width + 18, 100)

    monkeypatch.setattr(render, 'chart', fake_chart)
    result = render.compile_figure(
        {"kind": "chart", "plot_width_pt": 230}, None, None, None)
    assert len(calls) == 2 and calls[1][0] < calls[0][0]
    assert [size for _, size in calls] == [8, 8]
    assert result.layout_evidence['fit_attempts'][0]['whole_artwork_scale'] == 1


def test_four_page_chart_batch_requires_all_four_separate_specs(tmp_path):
    import json
    import pymupdf
    from journal_pdf.batch import load_batch

    source = tmp_path / 'original.pdf'
    with pymupdf.open() as doc:
        for _ in range(4):
            doc.new_page()
        doc.save(source)
    manifest = tmp_path / 'batch.json'
    files = []
    labels = []
    for i in range(4):
        label = 'chen5' + chr(97+i)
        name = label + '.json'
        (tmp_path / name).write_text(json.dumps({
            'id': label, 'kind': 'chart', 'source_kind': 'pdf',
            'source': 'original.pdf', 'page': i, 'plot_title': f'({chr(97+i)}) Example',
        }), encoding='utf-8')
        files.append(name)
        labels.append(label)
    def save_batch(n):
        manifest.write_text(json.dumps({
            'version': 1, 'source_root': '.', 'specs': files[:n],
            'expected_export_ids': labels[:n],
        }), encoding='utf-8')

    save_batch(3)
    with pytest.raises(FigureError, match='独立的子图 PDF'):
        load_batch(manifest)
    save_batch(4)
    assert len(load_batch(manifest)[1]) == 4

def test_y_title_left_of_ticks_still_requires_vertical_orientation():
    from journal_pdf.scene import Scene, audit_scene
    scene = Scene(None, 8).finish(80, 80)
    title = {'id': 'ytitle', 'role': 'axis-title', 'owner': None, 'content': 'Title', 'measurement': {'size': 8, 'text': 'Title'},
             'position': {'bbox': [5, 20, 12, 40], 'rotation': 0}}
    tick = {'id': 'ytick0', 'role': 'axis-tick', 'owner': None, 'content': '1', 'measurement': {'size': 8, 'text': '1'}, 'position': {'bbox': [15, 25, 20, 29]}}
    scene.texts = [title, tick]
    scene.axis_label_gap_checks = [
        {'title_id': 'ytitle', 'tick_ids': ['ytick0'], 'gap_pt': 3, 'side': 'left'}]
    assert any(i['code'] == 'vertical_axis_title_required' for i in audit_scene(scene))

def test_simple_chart_starts_at_60mm_and_records_blocked_tier(monkeypatch):
    from journal_pdf import render
    from journal_pdf.scene import Scene

    def fake_chart(spec, reg, size, assets, root):
        width = spec.get('plot_width_pt', 200)
        if width < 175:
            raise FigureError('legend_must_be_inside', '图例放不下')
        return Scene(reg, size).finish(width, 100)

    monkeypatch.setattr(render, 'chart', fake_chart)
    result = render.compile_figure({"kind": "chart", "plot_width_pt": 200}, None, None, None)
    trials = result.layout_evidence['tier_log']
    assert [entry['column_mm'] for entry in trials] == [60, 80]
    assert trials[0]['reason'] == 'legend_must_be_inside'
    assert trials[1]['font_pt'] == 8
