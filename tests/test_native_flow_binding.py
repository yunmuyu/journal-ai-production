from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from native_flow_binding import flow_spec


@pytest.mark.parametrize("open_head", [False, True])
def test_split_frame_and_alternative_arrowheads_bind_uniquely(open_head):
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
    spec = flow_spec(page)
    assert spec["edges"] == [{"id":"shaft","from":"a-fill","to":"b"}]
    objects.append({**objects[-1],"id":"other-head"})
    with pytest.raises(ValueError,match="flow-arrowhead-ambiguous"):
        flow_spec(page)
