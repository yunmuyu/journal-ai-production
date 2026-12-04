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


def straight_rect(items, rect: pymupdf.Rect) -> bool:
    """Recognize the four edges of a closed axis-aligned box in either order."""
    if [item[0] for item in items] != ["l"]*4:
        return False
    corners = [rect.tl,rect.tr,rect.br,rect.bl]
    starts = [pymupdf.Point(item[1]) for item in items]
    ends = [pymupdf.Point(item[2]) for item in items]
    tol = min(.06, .025*min(rect.width,rect.height))
    return (len({min(range(4),key=lambda i:abs(p-corners[i])) for p in starts}) == 4
            and all(min(abs(p-c) for c in corners)<=tol for p in starts)
            and all(abs(p-ends[i-1])<=tol and
                    min(abs(p.x-ends[i].x),abs(p.y-ends[i].y))<=tol for i,p in enumerate(starts)))


def arrow_end(head, shaft, endpoint: int):
    """Match a head only when its forward direction agrees with the shaft."""
    points, open_head = head
    start, end = shaft[endpoint],shaft[1-endpoint]
    direction = start-end
    length = abs(direction)
    if not length:
        return None
    unit = direction/length
    projection = lambda point: (point.x-start.x)*unit.x+(point.y-start.y)*unit.y
    ordered = sorted(points,key=projection)
    tip = points[1] if open_head else ordered[-1]
    base = [p for p in points if p != tip]
    if len(base)!=2 or projection(tip)-max(map(projection,base)) <= .12*abs(tip-(base[0]+base[1])*.5):
        return None
    center = (base[0]+base[1])*.5
    head_length = abs(tip-center)
    if not head_length:
        return None
    offset = start-tip
    sideways = abs(offset.x*unit.y-offset.y*unit.x)
    if sideways > max(.06,head_length*.23) or not -max(.06,head_length*.3)<=projection(tip)<=head_length*1.25:
        return None
    return tip


def flow_spec(page: dict, *, preserve_skeleton: bool = False) -> dict:
    """Accept filled boxes and one headed shaft per edge, with unique binds."""
    if page["rotation"] or page["counts"]["images"]:
        raise ValueError("flow-source-must-be-upright-and-native")
    from journal_pdf.layout_relations import extract_layout_relations

    texts, boxes, shafts, heads = [], [], [], []
    background = []
    for obj in page["objects"]:
        if obj["kind"] == "native-text":
            texts.append(obj)
            continue
        geometry = obj["geometry"]
        items = geometry["items"]
        ops = [item[0] for item in items]
        box = pymupdf.Rect(obj["rect"])
        if (geometry["type"] == "f" and geometry["fill"] == [1, 1, 1] and ops == ["re"]
                and obj["id"] == page["id"].replace("page-","p")+"-path-0"):
            if preserve_skeleton and not (abs(box.width-page["size"][0])<.01 and abs(box.height-page["size"][1])<.01):
                raise ValueError("skeleton-background-not-page-sized")
            background.append(obj["id"])
            continue
        if (geometry["dashes"] in (None,"[] 0") and
                (ops == ["re"] or straight_rect(items,box)
                 or (geometry["type"] in ("s","fs") and ops in (["l","c"]*4,["c","l"]*4)))):
            same = [old for _,old in boxes if max(abs(a-b) for a,b in zip(old,box))<.05]
            if not same:
                boxes.append((obj["id"], box))
        elif geometry["type"] == "s" and geometry["dashes"]=="[] 0" and ops in (["c"], ["l"]):
            shafts.append((obj["id"], pymupdf.Point(items[0][1]), pymupdf.Point(items[0][-1])))
        elif geometry["type"] in ("f","fs") and ops == ["l"] * 3:
            triangle = [pymupdf.Point(item[1]) for item in items]
            a, b, c = triangle
            if abs((b.x-a.x)*(c.y-a.y)-(b.y-a.y)*(c.x-a.x)) < .01:
                raise ValueError(f"flow-degenerate-arrowhead:{obj['id']}")
            heads.append((obj["id"], (triangle,False)))
        elif geometry["type"]=="s" and geometry["dashes"]=="[] 0" and ops==["l","l"]:
            a,b=[pymupdf.Point(p) for p in items[0][1:]]
            join,c=[pymupdf.Point(p) for p in items[1][1:]]
            lengths=sorted((abs(a-b),abs(b-c)))
            if abs(b-join)>.06 or not lengths[0] or lengths[1]/lengths[0]>1.3 or abs(a-c)<.3*lengths[0]:
                raise ValueError(f"flow-open-arrowhead-ambiguous:{obj['id']}")
            heads.append((obj["id"],([a,b,c],True)))
        else:
            raise ValueError(f"flow-unclassified-path:{obj['id']}")
    labels = {ident: [] for ident, _ in boxes}
    known = extract_layout_relations(
        texts+[{"id":i,"rect":list(b),"shape_hint":"rectangle"} for i,b in boxes],
        None,page["id"],page["coordinate_unit"])
    owners = {}
    for node in known["nodes"]:
        for ref in node["text_refs"]:
            owners.setdefault(ref,set()).add(node["id"])
    for obj in texts:
        rect = pymupdf.Rect(obj["rect"])
        owner = unique([i for i, b in boxes if (rect.tl+rect.br)*.5 in b
                        and (rect & b).get_area() >= .85*rect.get_area()],
                       f"flow-text-owner-ambiguous:{obj['id']}")
        if owners.get(obj["id"],{owner})!={owner}:
            raise ValueError(f"flow-text-owner-disagreement:{obj['id']}")
        labels[owner].append(obj)
    nodes = []
    for ident, _ in sorted(boxes, key=lambda row: (row[1].y0, row[1].x0)):
        if not labels[ident]:
            raise ValueError(f"flow-box-without-label:{ident}")
        nodes.append({"id": ident, "text": "\n".join(obj["text"] for obj in sorted(
            labels[ident], key=lambda obj: obj["rect"][1]))})
    edges, used, source_axes = [], set(), {}
    for ident, start, end in shafts:
        connections = [(head_id,idx,tip) for head_id,head in heads for idx in (0,1)
                       if (tip := arrow_end(head,(start,end),idx)) is not None]
        head_id,idx,tip = unique(connections, f"flow-arrowhead-ambiguous:{ident}")
        tail = (end,start)[idx]
        origin = unique([i for i, b in boxes if boundary_distance(b, tail) < min(3,.33*min(b.width,b.height))],
                        f"flow-source-port-ambiguous:{ident}")
        target = unique([i for i, b in boxes if boundary_distance(b, tip) < min(3,.33*min(b.width,b.height))],
                        f"flow-target-port-ambiguous:{ident}")
        if origin == target or head_id in used:
            raise ValueError(f"flow-arrow-binding-conflict:{ident}")
        used.add(head_id)
        edges.append({"id": ident, "from": origin, "to": target, **({"head":head_id,"tail":list(tail),"tip":list(tip)} if preserve_skeleton else {})})
        vector = tip-tail
        axes = source_axes.setdefault(origin,set())
        if abs(vector.x) >= 3*abs(vector.y):
            axes.add("horizontal")
        if abs(vector.y) >= 3*abs(vector.x):
            axes.add("vertical")
    if not edges or len(used) != len(heads):
        raise ValueError("flow-unbound-arrowhead")
    # A single-direction graph turns the main-chain edges and the orthogonal
    # per-stage outputs into equivalent siblings. Keep these layouts for a
    # source-preserving adapter, even if all individual edges were bound.
    orthogonal_stages = sum(len(axes)==2 for axes in source_axes.values())
    if preserve_skeleton:
        return {"kind":"scene","native_skeleton":{
            "nodes":[{"id":ident,"rect":list(box),"text":[row["id"] for row in labels[ident]]} for ident,box in boxes],
            "edges":edges,"page_background_ids":background,"orthogonal_stages":orthogonal_stages}}
    if orthogonal_stages >= 2:
        raise ValueError(f"flow-mixed-axis-stage-layout-requires-source-preserving-spec:{orthogonal_stages}")
    return {"kind": "graph", "direction": "TB", "nodes": nodes, "edges": edges}



def compact_flow_spec(page: dict) -> dict:
    """Map a verified orthogonal grid into ordered bands and sided edges."""
    from journal_pdf.editorial import ARROW_BOUNDARY_GAP

    source = flow_spec(page, preserve_skeleton=True)["native_skeleton"]
    objects = {obj["id"]: obj for obj in page["objects"]}
    boxes = {node["id"]: pymupdf.Rect(node["rect"]) for node in source["nodes"]}

    def lanes(axis):
        intervals = sorted((b[axis], b[axis+2], ident) for ident,b in boxes.items())
        groups = []
        for lo, hi, ident in intervals:
            if groups and lo < groups[-1][1]:
                left, right, occupants = groups[-1]
                if lo >= right or hi <= left:
                    raise ValueError("compact-flow-lane-ambiguous")
                groups[-1] = (max(lo,left), min(hi,right), [*occupants,ident])
            else:
                groups.append((lo, hi, [ident]))
        return {ident: index for index, (_, _, ids) in enumerate(groups) for ident in ids}

    rows, cols = lanes(1), lanes(0)
    cells = {(rows[i], cols[i]) for i in boxes}
    if len(cells) != len(boxes) or len(boxes) < 2:
        raise ValueError("compact-flow-overlapping-cells")
    columns = [{"id": f"column-{col+1}", "blocks": []} for col in sorted(set(cols.values()))]
    for node in sorted(source["nodes"], key=lambda n: rows[n["id"]]):
        ident = node["id"]
        obj = objects[ident]
        fill = obj["geometry"]["fill"]
        if fill not in (None, [1,1,1]):
            raise ValueError(f"compact-flow-frame-fill-unverified:{ident}")
        lines = sorted((objects[i] for i in node["text"]), key=lambda o: (o["rect"][1],o["rect"][0]))
        contents = [line["text"].strip() for line in lines]
        label = contents[0]
        for previous, line in zip(contents, contents[1:]):
            join = " " if previous[-1:].isascii() and line[:1].isascii() and previous[-1:].isalnum() and line[:1].isalnum() else ""
            label += join + line
        columns[cols[ident]]["blocks"].append({
            "id": ident, "kind": "node", "text": label, "band": rows[ident]+1,
            "fill_column": True, "shape": "roundrect" if any(item[0]=="c" for item in obj["geometry"]["items"]) else "rectangle",
        })

    def side(node, point):
        box = boxes[node]
        x,y = point
        options = ((abs(x-box.x0),"left"), (abs(x-box.x1),"right"),
                   (abs(y-box.y0),"top"), (abs(y-box.y1),"bottom"))
        nearest, other = sorted(options)[:2]
        if other[0]-nearest[0] < .25:
            raise ValueError(f"compact-flow-port-side-ambiguous:{node}")
        return nearest[1]

    edges = []
    for edge in source["edges"]:
        a,b = edge["from"],edge["to"]
        ends = side(a,edge["tail"]),side(b,edge["tip"])
        if not (ends == ("right","left") and rows[a] == rows[b] and cols[b] == cols[a]+1
                or ends == ("bottom","top") and cols[a] == cols[b] and rows[b] == rows[a]+1):
            raise ValueError(f"compact-flow-nonadjacent-or-unsupported-edge:{edge['id']}")
        edges.append({"id":edge["id"],"from":a,"to":b,"from_port":ends[0],"to_port":ends[1]})
    return {"kind":"stage-grid", "columns":columns, "edges":edges,
            "policy":{"compact_native_grid":True,"column_gap":ARROW_BOUNDARY_GAP}}
