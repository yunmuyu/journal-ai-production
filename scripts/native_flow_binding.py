"""Bind simple native PDF flowcharts to the Direct PDF graph layout."""
from math import hypot

import pymupdf


def unique(items, error: str):
    if len(items) != 1:
        raise ValueError(error)
    return items[0]


def boundary_distance(box: pymupdf.Rect, point: pymupdf.Point) -> float:
    if point in box:
        return min(point.x-box.x0, box.x1-point.x, point.y-box.y0, box.y1-point.y)
    return hypot(max(box.x0-point.x, point.x-box.x1, 0),
                 max(box.y0-point.y, point.y-box.y1, 0))


def flow_spec(page: dict) -> dict:
    """Accept filled boxes and one headed shaft per edge, with unique binds."""
    if page["rotation"] or page["counts"]["images"]:
        raise ValueError("flow-source-must-be-upright-and-native")
    texts, boxes, shafts, heads = [], [], [], []
    for obj in page["objects"]:
        if obj["kind"] == "native-text":
            texts.append(obj)
            continue
        geometry = obj["geometry"]
        items = geometry["items"]
        ops = [item[0] for item in items]
        if geometry["type"] == "f" and geometry["fill"] == [1, 1, 1] and ops == ["re"]:
            continue
        if geometry["type"] == "fs" and (ops == ["re"] or ops == ["l", "c"] * 4):
            boxes.append((obj["id"], pymupdf.Rect(obj["rect"])))
        elif geometry["type"] == "s" and ops in (["c"], ["l"]):
            shafts.append((obj["id"], pymupdf.Point(items[0][1]), pymupdf.Point(items[0][-1])))
        elif geometry["type"] == "fs" and ops == ["l"] * 3:
            triangle = [pymupdf.Point(item[1]) for item in items]
            a, b, c = triangle
            if abs((b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x)) < .5:
                raise ValueError(f"flow-degenerate-arrowhead:{obj['id']}")
            heads.append((obj["id"], triangle))
        else:
            raise ValueError(f"flow-unclassified-path:{obj['id']}")
    labels = {ident: [] for ident, _ in boxes}
    for obj in texts:
        rect = pymupdf.Rect(obj["rect"])
        owner = unique([i for i, b in boxes if (rect.tl+rect.br)*.5 in b
                        and (rect & b).get_area() >= .85*rect.get_area()],
                       f"flow-text-owner-ambiguous:{obj['id']}")
        labels[owner].append(obj)
    nodes = []
    for ident, _ in sorted(boxes, key=lambda row: (row[1].y0, row[1].x0)):
        if not labels[ident]:
            raise ValueError(f"flow-box-without-label:{ident}")
        nodes.append({"id": ident, "text": "\n".join(obj["text"] for obj in sorted(
            labels[ident], key=lambda obj: obj["rect"][1]))})
    edges, used = [], set()
    for ident, start, end in shafts:
        connections = [(head_id, point) for head_id, triangle in heads for point in (start, end)
                       if min(abs(vertex-point) for vertex in triangle) < .35]
        head_id, tip = unique(connections, f"flow-arrowhead-ambiguous:{ident}")
        tail = start if tip == end else end
        origin = unique([i for i, b in boxes if boundary_distance(b, tail) < 3],
                        f"flow-source-port-ambiguous:{ident}")
        target = unique([i for i, b in boxes if boundary_distance(b, tip) < 3],
                        f"flow-target-port-ambiguous:{ident}")
        if origin == target or head_id in used:
            raise ValueError(f"flow-arrow-binding-conflict:{ident}")
        used.add(head_id)
        edges.append({"id": ident, "from": origin, "to": target})
    if not edges or len(used) != len(heads):
        raise ValueError("flow-unbound-arrowhead")
    return {"kind": "graph", "direction": "TB", "nodes": nodes, "edges": edges}
