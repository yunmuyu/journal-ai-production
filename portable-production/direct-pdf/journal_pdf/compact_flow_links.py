"""Geometry for verified circle terminals and external signals in compact grids."""
import math

import pymupdf

from .boundary_ports import node_boundary_point
from .common import FigureError
from .editorial import ARROW_BOUNDARY_GAP, ARROW_DEPTH, STROKE
from .scene import path_arrow_vertices, arrow_shaft_trim

NORMALS = {"left": (-1, 0), "top": (0, -1), "right": (1, 0), "bottom": (0, 1)}
EXTERNAL_INSET = .75
PUBLICATION_CIRCLE_RADIUS = 1.4
# Approximate PDF coordinate precision in source points.
PORT_ROUNDING_PT = .002
CAPTION_END_CLEARANCE = 1.


def hollow_run_length(link):
    dash = link["dash"]
    if link.get("arrow_style") != "triangle-outline" or not dash:
        return 0
    period = sum(dash)*(2 if len(dash) % 2 else 1)
    # Leave a visible second dash before the triangle base.
    return period + max(STROKE/2, dash[0]/2) + arrow_shaft_trim(link)


def link_axis(link):
    port = next(port for port in link["ports"] if port is not None)
    return 0 if NORMALS[port["side"]][0] else 1


def link_geometry(link, nodes, width, height, scale=1):
    """Resolve a bound rim and its shaft from measured frame ports."""
    def fail():
        raise FigureError("compact-flow-link-layout-unverified", "无法保留紧凑框图端标或外部信号线", id=link["id"])

    points, ends, circles = [], [], {}
    ports = link["ports"]
    for index, port in enumerate(ports):
        if port is None:
            anchor = ports[1-index]
            node = nodes[anchor["node"]]
            side = anchor["side"]
            point = list(node_boundary_point(node["rect"], node["kind"], side, anchor["fraction"]))
            axis = 0 if NORMALS[side][0] else 1
            inset = EXTERNAL_INSET*scale
            point[axis] = {"left": inset, "top": inset, "right": width-inset, "bottom": height-inset}[side]
            ends.append({"page": "external", "side": side, "fraction": point[1-axis]/(width if axis else height),
                         "inset_pt": EXTERNAL_INSET})
        else:
            node = nodes[port["node"]]
            side, fraction = port["side"], port["fraction"]
            point = list(node_boundary_point(node["rect"], node["kind"], side, fraction))
            endpoint = {"node": port["node"], "side": side, "fraction": fraction}
            if "circle" in port:
                source_radius = port["radius_pt"]
                if not math.isfinite(source_radius) or source_radius <= 0 or not link["dash"]:
                    fail()
                radius = PUBLICATION_CIRCLE_RADIUS
                x, y = point
                cross = 1 if NORMALS[side][0] else 0
                clearance = min(point[cross]-node["rect"][cross], node["rect"][cross+2]-point[cross])
                if node["kind"] != "rectangle" or clearance <= radius+STROKE:
                    fail()
                circles[port["circle"]] = [x-radius, y-radius, x+radius, y+radius]
                nx, ny = NORMALS[side]
                point = [x+nx*radius, y+ny*radius]
                endpoint = {"node": port["circle"], "side": side, "fraction": .5}
            ends.append(endpoint)
        points.append(point)
    axis = link_axis(link)
    cross = 1-axis
    delta = abs(points[1][cross]-points[0][cross])
    if delta:
        # Compare in source points using the less enlarged cross-axis span.
        # Legacy specs without source spans keep the original layout check.
        reference = next((i for i, port in enumerate(ports) if port and "circle" in port), 0)
        other = 1-reference
        target = ports[other]
        if (target and "circle" not in target and nodes[target["node"]]["kind"] == "rectangle"
                and all(port and "source_span_pt" in port for port in ports)):
            scales = []
            for port in ports:
                source_span = port["source_span_pt"]
                if not math.isfinite(source_span) or source_span <= 0:
                    fail()
                rect = nodes[port["node"]]["rect"]
                scales.append((rect[cross+2]-rect[cross])/source_span)
            if delta/min(scales) > PORT_ROUNDING_PT:
                fail()
            rect = nodes[target["node"]]["rect"]
            fraction = (points[reference][cross]-rect[cross])/(rect[cross+2]-rect[cross])
            if not 0 < fraction < 1:
                fail()
            ends[other]["fraction"] = fraction
        elif delta > PORT_ROUNDING_PT:
            fail()
        points[other][cross] = points[reference][cross]
    for index, port in enumerate(ports):
        if port is None:
            continue
        nx, ny = NORMALS[port["side"]]
        dx, dy = (points[1-index][axis]-points[index][axis] for axis in (0, 1))
        if dx*nx+dy*ny <= 0 or abs(dx*ny-dy*nx) > 1e-6:
            fail()
    arrow = link["arrow_at"]
    if arrow == 0 or (arrow is None and ports[1] and "circle" in ports[1] and
                      (ports[0] is None or "circle" not in ports[0])):
        points.reverse()
        ends.reverse()
    if arrow is None:
        ends = [None if "page" in end else end for end in ends]

    dash = link["dash"]
    if dash:
        if any(not math.isfinite(v) or v <= 0 for v in dash):
            fail()
        pattern = dash if len(dash) % 2 == 0 else dash*2
        trim = arrow_shaft_trim(link) if arrow is not None else 0
        visible_length = math.dist(*points) - trim
        length = visible_length/scale
        # Keep the source dash proportions when a source period won't fit the compact gap.
        # A complete period plus part of its first dash keeps a visible break and rim contact.
        period = sum(pattern)
        phase = length % period
        ends_at_ring = ends[1] and ends[1].get("node") in circles
        fit = (length/(period+pattern[0]/2) if length + 1e-6 < period+STROKE/2 or
               ends_at_ring and not STROKE/2 <= phase <= pattern[0] else 1.)
        dash = [value*fit*scale for value in dash]
        if (min(dash) <= STROKE/2 or
                visible_length + 1e-6 < max(min(1., fit)*period*scale+STROKE/2,
                                            hollow_run_length(link)-trim)):
            fail()
    return points, ends, circles, dash


def terminal_arrow_reserve(links, columns, bands):
    """Reserve room past the ring rim for the required arrow and dash lengths."""
    col_reserve, band_reserve = {}, {}
    for link in links:
        if None in link["ports"]:
            continue
        a, b = link["ports"]
        radius = PUBLICATION_CIRCLE_RADIUS * sum("circle" in port for port in (a, b))
        reserve = radius + max(0, hollow_run_length(link)-ARROW_BOUNDARY_GAP)
        if columns[a["node"]] != columns[b["node"]]:
            col = min(columns[a["node"]], columns[b["node"]])
            col_reserve[col] = max(col_reserve.get(col, 0), reserve)
        else:
            band = min(bands[a["node"]], bands[b["node"]])
            band_reserve[band] = max(band_reserve.get(band, 0), reserve)
    return col_reserve, band_reserve


def add_compact_links(scene, links, width, height):
    """Reserve external leads in the canvas and check that no object is obscured."""
    from .fonts import position_text

    nodes = {node["id"]: node for node in scene.nodes}
    padding = dict.fromkeys(NORMALS, 0.)
    for link in links:
        if None in link["ports"]:
            anchor = next(port for port in link["ports"] if port is not None)
            side = anchor["side"]
            minimum = hollow_run_length(link)
            if minimum:
                minimum += EXTERNAL_INSET + (PUBLICATION_CIRCLE_RADIUS if "circle" in anchor else 0)
            padding[side] = max(padding[side], link["length_pt"], minimum)

    # Caption height (or width for a vertical lead) can extend beyond the
    # original grid. Reserve it before binding the leads to the page edges.
    for link in links:
        captions = link.get("captions", [])
        if not captions:
            continue
        port = next(port for port in link["ports"] if port is not None)
        node = nodes[port["node"]]
        axis = link_axis(link)
        cross = 1-axis
        lead_clearance = EXTERNAL_INSET + (PUBLICATION_CIRCLE_RADIUS if "circle" in port else 0) + sum(caption_end_clearances(link))
        coord = node_boundary_point(node["rect"], node["kind"], port["side"], port["fraction"])[cross]
        low, high = (("left", "right"), ("top", "bottom"))[cross]
        extent = (width, height)[cross]
        for caption in captions:
            measure = scene.registry.measure(caption["text"], scene.size)
            bbox = position_text(measure, 0, 0, "center")["bbox"]
            lead_space = bbox[axis+2]-bbox[axis] + lead_clearance
            side = port["side"]
            padding[side] = max(padding[side], lead_space)
            need = bbox[cross+2]-bbox[cross]+caption_gap(caption)+1
            if caption["side"] < 0:
                padding[low] = max(padding[low], need-coord)
            else:
                padding[high] = max(padding[high], need-(extent-coord))

    dx, dy = padding["left"], padding["top"]
    width += dx + padding["right"]
    height += dy + padding["bottom"]
    for node in scene.nodes:
        node["rect"] = [v+offset for v, offset in zip(node["rect"], (dx, dy, dx, dy))]
    for path in scene.paths:
        path["points"] = [[x+dx, y+dy] for x, y in path["points"]]
    for text in scene.texts:
        text["x"] += dx
        text["y"] += dy
        text["position"] = position_text(text["measurement"], text["x"], text["y"], align=text["align"])

    rings = {}
    for link in links:
        points, ends, circles, dash = link_geometry(link, nodes, width, height)
        for port in link["ports"]:
            if port and "circle" in port:
                circle = port["circle"]
                rings[circle] = (link["id"], port["node"], circles[circle])
                # The frame edge under the open marker is knocked out to keep the center hollow.
                nodes[circle] = scene.shape(circle, circles[circle], "ellipse", fill=1)
        scene.line(link["id"], points, arrow=link["arrow_at"] is not None, dash=dash,
                   endpoint_nodes=ends, arrow_style=link.get("arrow_style", "standard"))
        for caption in link.get("captions", []):
            place_caption(scene, link, caption, points)

    verify_clearance(scene.nodes, scene.paths, (text["position"]["bbox"] for text in scene.texts), rings)
    return width, height


def caption_gap(caption):
    return max(1.25, caption["gap_pt"])


def caption_end_clearances(link):
    """Reserve the arrowhead's full axial extent at the headed end."""
    arrow_at = link["arrow_at"]
    if arrow_at is None:
        return CAPTION_END_CLEARANCE, CAPTION_END_CLEARANCE
    port = next(port for port in link["ports"] if port is not None)
    anchor_is_low = port["side"] in ("right", "bottom")
    head_is_low = anchor_is_low == (link["ports"][arrow_at] is not None)
    head = ARROW_DEPTH + (STROKE/2 if link.get("arrow_style") == "triangle-outline" else 0)
    clearances = (CAPTION_END_CLEARANCE + head, CAPTION_END_CLEARANCE)
    return clearances if head_is_low else clearances[::-1]


def place_caption(scene, link, caption, points):
    from .fonts import position_text

    axis = link_axis(link)
    cross = 1-axis
    lo, hi = sorted(point[axis] for point in points)
    anchor = list(points[0])
    anchor[axis] = lo + (hi-lo)*caption["fraction"]
    placed = scene.text(caption["id"], caption["text"], *anchor)
    bbox = placed["position"]["bbox"]
    half = (bbox[axis+2]-bbox[axis])/2
    low_clearance, high_clearance = caption_end_clearances(link)
    anchor[axis] = min(max(anchor[axis], lo+low_clearance+half), hi-high_clearance-half)
    side = caption["side"]
    near = bbox[cross+2] if side < 0 else bbox[cross]
    anchor[cross] += side*caption_gap(caption) + anchor[cross]-near
    placed["x"], placed["y"] = anchor
    placed["position"] = position_text(placed["measurement"], *anchor, align=placed["align"])
    if placed["measurement"]["text"] != caption["text"]:
        raise FigureError("compact-flow-caption-content", "外部信号图注无法原样保留", id=caption["id"])


def verify_clearance(nodes, paths, text_bounds, rings):
    """Check both shaft and Arrow5 envelope against rings and unrelated frames."""
    text_bounds = list(text_bounds)

    def bounds(points, pad):
        xs, ys = zip(*points)
        return pymupdf.Rect(min(xs)-pad, min(ys)-pad, max(xs)+pad, max(ys)+pad)

    def fail(ident, other):
        raise FigureError("compact-flow-link-collision", "端标或信号线会覆盖其他图元", id=ident, other=other)

    for path in paths:
        ident = path["id"]
        pts = path["points"]
        envelope = bounds(pts, STROKE/2)
        head = (bounds(path_arrow_vertices(path), STROKE/2 if path.get("arrow_style") == "triangle-outline" else 0)
                if path["arrow"] else None)
        endpoints = {end["node"] for end in path["endpoint_nodes"] or [] if end and "node" in end}
        for node in nodes:
            key = node["id"]
            rect = pymupdf.Rect(node["rect"])
            if key in rings:
                owner_path, _, _ = rings[key]
                collision = (ident != owner_path and envelope.intersects(rect + ((-STROKE/2,)*2+(STROKE/2,)*2))
                             or head is not None and head.intersects(rect))
            else:
                collision = key not in endpoints and (envelope.intersects(rect) or
                                                       head is not None and head.intersects(rect))
            if collision:
                fail(ident, key)
    for ident, (_, owner, rect) in rings.items():
        ink = pymupdf.Rect(rect) + (-STROKE/2, -STROKE/2, STROKE/2, STROKE/2)
        for node in nodes:
            if node["id"] not in {ident, owner} and ink.intersects(pymupdf.Rect(node["rect"])):
                fail(ident, node["id"])
        if any(ink.intersects(pymupdf.Rect(text)) for text in text_bounds):
            fail(ident, "text")
    for index, path in enumerate(paths):
        for other in paths[:index]:
            if bounds(path["points"], STROKE/2).intersects(bounds(other["points"], STROKE/2)):
                fail(path["id"], other["id"])


def verify_exported_dashed_links(page, scene, links):
    """Match every saved dashed stroke to one rebuilt signal shaft."""
    drawings = page.get_drawings()
    dashed = [drawing for drawing in drawings
              if "s" in drawing["type"] and drawing["dashes"] not in (None, "[] 0")]
    link_ids = {link["id"] for link in links if link["dash"]}
    expected = [path for path in scene.paths if path["id"] in link_ids]
    if len(dashed) != len(link_ids):
        raise FigureError("compact-flow-export-dashed-count", "导出的紧凑框图虚线数量与接驳结果不符，可能残留旧虚线轴",
                          expected=len(link_ids), actual=len(dashed))

    # Unfilled frames follow the plain shafts. Their position gives the common
    # translation applied by the final PDF crop and origin normalization.
    frame = next((node for node in scene.nodes if "fill" not in node and not node.get("invisible")), None)
    first_frame = sum(not path["arrow"] and not path["both"] for path in scene.paths)
    if len(expected) != len(link_ids) or frame is None or first_frame >= len(drawings):
        raise FigureError("compact-flow-export-dashed-shaft", "无法核对导出的虚线与接驳位置", ids=sorted(link_ids))
    frame_box = pymupdf.Rect(frame["rect"])
    exported_box = drawings[first_frame]["rect"]
    shift = exported_box.tl - frame_box.tl
    if abs(exported_box.br - (frame_box.br+shift)) > .01:
        raise FigureError("compact-flow-export-dashed-shaft", "无法从导出的框体核对虚线接驳位置", id=frame["id"])
    # Dashed paths paint in the same two groups as solid paths.
    expected.sort(key=lambda path: bool(path["arrow"]))
    for drawing, path in zip(dashed, expected):
        start, end = map(pymupdf.Point, path["points"])
        if path["arrow"]:
            end -= (end-start)*(arrow_shaft_trim(path)/abs(end-start))
        items = drawing["items"]
        pattern, _, phase = drawing["dashes"].partition("]")
        actual = [float(value) for value in pattern[1:].split()]
        if (len(items) != 1 or items[0][0] != "l"
                or abs(items[0][1] - (start+shift)) > .01
                or abs(items[0][2] - (end+shift)) > .01
                or float(phase) != 0 or len(actual) != len(path["dash"])
                or any(abs(a-b) > .001 for a, b in zip(actual, path["dash"]))):
            raise FigureError("compact-flow-export-dashed-shaft", "导出的虚线与重新接驳的位置或线型不符",
                              id=path["id"])
