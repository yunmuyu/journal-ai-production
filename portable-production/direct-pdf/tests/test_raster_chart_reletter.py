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
        {"id": "a", "text": "Long category", "box": [75,121,105,134], "anchor": [85,130], "role": "axis-category", "axis": "x"},
        {"id": "b", "text": "Other category", "box": [108,121,137,134], "anchor": [123,130], "role": "axis-category", "axis": "x"},
        {"id": "y", "text": "2", "box": [20,33,29,45], "anchor": [29,39], "role": "axis-tick", "axis": "y", "align": "right"},
    ]
    registration = {"id": "mixed-axes", "author": "Synthetic", "placement": [18,6,.45],
                    "source": {"path": bitmap.name, "sha256": hashlib.sha256(bitmap.read_bytes()).hexdigest()},
                    "protected": [[35,25,260,115]], "labels": labels}
    spec = compile_registration(registration, tmp_path, reg)
    assert spec["axis_tick_groups"] == [{"id": "y", "text_ids": ["y"]}]
    assert spec["axis_label_gap_checks"][0]["tick_ids"] == ["a", "b"]
    assert {item["rotation"] for item in spec["texts"] if item["id"] in ("a", "b")} != {0}
    assets = Assets()
    try:
        scene = compile_figure(spec, reg, assets, tmp_path)
        assert len(scene.axis_label_gap_checks) == 2
    finally:
        assets.close()
