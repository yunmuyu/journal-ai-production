from pathlib import Path

from PIL import Image
import pytest

from raster.render import RasterError, render
from task_quality.storage import ref


def test_single_and_paired_screens_share_width(tmp_path: Path) -> None:
    inputs = []
    for index, size in enumerate([(717, 1518), (730, 1536)]):
        source = tmp_path / f'screen{index}.png'
        Image.new('L', size, 32 + 64 * index).save(source)
        inputs.append({**ref(source), 'crop': None})
    plan = dict(version=1, inputs=inputs, layout={'mode': 'screen-row'},
        output=str(tmp_path / 'pair.jpg'), width_mm=80, target_dpi=600)
    pair = render(plan)
    single = render({**plan, 'inputs': inputs[:1], 'width_mm': 38.5, 'output': str(tmp_path / 'single.jpg')})
    assert single['inputs'][0]['panel_width_mm'] == pytest.approx(38.5, abs=.06)
    assert [p['panel_width_mm'] for p in pair['inputs']] == pytest.approx([38.5, 38.5], abs=.06)
    assert single['screen_gap_mm'] is None
    assert pair['screen_gap_mm'] == pytest.approx(3, abs=.12)
    with Image.open(tmp_path / 'pair.jpg') as jpg:
        assert jpg.getpixel((20, 20)) < 50
        assert jpg.getpixel((jpg.width - 20, 20)) in range(90, 103)
        assert jpg.getpixel((jpg.width // 2, 20)) > 245
    for layout, expected in [({'mode': 'screen-row'}, 'screen_row_width'),
            ({'mode': 'row', 'gap_px': 0}, 'screen_layout_required')]:
        rejected = tmp_path / 'rejected.jpg'
        with pytest.raises(RasterError, match=expected):
            render({**plan, 'layout': layout, 'width_mm': 38.5, 'output': str(rejected)})
        assert not rejected.exists()
    photo = render({**plan, 'inputs': inputs[:1], 'layout': {'mode': 'single', 'gap_px': 0},
        'non_screen_basis': '原稿说明为狭长设备照片', 'width_mm': 60, 'output': str(tmp_path / 'photo.jpg')})
    assert photo['output']['width_mm'] == pytest.approx(60, abs=.05)
