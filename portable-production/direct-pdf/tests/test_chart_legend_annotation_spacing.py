import pytest

from journal_pdf.charts import require_legend_annotation_clearance
from journal_pdf.common import FigureError


@pytest.mark.parametrize('label', ([10, 7, 13, 13], [11, 12.9, 15, 19]))
def test_blocks_legend_overlapping_or_too_close_to_value(label):
    with pytest.raises(FigureError) as failure:
        require_legend_annotation_clearance([0, 0, 12, 10], [('bar-value', label)], 8)
    assert failure.value.code == 'legend_annotation_clearance'


def test_accepts_three_point_gap_scaled_with_chart_size():
    require_legend_annotation_clearance([0, 0, 12, 10], [('bar-value', [8, 12.4, 14, 20])], 6.4)
