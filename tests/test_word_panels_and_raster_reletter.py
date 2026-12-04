from hashlib import sha256
from pathlib import Path
import sys

from PIL import Image
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"scripts"))
from raster_chart_reletter import compile_registration
from word_panel_routes import panel_figures


def test_panel_numbers_require_explicit_order_and_independent_media():
    members=[{"sha256":str(i),"cropOccurrenceCount":1,"object_paragraph_index":8} for i in range(2)]
    figure={"number":"5","caption":"（a）版图（b）实物图","paragraph":10,"members":members}
    panels=panel_figures(figure,{"5"})
    assert [(p["number"],p["members"]) for p in panels]==[("5.1",[members[0]]),("5.2",[members[1]])]
    assert not panel_figures(figure,{"5","5.1"})
    assert not panel_figures(figure|{"caption":"两张照片"},set())
    assert not panel_figures(figure|{"members":members[:1]},set())
    assert not panel_figures(figure|{"members":[members[0]]*2},set())


def test_mask_touching_a_protected_tick_fails_before_render(tmp_path):
    source=tmp_path/"plot.png"
    Image.new("L",(100,100)).save(source)
    record={"source":{"path":source.name,"sha256":sha256(source.read_bytes()).hexdigest()},
            "protected":[[12,10,30,20]],"placement":[1,1,1],
            "labels":[{"id":"tick","box":[1,10,12,20],"anchor":[7,15],
                       "role":"axis-tick","text":"0","axis":"x"}]}
    with pytest.raises(ValueError, match="raster-chart-mask-protected-overlap:tick"):
        compile_registration(record,tmp_path)
