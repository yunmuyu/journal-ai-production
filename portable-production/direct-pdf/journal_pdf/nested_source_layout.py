"""Source geometry and horizontal constraints for stacked layer containers."""
from collections import Counter, defaultdict

import pymupdf

from .common import FigureError
from .confirmed_spacing import RULES
from .editorial import PAD_X, PAD_Y, STROKE
from .font_review import multiline_ink_gap
from .fonts import position_text
from .label_layout import layout_label
from .text_geometry import rotate_point

BODY_PT = 8


def does_not_fit(**details):
    raise FigureError("nested-container-source-layout-does-not-fit",
                      "源图竖向尺寸或单栏栏宽无法保留 8 pt 文字与确认留白", **details)


def source_text_owners(boxes, source_objects):
    """Recover text ownership from source rectangles and source text bounds."""
    labels = {ident: [] for ident, _ in boxes}
    for item in source_objects:
        if item["kind"] != "native-text":
            continue
        rect = pymupdf.Rect(item["rect"])
        center = (rect.tl + rect.br) * .5
        candidates = [(key, box) for key, box in boxes
                      if center in box and (rect & box).get_area() >= .85 * rect.get_area()]
        owners = [key for key, box in candidates
                  if all(other_id == key or (other != box and other.contains(box))
                         for other_id, other in candidates)]
        if len(owners) != 1:
            raise ValueError("flow-nested-container-text-owner-unverified")
        labels[owners[0]].append(item)
    return labels


def horizontal_positions(edges, constraints, scale):
    """Each edge takes the smallest position satisfying all incoming lower bounds."""
    edges = sorted(set(edges))
    for left, right in zip(edges, edges[1:]):
        constraints[right].append((left, (right - left) * scale))
    result = {edges[0]: STROKE / 2}
    for right in edges[1:]:
        result[right] = max(result[left] + distance for left, distance in constraints[right])
    return result


def check_source_label_spacing(lines, measurement, scale, ident):
    """Test source baseline pitch with the 8 pt glyphs used by the scene."""
    ink_by_line = defaultdict(list)
    for glyph in measurement["glyphs"]:
        if not glyph["ch"].isspace():
            ink_by_line[glyph["line"]].append((glyph["ink"][1] - glyph["y"],
                                             glyph["ink"][3] - glyph["y"]))
    for index, (upper, lower) in enumerate(zip(lines, lines[1:])):
        if index not in ink_by_line or index + 1 not in ink_by_line:
            does_not_fit(label_id=ident)
        pitch = (lower["origin"][1] - upper["origin"][1]) * scale
        ink_gap = pitch + min(top for top, _ in ink_by_line[index + 1]) - max(
            bottom for _, bottom in ink_by_line[index])
        if ink_gap + 1e-6 < multiline_ink_gap(BODY_PT):
            does_not_fit(label_id=ident, source_ink_gap_at_8pt=ink_gap)


def measure_heading(heading, registry, scale, offset_y):
    columns = []
    for column in nested_heading_columns(heading):
        pieces = []
        for item in column:
            direction = item["direction"]
            rotation = next((angle for x, y, angle in ((1, 0, 0), (0, 1, 270),
                                                       (0, -1, 90), (-1, 0, 180))
                             if abs(direction[0] - x) < .01 and abs(direction[1] - y) < .01), None)
            if rotation is None or item["origin"] is None:
                does_not_fit(title_id=item["id"], direction=direction)
            value = layout_label(registry, item["text"].strip(), BODY_PT)
            measured = registry.measure(value, BODY_PT)
            placement = position_text(measured, 0, 0, rotation=rotation)
            x0, y0, x1, y1 = placement["bbox"]
            first = measured["glyphs"][0]
            _, baseline = rotate_point(first["x"], first["y"], rotation)
            y = item["origin"][1] * scale + offset_y - baseline - placement["offset"][1]
            pieces.append((item["id"], value, rotation, x1 - x0, y1 - y0, y))
        columns.append((max(piece[3] for piece in pieces), pieces))
    return columns


def nested_container_scene(boxes, labels, registry, *, verify_source_spacing=False):
    """Keep source y coordinates at the font scale and solve x independently."""
    parents = {
        ident: [outer_id for outer_id, outer in boxes
                if outer_id != ident and outer != box and outer.contains(box)]
        for ident, box in boxes
    }
    roots = sorted(((ident, box) for ident, box in boxes if not parents[ident]),
                   key=lambda row: row[1].y0)
    if (not roots or any(len(ids) > 1 for ids in parents.values()) or
            any(a[1].y1 >= b[1].y0 for a, b in zip(roots, roots[1:]))):
        raise ValueError("flow-nested-container-membership-unverified")

    # The modal body size excludes headings and isolated local reductions.
    sizes = Counter(run["size_pt"]
                    for ident, items in labels.items() if parents[ident]
                    for item in items for run in item["runs"] if run["size_pt"] > 0)
    if not sizes:
        raise ValueError("flow-nested-container-source-font-unverified")
    source_font_pt = sizes.most_common(1)[0][0]
    scale = BODY_PT / source_font_pt

    left, right = min(box.x0 for _, box in roots), max(box.x1 for _, box in roots)
    top, bottom = roots[0][1].y0, roots[-1][1].y1
    inset = STROKE / 2
    offset_y = inset - top * scale
    edges = [left, right]
    constraints = defaultdict(list)
    frame_x = RULES["container_horizontal"][0] + STROKE
    frame_y = RULES["container_vertical"][0] + STROKE
    title_pad_y = RULES["container_vertical"][0] + inset
    title_pad_x = RULES["container_horizontal"][0] + inset
    gap = 3 + STROKE
    title_gap = multiline_ink_gap(BODY_PT)
    layers = []
    for ident, box in roots:
        children = sorted([(child, rect) for child, rect in boxes if parents[child] == [ident]],
                          key=lambda row: (row[1].y0, row[1].x0))
        heading = labels[ident]
        if not children or not heading:
            raise ValueError("flow-nested-container-heading-unverified")
        strip_right = min(rect.x0 for _, rect in children)
        if any(item["rect"][2] > strip_right for item in heading):
            raise ValueError("flow-nested-container-heading-unverified")

        child_labels = {}
        for index, (child, rect) in enumerate(children):
            if not left < rect.x0 < rect.x1 < right:
                does_not_fit(id=child)
            edges.extend((rect.x0, rect.x1))
            lines = sorted(labels[child], key=lambda item: item["rect"][1])
            if not lines:
                raise ValueError("flow-nested-container-label-unverified")
            value = "\n".join(item["text"].strip() for item in lines)
            child_labels[child] = value
            measured = registry.measure(layout_label(registry, value, BODY_PT), BODY_PT)
            constraints[rect.x1].append((rect.x0, measured["width"] + 2 * PAD_X))
            constraints[rect.x0].append((left, frame_x))
            constraints[right].append((rect.x1, frame_x))
            if (rect.height * scale < measured["height"] + 2 * PAD_Y or
                    min(rect.y0 - box.y0, box.y1 - rect.y1) * scale < frame_y):
                does_not_fit(id=child)
            if verify_source_spacing:
                check_source_label_spacing(lines, measured, scale, child)
            for _, other in children[:index]:
                if min(rect.x1, other.x1) > max(rect.x0, other.x0):
                    if rect.y0 < other.y1:
                        raise ValueError("flow-nested-container-child-overlap")
                    if (rect.y0 - other.y1) * scale < gap:
                        does_not_fit(id=child)
                if min(rect.y1, other.y1) > max(rect.y0, other.y0):
                    before, after = sorted((rect, other), key=lambda r: r.x0)
                    if before.x1 >= after.x0:
                        does_not_fit(id=child)
                    constraints[after.x0].append((before.x1, gap))

        columns = measure_heading(heading, registry, scale, offset_y)
        title_width = sum(width for width, _ in columns) + title_gap * (len(columns) - 1)
        for _, pieces in columns:
            for key, _, _, _, height, y in pieces:
                if (y - height / 2 < box.y0 * scale + offset_y + title_pad_y or
                        y + height / 2 > box.y1 * scale + offset_y - title_pad_y):
                    does_not_fit(title_id=key)
        constraints[strip_right].append((left, title_pad_x + title_width + gap))
        layers.append((ident, box, children, child_labels, columns, title_width, strip_right))

    xmap = horizontal_positions(edges, constraints, scale)
    nodes, texts, layer_evidence = [], [], []
    for ident, box, children, child_labels, columns, title_width, strip_right in layers:
        source_rects = {key: list(rect) for key, rect in [(ident, box), *children]}
        layer_evidence.append({"container": ident, "source_rects": source_rects})
        for key, (x0, y0, x1, y1) in source_rects.items():
            is_frame = key == ident
            placed = [xmap[left if is_frame else x0], y0 * scale + offset_y,
                      xmap[right if is_frame else x1], y1 * scale + offset_y]
            node = {"id": key, "rect": placed}
            node.update({"container": True} if is_frame else {"text": child_labels[key]})
            nodes.append(node)
        x = (xmap[strip_right] - gap + xmap[left] + title_pad_x + title_width) / 2
        for width, pieces in columns:
            for key, value, rotation, _, _, y in pieces:
                texts.append({"id": key, "text": value, "x": x - width / 2,
                              "y": y, "rotation": rotation, "owner": ident})
            x -= width + title_gap

    return {"kind": "scene", "nodes": nodes, "texts": texts,
            "nested_source_layout": {"source_font_pt": source_font_pt, "scale_y": scale,
                                     "offset_y_pt": offset_y, "x_edges_pt": [[source, placed] for source, placed in xmap.items()],
                                     "layers": layer_evidence},
            "width_pt": xmap[right] + inset, "height_pt": (bottom - top) * scale + STROKE,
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
