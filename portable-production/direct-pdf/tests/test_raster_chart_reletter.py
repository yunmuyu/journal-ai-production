import hashlib
from pathlib import Path

from PIL import Image

from journal_pdf.assets import Assets
from journal_pdf.render import compile_figure


def test_raster_chart_categories_stay_out_of_numeric_precision_groups(reg, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from raster_chart_reletter import compile_registration

    bitmap = tmp_path / "body.png"
    Image.new("L", (300, 170), 255).save(bitmap)
    labels = [
        {"id": "xt", "text": "Category", "box": [100,140,150,154], "anchor": [130,146], "role": "axis-title"},
        {"id": "yt", "text": "Value", "box": [1,50,10,100], "anchor": [8,80], "role": "axis-title", "rotation": 90},
        {"id": "a", "text": "接收灵敏度", "box": [75,121,105,134], "anchor": [85,130], "role": "axis-category", "axis": "x"},
        {"id": "b", "text": "发射功率", "box": [108,121,137,134], "anchor": [139,130], "role": "axis-category", "axis": "x"},
        {"id": "y", "text": "2", "box": [20,33,29,45], "anchor": [29,39], "role": "axis-tick", "axis": "y", "align": "right"},
    ]
    registration = {"id": "mixed-axes", "author": "Synthetic", "placement": [18,6,.45],
                    "source": {"path": bitmap.name, "sha256": hashlib.sha256(bitmap.read_bytes()).hexdigest()},
                    "protected": [[35,25,260,115]], "labels": labels}
    spec = compile_registration(registration, tmp_path, reg)
    assert spec["axis_tick_groups"] == [{"id": "y", "text_ids": ["y"]}]
    assert spec["axis_label_gap_checks"][0]["tick_ids"] == ["a", "b"]
    chosen=[item for item in spec["texts"] if item["id"] in ("a","b")]
    assert {item["rotation"] for item in chosen} == {0}
    assert all(len(item["text"].splitlines())==2 for item in chosen)
    assets = Assets()
    try:
        scene = compile_figure(spec, reg, assets, tmp_path)
        assert len(scene.axis_label_gap_checks) == 2
        items=[item for item in scene.texts if item["id"] in ("a","b")]
        assert abs(items[0]["position"]["bbox"][1]-items[1]["position"]["bbox"][1])<.01
        for item in items:
            glyphs=item["measurement"]["glyphs"]
            first=max(g["ink"][3] for g in glyphs if g["line"]==0)
            second=min(g["ink"][1] for g in glyphs if g["line"]==1)
            assert abs(second-first-3)<.01
    finally:
        assets.close()


def test_auto_width_reports_verified_jump_at_eight_pt(reg, tmp_path, monkeypatch):
    from journal_pdf.render import render_one

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from figure_physical_gate import audit
    spec = {"kind": "scene", "synthetic": True, "id": "width-jump", "author": "Synthetic",
            "width_pt": 300, "height_pt": 58,
            "policy": {"strict_route": "flowchart-80mm-8pt", "column": "auto",
                       "targetWidthMm": 80, "maxWidthMm": 160, "design_font_size_pt": 8},
            "texts": [{"id": "txt", "text": "Start", "x": 18, "y": 20},
                      {"id": "end", "text": "End", "x": 280, "y": 40}]}
    assets = Assets()
    try:
        scene = compile_figure(spec, reg, assets, tmp_path)
        evidence = scene.layout_evidence["widthDecision"]
        assert evidence["acceptedTierMm"] == 160
        assert evidence["note"] == "已自动升双栏（80 → 160 mm）"
        assert evidence["reasons"] == ["width-at-required-font"]
        assert scene.size == 8
        out = tmp_path / "out"
        source = tmp_path / "source"
        source.mkdir()
        report = render_one(spec, reg, assets, source, out, write_preview=False)
        assert report["layout"]["layout_evidence"]["widthDecision"] == evidence
        physical = audit(out / report["output_pdf"], report, 160)
        assert physical["ok"] and 80 < physical["actualWidthMm"] <= 160
    finally:
        assets.close()


def test_plot_annotation_lifts_and_blocks_if_protected_ink_has_no_safe_space(reg, monkeypatch):
    import pytest
    from PIL import ImageDraw

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from raster_chart_reletter import overlaps_protected, place_plot_labels, protected_ink, text_box

    body=Image.new("L",(100,100),255)
    ImageDraw.Draw(body).rectangle((10,34,85,80),fill=0)
    label={"id":"value","text":"3","x":40,"y":33,"role":"numeric-value","rotation":0,"align":"center"}
    target=[0,0,100,100]
    obstacles=protected_ink(body,[(10,34,86,81)])
    assert overlaps_protected(text_box(label,reg),obstacles,target,3)
    place_plot_labels([label],reg,obstacles,target)
    assert label["y"] < 33
    assert not overlaps_protected(text_box(label,reg),obstacles,target,3)
    with pytest.raises(ValueError,match="cannot clear protected ink"):
        place_plot_labels([label],reg,Image.new("L",(100,100),255),target)
