"""Geometry for verified circle terminals and external signals in compact grids."""
import math

import pymupdf

from .boundary_ports import node_boundary_point
from .common import FigureError
from .editorial import STROKE
from .scene import arrow_vertices

NORMALS = {"left": (-1, 0), "top": (0, -1), "right": (1, 0), "bottom": (0, 1)}
EXTERNAL_INSET = .75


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
                radius = port["radius_pt"]*scale
                if not STROKE/2 < radius <= 1 or not link["dash"]:
                    fail()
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
        length = math.dist(*points)/scale - (2.2 if arrow is not None else 0)
        # Keep the source dash proportions when a source period won't fit the compact gap.
        # A complete period plus part of its first dash keeps a visible break and rim contact.
        period = sum(pattern)
        phase = length % period
        ends_at_ring = ends[1] and ends[1].get("node") in circles
        fit = (length/(period+pattern[0]/2) if length < period+STROKE/2 or
               ends_at_ring and not STROKE/2 <= phase <= pattern[0] else 1.)
        dash = [value*fit*scale for value in dash]
        visible_length = math.dist(*points) - (2.2 if arrow is not None else 0)
        if min(dash) <= STROKE/2 or visible_length < min(1., fit)*period*scale+STROKE/2:
            fail()
    return points, ends, circles, dash


def terminal_arrow_reserve(links, columns, bands):
    """Keep the existing minimum arrow length measured from the circle's rim."""
    col_reserve, band_reserve = {}, {}
    for link in links:
        if link["arrow_at"] is None or None in link["ports"]:
            continue
        a, b = link["ports"]
        radius = max(a.get("radius_pt", 0), b.get("radius_pt", 0))
        if columns[a["node"]] != columns[b["node"]]:
            col = min(columns[a["node"]], columns[b["node"]])
            col_reserve[col] = max(col_reserve.get(col, 0), radius)
        else:
            band = min(bands[a["node"]], bands[b["node"]])
            band_reserve[band] = max(band_reserve.get(band, 0), radius)
    return col_reserve, band_reserve


def add_compact_links(scene, links, width, height):
    """Reserve external leads in the canvas and check that no object is obscured."""
    nodes = {node["id"]: node for node in scene.nodes}
    padding = dict.fromkeys(NORMALS, 0.)
    for link in links:
        if None in link["ports"]:
            anchor = next(port for port in link["ports"] if port is not None)
            padding[anchor["side"]] = max(padding[anchor["side"]], link["length_pt"])

    dx, dy = padding["left"], padding["top"]
    width += dx + padding["right"]
    height += dy + padding["bottom"]
    for node in scene.nodes:
        node["rect"] = [v+offset for v, offset in zip(node["rect"], (dx, dy, dx, dy))]
    for path in scene.paths:
        path["points"] = [[x+dx, y+dy] for x, y in path["points"]]
    from .fonts import position_text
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
                   endpoint_nodes=ends)

    verify_clearance(scene.nodes, scene.paths, (text["position"]["bbox"] for text in scene.texts), rings)
    return width, height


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
        head = bounds(arrow_vertices(pts), 0) if path["arrow"] else None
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
            end -= (end-start)*(2.2*path.get("arrow_scale", 1)/abs(end-start))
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
