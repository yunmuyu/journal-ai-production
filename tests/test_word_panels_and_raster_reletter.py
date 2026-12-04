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


def test_mask_overlapping_a_protected_tick_fails_before_render(tmp_path):
    source=tmp_path/"plot.png"
    Image.new("L",(100,100)).save(source)
    record={"source":{"path":source.name,"sha256":sha256(source.read_bytes()).hexdigest()},
            "protected":[[11,10,30,20]],"placement":[1,1,1],
            "labels":[{"id":"tick","box":[1,10,12,20],"anchor":[7,15],
                       "role":"axis-tick","text":"0","axis":"x"}]}
    with pytest.raises(ValueError, match="raster-chart-mask-protected-overlap:tick"):
        compile_registration(record,tmp_path,registry=object())



def test_opt_in_legend_reuses_exact_pixel_swatches_and_keeps_protected_ink(tmp_path):
    from PIL import ImageDraw
    from figure_physical_gate import audit
    from journal_pdf.assets import Assets
    from journal_pdf.fonts import FontRegistry
    from journal_pdf.render import render_one
    from raster_chart_reletter import audit_bitmap_layer

    import os
    profile = os.environ.get("JFW_TEST_FONT_PROFILE")
    if not profile:
        pytest.skip("requires explicit test font profile")
    root = tmp_path / "source"
    root.mkdir()
    src = root / "chart.png"
    im = Image.new("L",(1000,700),255)
    draw = ImageDraw.Draw(im)
    draw.rectangle((90,20,167,89),outline=0)
    draw.line((100,600,900,600),fill=0)
    draw.line((100,100,100,600),fill=0)
    legend_labels, symbols = [], {}
    for i, y in enumerate((25,45,65)):
        ident = f"row-{i}"
        symbols[ident] = [95,y,113,y+12]
        draw.line((97,y+4,110,y+4+i),fill=0)
        draw.rectangle((120,y+2,148,y+8),outline=0)
        legend_labels.append({"id":ident,"role":"legend-label","text":f"Line {i+1}",
                              "box":[118,y,150,y+12]})
    axis_labels = [
        {"id":"xt","role":"axis-title","text":"Time/h","box":[460,665,540,680],"anchor":[500,673]},
        {"id":"yt","role":"axis-title","text":"Value","box":[10,335,30,375],"anchor":[20,355],"rotation":90},
        {"id":"x0","role":"axis-tick","axis":"x","text":"0","box":[298,617,310,631],"anchor":[304,623]},
        {"id":"x1","role":"axis-tick","axis":"x","text":"1","box":[698,617,710,631],"anchor":[704,623]},
        {"id":"y0","role":"axis-tick","axis":"y","text":"0","box":[72,485,85,500],"anchor":[85,493],"align":"right"},
        {"id":"y1","role":"axis-tick","axis":"y","text":"1","box":[72,185,85,200],"anchor":[85,193],"align":"right"},
    ]
    im.save(src)
    record = {"id":"legend","author":"fixture","source":{"path":src.name,"sha256":sha256(src.read_bytes()).hexdigest()},
              "protected":[[98,98,102,603],[98,598,903,603]],"labels":[*axis_labels,*legend_labels],
              "placement":[16,6,.14],
              "legend_reuse":{"mask":[89,19,169,91],"symbols":symbols,
                              "plot":[105,105,900,597],"anchor":[300,260]}}
    reg, assets = FontRegistry(profile), Assets()
    try:
        with pytest.raises(ValueError,match="mask-protected-overlap"):
            compile_registration(record|{"protected":[[88,20,94,30]]},root,reg)
        with pytest.raises(ValueError,match="swatch-unbound"):
            compile_registration(record|{"legend_reuse":record["legend_reuse"]|
                                         {"symbols":symbols|{"row-0":[95,41,113,44]}}},root,reg)
        spec = compile_registration(record,root,reg)
        out = tmp_path / "output"
        report = render_one(spec,reg,assets,root,out)
        pdf = out / report["output_pdf"]
        tier = report["layout"]["layout_evidence"]["widthDecision"]["acceptedTierMm"]
        measured = audit(pdf,report,tier)
        assert measured["ok"], measured["issues"]
        assert measured["legendInkGapsPt"] == [3,3] and measured["frameStrokePt"] == .5
        assert audit_bitmap_layer(pdf,record,root)["pixelEquality"]
        broken = {**report,"layout":{**report["layout"],"texts":[t for t in report["layout"]["texts"]
                                                                 if t["role"]=="legend-label"]}}
        rejected = audit(pdf,broken,tier)
        assert any(i.get("detail")=="raster-chart-axis-vector-text-missing" for i in rejected["issues"])
    finally:
        assets.close()
        reg.close()
