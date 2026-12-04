from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from native_flow_binding import compact_flow_spec, flow_spec


@pytest.mark.parametrize("open_head", [False, True])
@pytest.mark.parametrize("quad_dash", [False, True])
def test_split_frame_and_alternative_arrowheads_bind_uniquely(open_head, quad_dash):
    def path(ident, paint, items, rect):
        return {"id":ident,"kind":"native-path","rect":rect,
                "geometry":{"type":paint,"items":items,"fill":[0,0,0] if paint=="f" else None,
                            "dashes":None if paint=="f" else "[] 0"}}

    rectangle = [10,10,40,30]
    corners = [[10,10],[40,10],[40,30],[10,30]]
    points = [[65,17],[70,20],[65,23]]
    head = [["l",a,b] for a,b in zip(points, points[1:] if open_head else points[1:]+points[:1])]
    objects = [
        path("a-fill","f",[["re",rectangle,1]],rectangle),
        path("a-stroke","s",[["l",a,b] for a,b in zip(corners,corners[1:]+corners[:1])],rectangle),
        path("b","s",[["re",[70,10,100,30],1]],[70,10,100,30]),
        {"id":"ta","kind":"native-text","rect":[15,14,35,24],"text":"Input"},
        {"id":"tb","kind":"native-text","rect":[75,14,95,24],"text":"Output"},
        path("shaft","s",[["l",[40,20],[70 if open_head else 65,20]]],[40,20,70,20]),
        path("head","s" if open_head else "f",head,[65,17,70,23]),
    ]
    page = {"id":"page-1","coordinate_unit":"pt","rotation":0,"counts":{"images":0},"objects":objects}
    if quad_dash:
        objects[2]["geometry"]["items"] = [["qu", [[100,30],[100,10],[70,30],[70,10]]]]
        objects[-2]["geometry"]["dashes"] = "[ 5.2552 3.7537 ] 0"
    spec = flow_spec(page)
    expected = {"id":"shaft","from":"a-fill","to":"b"}
    if quad_dash:
        expected["dash"] = [5.2552, 3.7537]
    assert spec["edges"] == [expected]
    objects.append({**objects[-1],"id":"other-head"})
    with pytest.raises(ValueError,match="flow-arrowhead-ambiguous"):
        flow_spec(page)


def test_parallel_stages_with_downward_outputs_are_not_reflowed_as_single_chain(tmp_path):
    import pymupdf
    from journal_pdf.ingest_native import pdf_pages

    with pymupdf.open() as document:
        page = document.new_page(width=300,height=140)
        for x in (10,110,210):
            for y in (10,90):
                page.draw_rect((x,y,x+50,y+25),color=(0,0,0),fill=(1,1,1))
                page.insert_text((x+10,y+16),"Stage" if y==10 else "Output",fontsize=8)
        for x in (10,110):
            page.draw_line((x+50,22),(x+100,22))
            page.draw_polyline([(x+95,19),(x+100,22),(x+95,25),(x+95,19)],color=None,fill=(0,0,0))
        for x in (10,110,210):
            page.draw_line((x+25,35),(x+25,90))
            page.draw_polyline([(x+22,85),(x+25,90),(x+28,85),(x+22,85)],color=None,fill=(0,0,0))
        source = tmp_path/"source.pdf"
        document.save(source)
    page=pdf_pages(source,tmp_path,write_preview=False)[0]
    with pytest.raises(ValueError,match="flow-mixed-axis-stage-layout-requires-source-preserving-spec:2"):
        flow_spec(page)
    skeleton=flow_spec(page,preserve_skeleton=True)["native_skeleton"]
    assert len(skeleton["nodes"])==6 and len(skeleton["edges"])==5
    assert skeleton["orthogonal_stages"]==2
    assert sum(edge["tail"][1]==edge["tip"][1] for edge in skeleton["edges"])==2
    assert sum(edge["tail"][0]==edge["tip"][0] for edge in skeleton["edges"])==3

    spec = compact_flow_spec(page)
    assert spec["kind"] == "stage-grid"
    assert [[block["band"] for block in column["blocks"]] for column in spec["columns"]] == [[1, 2]] * 3
    assert sum(e["from_port"] == "right" and e["to_port"] == "left" for e in spec["edges"]) == 2
    assert sum(e["from_port"] == "bottom" and e["to_port"] == "top" for e in spec["edges"]) == 3
    assert all("rect" not in block for column in spec["columns"] for block in column["blocks"])
    assert all("tail" not in edge and "tip" not in edge for edge in spec["edges"])


@pytest.mark.skipif(sys.platform != "win32", reason="uses Windows ICU")
def test_scientific_flowchart_terms_are_indivisible():
    from journal_pdf.chinese_wrap import wrap_measured

    assert wrap_measured("预处理", 3, len) == "预处理"
    assert wrap_measured("卡尔曼滤波优化", 3, len) == "卡尔曼\n滤波\n优化"
    assert "规\n整" not in wrap_measured("动态时间规整调整", 3, len)


def test_curved_arrow_base_must_stay_close_to_its_triangle():
    from native_flow_binding import curved_arrow_triangle

    tip, left, right = [1, 2], [0, 0], [2, 0]
    items = [["l", tip, left], ["l", left, [.02, .02]],
             ["c", [.02, .02], [.6, .2], [1.4, .2], [1.98, .02]],
             ["l", [1.98, .02], right], ["l", right, tip]]
    assert curved_arrow_triangle(items) is not None
    items[2][2] = [.6, 1.5]
    assert curved_arrow_triangle(items) is None


def test_circle_requires_joined_quarter_arcs():
    import pymupdf
    from native_flow_binding import circular_terminal

    k = .5523
    items = [["c", [1, 0], [1, k], [k, 1], [0, 1]],
             ["c", [0, 1], [-k, 1], [-1, k], [-1, 0]],
             ["c", [-1, 0], [-1, -k], [-k, -1], [0, -1]],
             ["c", [0, -1], [k, -1], [1, -k], [1, 0]]]
    rect = pymupdf.Rect(-1, -1, 1, 1)
    assert circular_terminal(items, rect)
    items[-1][-1] = [.9, 0]
    assert not circular_terminal(items, rect)
