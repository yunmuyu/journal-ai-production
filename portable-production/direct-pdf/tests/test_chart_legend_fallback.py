import pytest

from journal_pdf.common import FigureError
from journal_pdf.assets import Assets
from journal_pdf.render import compile_figure


@pytest.mark.parametrize("placement", ["auto-inside", "outside-top"])
def test_legend_reserves_headroom_when_it_must_go_outside(reg, tmp_path, placement):
    source = tmp_path / 'chart.svg'
    source.write_text('''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 120 120">
    <g id="axes_1"><g id="curve"><path d="M0 0 L100 0 L100 100 L0 100 Z" fill="none" stroke="black"/></g>
    <g id="legend_1"><g id="sample"><path d="M0 0 L10 0" stroke="black"/></g></g></g></svg>''', encoding='utf-8')
    spec = {'kind': 'chart', 'source_kind': 'svg', 'source': 'chart.svg',
            'axes_id': 'axes_1', 'legend_source_id': 'legend_1',
            'plot_clip': [0, 0, 100, 100], 'axis_frame_source': [0, 0, 100, 100],
            'plot_width_pt': 40, 'tick_length_source_units': 0,
            'x_ticks': [{'text': '0', 'position': 0}, {'text': '1', 'position': 100}],
            'y_ticks': [{'text': '0', 'position': 100}, {'text': '1', 'position': 0}],
            'x_title': 'Time(s)', 'y_title': 'Value(V)', 'legend_placement': placement,
            'legend_frame': False, 'plot_title': 'Original title',
            'protected_path_points': [[[0, 0], [100, 0], [100, 100], [0, 100], [0, 0]]],
            'series': [{'id': 'curve', 'label': 'Original curve label', 'source_group': 'curve',
                        'swatch_group': 'sample', 'swatch_clip': [0, -1, 10, 1]}]}
    assets = Assets()
    try:
        scene=compile_figure(spec, reg, assets, tmp_path)
        assert scene.layout_evidence['legend_placement']=='outside-top'
    finally:
        assets.close()

def test_explicit_outside_legend_is_rejected_before_opening_source():
    with pytest.raises(FigureError, match='绘图区内'):
        compile_figure({'kind': 'chart', 'legend_placement': 'outside-top'},
                       None, None, None)


def test_corner_selection_stops_on_oversize_and_uses_clear_inside_corner():
    from journal_pdf.charts import _inside_legend_corner
    plot = [0, 0, 100, 80]
    assert _inside_legend_corner(plot, 36, 15, [[[64, 10], [98, 10]]], 1) == (4, 5)
    with pytest.raises(FigureError, match='图内'):
        _inside_legend_corner(plot, 101, 15, [], 1)
