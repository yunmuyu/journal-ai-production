import pytest

from journal_pdf.agent_spec import compile_reply_figure
from journal_pdf.common import FigureError


def _compile(text=None, *, model="graph", regions=None):
    sha = "a" * 64
    page = {"id": "page-1", "kind": "raster",
            "geometry": {"shapes": [{"id": "box"}, {"id": "item"}], "regions": []}}
    reply = {
        "id": "flow", "kind": "diagram", "model": model,
        "review": {"source_checked": True, "labels_checked": True, "topology_checked": True},
    }
    if regions is not None:
        reply["source_transcription"] = {"source_sha256": sha, "page_id": page["id"], "regions": regions}
    leaf = {"ref": "box"}
    if text is not None:
        leaf["text"] = text
    if model == "graph":
        reply["nodes"] = [{"id": "result", **leaf}]
    else:
        reply["structure"] = {"top": leaf, "bottom": {"ref": "item"}, "items": []}
    return compile_reply_figure(reply, {"id": "source", "sha256": sha, "snapshot": "source.png"}, page)


@pytest.mark.parametrize("model", ["graph", "fanout"])
def test_extra_character_rejected_in_raster_diagram(model):
    with pytest.raises(FigureError) as exc:
        _compile("加权求和和排序", model=model, regions={"box": "加权求和排序", "item": "结束"})
    assert exc.value.code == "diagram_source_text_mismatch"
    assert exc.value.details["changes"] == [{"operation": "insert", "expected": "", "actual": "和"}]


def test_source_text_is_used_directly_and_wrap_is_allowed():
    regions = {"box": "加权求和排序"}
    assert _compile(regions=regions)["nodes"][0]["text"] == regions["box"]
    assert _compile("加权求和\n排序", regions=regions)["nodes"][0]["text"] == "加权求和\n排序"


@pytest.mark.parametrize(("regions", "code"), [
    (None, "diagram_transcription_required"),
    ({"box": "加权求和排序", "item": "结束"}, "diagram_transcription_unused"),
])
def test_unverified_or_omitted_regions_block_compilation(regions, code):
    with pytest.raises(FigureError) as exc:
        _compile(regions=regions)
    assert exc.value.code == code
