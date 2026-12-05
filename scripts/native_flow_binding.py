"""Bind simple native PDF flowcharts to the Direct PDF graph layout."""
from math import hypot

import pymupdf


FREE_CAPTION_MAX_BOX_OVERLAP = .01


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
    if [item[0] for item in items] == ["qu"]:
        # PyMuPDF serializes Quad as upper-left, upper-right, lower-left, lower-right.
        a, b, c, d = items[0][1]
        items = [["l", start, end] for start, end in ((a,b),(b,d),(d,c),(c,a))]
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


def split_roundrect(items, rect: pymupdf.Rect) -> bool:
    """Normalize rounded outlines with split curves and short closing joins."""
    tol = min(.06, .025 * min(rect.width, rect.height))
    if tol <= 0 or any(item[0] not in ("l", "c") for item in items):
        return False
    if any(abs(pymupdf.Point(item[-1]) - pymupdf.Point(items[(i + 1) % len(items)][1])) > tol
           for i, item in enumerate(items)):
        return False
    curves = [item for item in items if item[0] == "c"]
    lines = [item for item in items if item[0] == "l"
             and abs(pymupdf.Point(item[-1]) - pymupdf.Point(item[1])) > tol]
    if len(curves) != 4 or len(lines) != 2:
        return False
    # A horizontal capsule has two straight sides and two pairs of corner arcs.
    top, bottom = sorted(lines, key=lambda item: item[1][1])
    if any(abs(point[1] - y) > tol for item, y in ((top, rect.y0), (bottom, rect.y1))
           for point in item[1:]):
        return False
    radius = rect.height / 2
    x_ends = [rect.x0 + radius, rect.x1 - radius]
    if x_ends[0] >= x_ends[1] or any(
        abs(x - expected) > 2 * tol for item in lines
        for x, expected in zip(sorted(point[0] for point in item[1:]), x_ends)
    ):
        return False
    return (sum(all(point[0] <= x_ends[0] + 2 * tol for point in item[1:]) for item in curves) == 2
            and sum(all(point[0] >= x_ends[1] - 2 * tol for point in item[1:]) for item in curves) == 2)


def curved_arrow_triangle(items):
    """Reduce a closed triangular head with a shallow curved base to its three vertices."""
    if [item[0] for item in items] != ["l", "l", "c", "l", "l"]:
        return None
    points = [[pymupdf.Point(point) for point in item[1:]] for item in items]
    if any(abs(part[-1] - points[(i + 1) % 5][0]) > .001 for i, part in enumerate(points)):
        return None
    tip, left = points[0]
    right = points[-1][0]
    base = right-left
    height = abs(tip-(left+right)*.5)
    if not height or not abs(base):
        return None
    if max(abs(points[1][-1]-left), abs(points[3][0]-right)) > .05*height:
        return None
    for point in points[2]:
        along = ((point-left).x*base.x+(point-left).y*base.y)/abs(base)**2
        offset = abs(base.x*(point-left).y-base.y*(point-left).x)/abs(base)
        if not -.03 <= along <= 1.03 or offset > .25*height:
            return None
    return [tip,left,right]


def orthogonal_shaft(items):
    segments = [(pymupdf.Point(item[1]), pymupdf.Point(item[2])) for item in items]
    vectors = [end-start for start,end in segments]
    if any(abs(v) < .001 or min(abs(v.x),abs(v.y)) > .001 for v in vectors):
        return False
    return all(abs(segments[i][1]-segments[i+1][0]) < .001
               and (abs(vectors[i].x) < .001) != (abs(vectors[i+1].x) < .001)
               for i in range(len(segments)-1))


def diamond_quad(points, box):
    if box.is_empty:
        return False
    center = (box.tl+box.br)*.5
    midpoints = [pymupdf.Point(center.x,box.y0), pymupdf.Point(box.x1,center.y),
                 pymupdf.Point(center.x,box.y1), pymupdf.Point(box.x0,center.y)]
    tolerance = min(.06,.025*min(box.width,box.height))
    return all(sum(abs(pymupdf.Point(p)-m) <= tolerance for p in points)==1 for m in midpoints)


def circular_terminal(items, box):
    """Identify the four joined quarter arcs of an unfilled circle."""
    if [item[0] for item in items] != ["c"]*4 or not 0 < box.width <= 2:
        return False
    radius = box.width/2
    if abs(box.width-box.height) > .03*box.width:
        return False
    center = (box.tl+box.br)*.5
    points = [[pymupdf.Point(point) for point in item[1:]] for item in items]
    for i, (start, control1, control2, end) in enumerate(points):
        a,b = start-center,end-center
        if (abs(end-points[(i+1)%4][0]) > .02*radius
                or max(abs(abs(a)-radius),abs(abs(b)-radius)) > .03*radius
                or abs(a.x*b.x+a.y*b.y) > .04*radius**2
                or abs(control1-start - b*.5523) > .06*radius
                or abs(control2-end-a*.5523) > .06*radius):
            return False
    return True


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


def nearby_flow_ports(boxes, point):
    return [(ident, box) for ident, box in boxes
            if boundary_distance(box, point) < min(3, .33*min(box.width, box.height))]


def flow_spec(page: dict, *, preserve_skeleton: bool = False, registry=None,
              compact_links: bool = False) -> dict:
    """Accept filled boxes and one headed shaft per edge, with unique binds."""
    if page["rotation"] or page["counts"]["images"]:
        raise ValueError("flow-source-must-be-upright-and-native")
    from journal_pdf.layout_relations import extract_layout_relations

    texts, boxes, shafts, heads = [], [], [], []
    dashed_shafts = {}
    diamonds = set()
    bent_shafts = []
    circles = []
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
                 or (geometry["type"] in ("s","fs") and
                     (ops in (["l","c"]*4,["c","l"]*4) or split_roundrect(items,box))))):
            same = [old for _,old in boxes if max(abs(a-b) for a,b in zip(old,box))<.05]
            if not same:
                boxes.append((obj["id"], box))
        elif geometry["type"] in ("s", "fs") and geometry["dashes"] == "[] 0" and ops == ["qu"] and diamond_quad(items[0][1], box):
            boxes.append((obj["id"], box))
            diamonds.add(obj["id"])
        elif geometry["type"] == "s" and geometry["dashes"] == "[] 0" and circular_terminal(items, box):
            circles.append((obj["id"], box))
        elif geometry["type"] == "s" and geometry["dashes"] == "[] 0" and ops == ["l"]*3 and orthogonal_shaft(items):
            bent_shafts.append(obj["id"])
        elif geometry["type"] in ("f","fs") and (triangle := curved_arrow_triangle(items)) is not None:
            heads.append((obj["id"], (triangle, False)))
        elif geometry["type"] == "s" and ops in (["c"], ["l"]):
            dash = geometry["dashes"]
            if dash != "[] 0":
                import re
                pattern = re.fullmatch(r"\[\s*([0-9.]+(?:\s+[0-9.]+)*)\s*\]\s+0", dash or "")
                if not pattern or ops != ["l"]:
                    raise ValueError(f"flow-unclassified-path:{obj['id']}")
                dashed_shafts[obj["id"]] = [float(value) for value in pattern[1].split()]
            shafts.append((obj["id"], pymupdf.Point(items[0][1]), pymupdf.Point(items[0][-1])))
        elif (geometry["type"] in ("f","fs") or
              geometry["type"] == "s" and geometry["dashes"] == "[] 0"
              and ops == ["l"] * 3 and all(
                  abs(pymupdf.Point(item[-1])-pymupdf.Point(items[(i+1)%3][1])) < .001
                  for i,item in enumerate(items))) and ops == ["l"] * 3:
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
    if diamonds:
        # Each outline must represent one decision node; overlapping offset
        # outlines are kept separate until their visual role is proven.
        for ident, box in boxes:
            if ident in diamonds and any(
                other_id in diamonds and ident != other_id
                and (box & other).get_area() >= .85*min(box.get_area(),other.get_area())
                for other_id, other in boxes
            ):
                raise ValueError(f"flow-diamond-outline-overlap:{ident}")
        raise ValueError("flow-diamond-branch-layout-unverified")
    if bent_shafts:
        raise ValueError(f"flow-bent-shaft-layout-unverified:{bent_shafts[0]}")
    terminals = {}
    for circle_id, circle in circles:
        center = (circle.tl+circle.br)*.5
        radius = circle.width/2
        shaft, rim = unique(
            [(ident, point) for ident, start, end in shafts if ident in dashed_shafts
             for point in (start, end) if abs(abs(point-center)-radius) < radius*.12],
            f"flow-circle-shaft-ambiguous:{circle_id}")
        node = unique([ident for ident, box in boxes
                       if boundary_distance(box, center) < radius*.25],
                      f"flow-circle-port-ambiguous:{circle_id}")
        if (shaft, tuple(rim)) in terminals:
            raise ValueError(f"flow-circle-terminal-layout-unverified:{circle_id}")
        terminals[shaft, tuple(rim)] = (circle_id, node, center, radius)
    if circles and not (preserve_skeleton and compact_links):
        raise ValueError(f"flow-circle-terminal-layout-unverified:{circles[0][0]}")
    labels = {ident: [] for ident, _ in boxes}
    known = extract_layout_relations(
        texts+[{"id":i,"rect":list(b),"shape_hint":"rectangle"} for i,b in boxes],
        None,page["id"],page["coordinate_unit"])
    owners = {}
    for node in known["nodes"]:
        for ref in node["text_refs"]:
            owners.setdefault(ref,set()).add(node["id"])
    free_text = []
    for obj in texts:
        rect = pymupdf.Rect(obj["rect"])
        center = (rect.tl+rect.br)*.5
        area = rect.get_area()
        candidates = [(i, b) for i, b in boxes if center in b and (rect & b).get_area() >= .85*area]
        if (area > 0 and obj["id"] not in owners and all(
                center not in box and (rect & box).get_area() <= FREE_CAPTION_MAX_BOX_OVERLAP*area
                for _, box in boxes)):
            if terminals:
                free_text.append(obj)
                continue
            if any(caption_along_shaft(obj, a, b) for _, a, b in shafts):
                raise ValueError(f"flow-caption-route-unsupported:{obj['id']}")
        owner = unique(
            [ident for ident, box in candidates
             if all(other_id == ident or (other.contains(box) and other != box)
                    for other_id, other in candidates)],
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
    links = []
    objects = {obj["id"]: obj for obj in page["objects"]} if terminals else {}
    terminal_shafts = {shaft for shaft, _ in terminals}
    for ident, start, end in shafts:
        connections = [(head_id,idx,tip) for head_id,head in heads for idx in (0,1)
                       if (tip := arrow_end(head,(start,end),idx)) is not None]
        if terminals and (ident in terminal_shafts or not connections or any(
            not nearby_flow_ports(boxes, (start, end)[1-index]) or not nearby_flow_ports(boxes, tip)
            for _, index, tip in connections
        )):
            link, head_id = compact_link(ident, [start, end], connections, terminals, boxes,
                                         objects, dashed_shafts.get(ident, []))
            if head_id in used:
                raise ValueError(f"flow-arrow-binding-conflict:{ident}")
            if head_id is not None:
                used.add(head_id)
            links.append(link)
            continue
        head_id,idx,tip = unique(connections, f"flow-arrowhead-ambiguous:{ident}")
        tail = (end,start)[idx]
        origin, _ = unique(nearby_flow_ports(boxes, tail), f"flow-source-port-ambiguous:{ident}")
        target, _ = unique(nearby_flow_ports(boxes, tip), f"flow-target-port-ambiguous:{ident}")
        if origin == target or head_id in used:
            raise ValueError(f"flow-arrow-binding-conflict:{ident}")
        used.add(head_id)
        edges.append({"id": ident, "from": origin, "to": target, **({"dash": dashed_shafts[ident]} if ident in dashed_shafts else {}), **({"head":head_id,"tail":list(tail),"tip":list(tip)} if preserve_skeleton else {})})
        vector = tip-tail
        axes = source_axes.setdefault(origin,set())
        if abs(vector.x) >= 3*abs(vector.y):
            axes.add("horizontal")
        if abs(vector.y) >= 3*abs(vector.x):
            axes.add("vertical")
    if not shafts and not heads and any(outer != inner and outer.contains(inner)
                          for _, outer in boxes for _, inner in boxes):
        if registry is None:
            raise ValueError("flow-nested-container-layout-unverified")
        return nested_container_scene(boxes, labels, registry)
    if not (edges or links) or len(used) != len(heads):
        raise ValueError("flow-unbound-arrowhead")
    # A single-direction graph turns the main-chain edges and the orthogonal
    # per-stage outputs into equivalent siblings. Keep these layouts for a
    # source-preserving adapter, even if all individual edges were bound.
    orthogonal_stages = sum(len(axes)==2 for axes in source_axes.values())
    if terminals:
        if not any(None in link["ports"] for link in links):
            raise ValueError(f"flow-circle-external-signal-missing:{circles[0][0]}")
        verify_source_links(shafts, terminals, links, objects)
        external_ids = {link["id"] for link in links if None in link["ports"]}
        internal_shafts = [(a, b) for ident, a, b in shafts if ident not in external_ids]
        for obj in free_text:
            bind_external_caption(obj, links, objects, internal_shafts)
    if preserve_skeleton and set(dashed_shafts) - {link["id"] for link in links}:
        raise ValueError("flow-dashed-source-preserving-layout-unverified")
    if preserve_skeleton:
        return {"kind":"scene","native_skeleton":{
            "nodes":[{"id":ident,"rect":list(box),"text":[row["id"] for row in labels[ident]]} for ident,box in boxes],
            "edges":edges,"page_background_ids":background,"orthogonal_stages":orthogonal_stages,
            **({"compact_links": links} if links else {})}}
    if orthogonal_stages >= 2:
        raise ValueError(f"flow-mixed-axis-stage-layout-requires-source-preserving-spec:{orthogonal_stages}")
    return {"kind": "graph", "direction": "TB", "nodes": nodes, "edges": edges}




def verify_source_links(shafts, terminals, links, objects):
    """Fail if a compact lead would lose a source crossing or touch another ring."""
    from journal_pdf.common import segment_hits

    checked = {link["id"] for link in links}
    for index, (ident, start, end) in enumerate(shafts):
        for other, a, b in shafts[:index]:
            if ident not in checked and other not in checked:
                continue
            pad = ((objects[ident]["geometry"].get("width") or 0)
                   + (objects[other]["geometry"].get("width") or 0))/2
            bounds = pymupdf.Rect(a, b).normalize()
            if segment_hits(start, end, bounds, pad):
                raise ValueError(f"compact-flow-source-link-collision:{ident}:{other}")
        for (owner_shaft, _), (circle, _, _, _) in terminals.items():
            if ident == owner_shaft:
                continue
            pad = (objects[ident]["geometry"].get("width") or 0)/2
            if segment_hits(start, end, objects[circle]["rect"], pad):
                raise ValueError(f"compact-flow-source-link-collision:{ident}:{circle}")


def compact_link(ident, ends, connections, terminals, boxes, objects, dash):
    """Carry the bound circle into layout and describe only provable straight runs."""
    from journal_pdf.common import segment_hits
    from journal_pdf.compact_flow_links import NORMALS, PORT_ROUNDING_PT

    error = f"compact-flow-link-layout-unverified:{ident}"
    geometry = objects[ident]["geometry"]
    if ([item[0] for item in geometry["items"]] != ["l"]
            or abs(ends[1]-ends[0]) < .001
            or min(abs(ends[1].x-ends[0].x), abs(ends[1].y-ends[0].y)) > PORT_ROUNDING_PT):
        raise ValueError(f"compact-flow-source-link-not-straight:{ident}")
    if len(connections) > 1:
        raise ValueError(error)
    head_id = None
    tips = list(ends)
    head_end = None
    if connections:
        head_id, head_end, tips[head_end] = connections[0]
    ports = []
    for index, point in enumerate(tips):
        terminal = terminals.get((ident, tuple(ends[index])))
        if terminal and index == head_end:
            raise ValueError(error)
        circle_id, node, center, radius = terminal or (None, None, point, 0)
        nearby = ([(key, box) for key, box in boxes if key == node] if terminal
                  else nearby_flow_ports(boxes, point))
        if not nearby:
            ports.append(None)
            continue
        key, box = unique(nearby, error)
        vector = tips[1-index] - center
        sides = []
        for side, (nx, ny) in NORMALS.items():
            axis = 0 if nx else 1
            cross = 1-axis
            boundary = box[axis + (2 if nx+ny > 0 else 0)]
            span = box[cross+2] - box[cross]
            if not span or vector[axis]*(nx+ny) <= 0 or abs(vector[cross]) > .06:
                continue
            fraction = (center[cross]-box[cross])/span
            if abs(center[axis]-boundary) > (radius*.25 if terminal else min(3, .33*min(box.width, box.height))):
                continue
            if not 0 < fraction < 1:
                continue
            if terminal and abs(point - (center + pymupdf.Point(nx, ny)*radius)) >= radius*.12:
                continue
            sides.append((side, fraction))
        side, fraction = unique(sides, error)
        span = box.height if NORMALS[side][0] else box.width
        port = {"node": key, "side": side, "fraction": fraction, "source_span_pt": span}
        if terminal:
            port.update(circle=circle_id, radius_pt=radius)
        ports.append(port)
    if ports.count(None) > 1 or (None not in ports and not any("circle" in port for port in ports)):
        raise ValueError(error)
    bound = {port["node"] for port in ports if port}
    if len(bound) != 2-ports.count(None):
        raise ValueError(error)
    pad = (geometry.get("width") or 0)/2
    for key, box in boxes:
        if key not in bound and segment_hits(*tips, box, pad=pad):
            raise ValueError(f"compact-flow-source-link-collision:{ident}:{key}")
    hollow = head_id is not None and objects[head_id]["geometry"]["type"] == "s" and len(
        objects[head_id]["geometry"]["items"]) == 3
    return {"id": ident, "ports": ports, "arrow_at": head_end, "dash": dash,
            **({"arrow_style": "triangle-outline"} if hollow else {}),
            **({"length_pt": abs(tips[0]-tips[1])} if None in ports else {})}, head_id

def caption_along_shaft(obj, a, b):
    """Locate free text alongside a straight shaft in source coordinates."""
    from journal_pdf.compact_flow_links import PORT_ROUNDING_PT

    deltas = (abs(a[0]-b[0]), abs(a[1]-b[1]))
    axis = 0 if deltas[0] >= deltas[1] else 1
    cross = 1-axis
    if not deltas[axis] or deltas[cross] > PORT_ROUNDING_PT:
        return None
    rect = pymupdf.Rect(obj["rect"])
    center = (rect.tl + rect.br)*.5
    lo, hi = sorted((a[axis], b[axis]))
    line = (a[cross]+b[cross])/2
    near, far = rect[cross], rect[cross+2]
    gap = min(abs(near-line), abs(far-line))
    if lo <= center[axis] <= hi and not near <= line <= far and gap <= rect.height:
        return {"id": obj["id"], "text": obj["text"], "fraction": (center[axis]-lo)/(hi-lo),
                "side": -1 if far < line else 1, "gap_pt": gap}
    return None


def bind_external_caption(obj, links, objects, internal_shafts):
    """Keep a free label only when it sits alongside a unique external lead."""
    candidates = []
    for link in links:
        if None not in link["ports"]:
            continue
        _, a, b = objects[link["id"]]["geometry"]["items"][0]
        if caption := caption_along_shaft(obj, a, b):
            candidates.append((link, caption))
    if not candidates and any(caption_along_shaft(obj, a, b) for a, b in internal_shafts):
        raise ValueError(f"flow-caption-no-external-lead:{obj['id']}")
    # Multiple nearby external leads leave ownership ambiguous.
    link, caption = unique(candidates, f"flow-text-owner-ambiguous:{obj['id']}")
    link.setdefault("captions", []).append(caption)


def nested_container_scene(boxes, labels, registry):
    """Lay out verified layers using one scale and the source box proportions."""
    from journal_pdf.editorial import PAD_X, PAD_Y, STROKE
    from journal_pdf.label_layout import layout_label
    from journal_pdf.common import FigureError
    from journal_pdf.confirmed_spacing import RULES
    from journal_pdf.font_review import multiline_ink_gap
    from journal_pdf.fonts import position_text

    parents = {
        ident: [outer_id for outer_id, outer in boxes
                if outer_id != ident and outer != box and outer.contains(box)]
        for ident, box in boxes
    }
    roots = [(ident, box) for ident, box in boxes if not parents[ident]]
    roots.sort(key=lambda row: row[1].y0)
    if any(len(ids) > 1 for ids in parents.values()) or any(
        a[1].y1 > b[1].y0 for a,b in zip(roots,roots[1:])
    ):
        raise ValueError("flow-nested-container-membership-unverified")

    def does_not_fit(**details):
        raise FigureError("nested-container-source-layout-does-not-fit",
                          "源图比例在 8 pt 与确认留白下无法排版", **details)

    scale = 0.

    def require(distance, minimum):
        nonlocal scale
        if distance <= 0:
            does_not_fit(source_distance_pt=distance, minimum_pt=minimum)
        scale = max(scale, minimum / distance)

    frame_x = RULES["container_horizontal"][0] + STROKE
    frame_y = RULES["container_vertical"][0] + STROKE
    gap = 3 + STROKE
    title_gap = multiline_ink_gap(8)
    layers = []
    for ident, box in roots:
        children = sorted([(child, rect) for child, rect in boxes if parents[child] == [ident]],
                          key=lambda row: (row[1].y0, row[1].x0))
        heading = labels[ident]
        if not children or not heading or any(item["rect"][2] > min(r.x0 for _, r in children)
                                              for item in heading):
            raise ValueError("flow-nested-container-heading-unverified")
        for i, (_, rect) in enumerate(children):
            for _, other in children[:i]:
                x_overlap = min(rect.x1, other.x1) - max(rect.x0, other.x0)
                y_overlap = min(rect.y1, other.y1) - max(rect.y0, other.y0)
                if x_overlap > 0 and y_overlap > 0:
                    raise ValueError("flow-nested-container-child-overlap")
        child_labels = {}
        for i, (child, rect) in enumerate(children):
            value = "\n".join(item["text"].strip() for item in sorted(labels[child], key=lambda t: t["rect"][1]))
            child_labels[child] = value
            measured = registry.measure(layout_label(registry, value, 8), 8)
            require(rect.width, measured["width"] + 2 * PAD_X)
            require(rect.height, measured["height"] + 2 * PAD_Y)
            require(rect.x0 - box.x0, frame_x)
            require(box.x1 - rect.x1, frame_x)
            require(rect.y0 - box.y0, frame_y)
            require(box.y1 - rect.y1, frame_y)
            for _, other in children[:i]:
                if min(rect.x1, other.x1) > max(rect.x0, other.x0):
                    require(rect.y0 - other.y1, gap)
                if min(rect.y1, other.y1) > max(rect.y0, other.y0):
                    require(max(rect.x0 - other.x1, other.x0 - rect.x1), gap)

        columns = []
        for column in nested_heading_columns(heading):
            pieces = []
            for item in column:
                direction = item["direction"]
                rotation = next((angle for x, y, angle in ((1, 0, 0), (0, 1, 270),
                                                           (0, -1, 90), (-1, 0, 180))
                                 if abs(direction[0] - x) < .01 and abs(direction[1] - y) < .01), None)
                if rotation is None:
                    does_not_fit(title_id=item["id"], direction=direction)
                value = layout_label(registry, item["text"].strip(), 8)
                x0, y0, x1, y1 = position_text(registry.measure(value, 8), 0, 0, rotation=rotation)["bbox"]
                pieces.append((item["id"], value, rotation, x1 - x0, y1 - y0))
            columns.append((max(p[3] for p in pieces), sum(p[4] for p in pieces) + title_gap * (len(pieces) - 1), pieces))
        title_width = sum(c[0] for c in columns) + title_gap * (len(columns) - 1)
        title_height = max(c[1] for c in columns)
        strip = min(r.x0 for _, r in children) - box.x0
        require(strip, title_width + RULES["container_horizontal"][0] + STROKE / 2 + gap)
        require(box.height, title_height + 2 * RULES["container_vertical"][0] + STROKE)
        layers.append((ident, box, children, child_labels, columns, title_width, title_height))

    bounds = pymupdf.Rect(roots[0][1])
    for _, box in roots[1:]:
        bounds |= box
    inset = STROKE / 2
    tx = inset - bounds.x0 * scale
    ty = inset - bounds.y0 * scale
    nodes, texts, layer_evidence = [], [], []
    previous_bottom = None
    for ident, box, children, child_labels, columns, title_width, title_height in layers:
        if previous_bottom is not None:
            # Layer gaps follow the confirmed sibling-frame spacing. Translating a
            # whole layer preserves each frame's dimensions and internal coordinates.
            ty = max(ty, previous_bottom + RULES["sibling_frames"][0] + STROKE - box.y0 * scale)
        source_rects = {key: list(rect) for key, rect in [(ident, box), *children]}
        layer_evidence.append({"container": ident, "offset_pt": [tx, ty], "source_rects": source_rects})
        for key, rect in source_rects.items():
            placed = [v * scale + (tx, ty)[axis % 2] for axis, v in enumerate(rect)]
            node = {"id": key, "rect": placed}
            node.update({"container": True} if key == ident else {"text": child_labels[key]})
            nodes.append(node)
        previous_bottom = box.y1 * scale + ty
        strip_right = min(r.x0 for _, r in children) * scale + tx - gap
        strip_left = box.x0 * scale + tx + RULES["container_horizontal"][0] + STROKE / 2
        x = (strip_right + strip_left + title_width) / 2
        top = (box.y0 + box.y1) * scale / 2 + ty - title_height / 2
        for width, _, pieces in columns:
            y = top
            for key, value, rotation, _, height in pieces:
                texts.append({"id": key, "text": value, "x": x - width / 2,
                              "y": y + height / 2, "rotation": rotation, "owner": ident})
                y += height + title_gap
            x -= width + title_gap
    return {"kind": "scene", "nodes": nodes, "texts": texts,
            "nested_source_layout": {"scale": scale, "layers": layer_evidence},
            "width_pt": bounds.width * scale + 2 * inset, "height_pt": previous_bottom + inset,
            "policy": {"column": "single"}}


def nested_heading_columns(heading):
    """Bind upright source lines by horizontal overlap, then attach turned runs."""
    upright = [item for item in heading if abs(item["direction"][0]) > .99]
    columns = []
    for item in sorted(upright, key=lambda t: t["rect"][0], reverse=True):
        left, _, right, _ = item["rect"]
        if columns and left < columns[-1][1] and right > columns[-1][0]:
            lo, hi, pieces = columns[-1]
            columns[-1] = max(left, lo), min(right, hi), [*pieces, item]
        else:
            columns.append((left, right, [item]))
    for item in heading:
        if item in upright:
            continue
        left, _, right, _ = item["rect"]
        origin = item.get("origin")
        candidates = [(abs(origin[0] - (hi if item["direction"][1] > 0 else lo)), pieces)
                      for lo, hi, pieces in columns if origin and left < hi and right > lo]
        candidates.sort(key=lambda c: c[0])
        if len(candidates) > 1 and candidates[1][0] - candidates[0][0] < .01:
            raise ValueError("flow-nested-container-heading-unverified")
        if candidates:
            candidates[0][1].append(item)
        else:
            columns.append((left, right, [item]))
    return [sorted(pieces, key=lambda t: t["rect"][1])
            for _, _, pieces in sorted(columns, key=lambda c: c[0], reverse=True)]


def compact_flow_spec(page: dict) -> dict:
    """Map a verified orthogonal grid into ordered bands and sided edges."""
    from journal_pdf.editorial import ARROW_BOUNDARY_GAP

    source = flow_spec(page, preserve_skeleton=True, compact_links=True)["native_skeleton"]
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
            "policy":{"compact_native_grid":True,"column_gap":ARROW_BOUNDARY_GAP},
            **({"compact_links": source["compact_links"]} if "compact_links" in source else {})}
