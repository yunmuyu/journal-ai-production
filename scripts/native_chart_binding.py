"""Compile a single Cartesian native chart with one series and reference line."""
import re

import pymupdf as fitz

from native_flow_binding import unique


def chart_spec(page: dict, registry, *, review: dict | None = None) -> dict:
    """Bind axis, ticks, markers and a line-only legend; reject other geometry."""
    if review is not None:
        from native_dual_axis_chart import dual_axis_spec
        return dual_axis_spec(page,registry,review)
    if page["rotation"] or page["counts"]["images"]:
        raise ValueError("chart-source-must-be-upright-and-native")
    objects = page["objects"]
    drawings = {obj["id"]: obj["geometry"] for obj in objects if obj["kind"] == "native-path"}
    labels = [obj for obj in objects if obj["kind"] == "native-text"]
    white = [fitz.Rect(d["rect"]) for d in drawings.values()
             if d["type"] == "f" and d["fill"] == [1, 1, 1]
             and len(d["items"]) == 1 and d["items"][0][0] == "re"]
    if len(white) != 2:
        raise ValueError("chart-plot-background-ambiguous")
    page_box, plot = sorted(white, key=lambda b: b.get_area(), reverse=True)
    if not page_box.contains(plot):
        raise ValueError("chart-plot-background-outside-page")
    lines = {i: d for i, d in drawings.items() if d["type"] == "s"
             and all(p[0] == "l" for p in d["items"])}
    series_id = unique([i for i,d in lines.items() if len(d["items"]) > 2],
                       "chart-series-path-ambiguous")
    series = lines[series_id]
    frame = unique([fitz.Rect(d["rect"]) for d in drawings.values()
                    if d["type"] == "fs" and d["fill"] == [1, 1, 1]
                    and plot.contains(fitz.Rect(d["rect"]))], "chart-legend-frame-ambiguous")
    legend = unique([o for o in labels if frame.contains(fitz.Rect(o["rect"]))],
                    "chart-legend-label-ambiguous")
    swatch_id = unique([i for i,d in lines.items() if d["dashes"] != "[] 0"
                        and frame.contains(fitz.Rect(d["rect"]))], "chart-legend-swatch-ambiguous")
    swatch = lines[swatch_id]
    ref_id = unique([i for i,d in lines.items() if i != swatch_id and d["color"] == swatch["color"]
                     and d["dashes"] == swatch["dashes"] and abs(d["rect"][0]-d["rect"][2]) < .05
                     and abs(d["rect"][1]-plot.y0) < .05 and abs(d["rect"][3]-plot.y1) < .05],
                    "chart-reference-line-ambiguous")
    x0, y0 = 31., 8.
    scale = 128. / plot.width
    def mapped(point):
        return [x0+(point[0]-plot.x0)*scale, y0+(point[1]-plot.y0)*scale]

    def path(ident, points, gray=0, dash=None, role="decorative"):
        return {"id": ident, "points": points, "gray": gray, "dash": dash, "width": .5,
                "semantic_role": role}

    paths, texts, markers = [], [], []
    bottom = mapped(plot.br)[1]
    axes, xticks, yticks = set(), {}, {}
    for ident,d in lines.items():
        if ident in {series_id,ref_id,swatch_id}:
            continue
        item = unique(d["items"], f"chart-unbound-stroke:{ident}")
        a,b = sorted(item[1:])
        xa,ya = a
        xb,yb = b
        black = d["color"] == [0,0,0]
        if abs(xa-xb)<.05 and abs(ya-plot.y0)<.05 and abs(yb-plot.y1)<.05:
            if black and min(abs(xa-plot.x0),abs(xa-plot.x1))<.05:
                axes.add("left" if abs(xa-plot.x0)<.05 else "right")
            elif black:
                raise ValueError(f"chart-unbound-vertical-stroke:{ident}")
        elif abs(ya-yb)<.05 and abs(xa-plot.x0)<.05 and abs(xb-plot.x1)<.05:
            if black and min(abs(ya-plot.y0),abs(ya-plot.y1))<.05:
                axes.add("top" if abs(ya-plot.y0)<.05 else "bottom")
            elif black:
                raise ValueError(f"chart-unbound-horizontal-stroke:{ident}")
        elif black and abs(xa-xb)<.05 and abs(ya-plot.y1)<.05 and yb>ya:
            xticks[ident]=xa
            paths.append(path(ident, [mapped(a),[mapped(a)[0],bottom+3]]))
            continue
        elif black and abs(ya-yb)<.05 and abs(xb-plot.x0)<.05 and xa<xb:
            yticks[ident]=ya
            paths.append(path(ident, [[x0-3,mapped(b)[1]],mapped(b)]))
            continue
        else:
            raise ValueError(f"chart-unclassified-stroke:{ident}")
        paths.append(path(ident,[mapped(a),mapped(b)],0 if black else .82,
                          role="decorative" if black else "chart-grid"))
    if len(axes)!=4 or not xticks or not yticks:
        raise ValueError("chart-axis-frame-incomplete")
    used_ticks = set()
    tick_groups = {"x": [], "y": []}
    titles = set()
    for obj in labels:
        rect = fitz.Rect(obj["rect"])
        cx,cy = (rect.tl+rect.br)*.5
        out = {"id":obj["id"],"text":obj["text"]}
        if obj == legend:
            out.update(role="legend-label",x=89,y=8,align="left")
        elif re.fullmatch(r"-?\d+(?:\.\d+)?",obj["text"].strip()):
            xmatch = [(i,x) for i,x in xticks.items() if rect.y0>plot.y1 and abs(x-cx)<1]
            ymatch = [(i,y) for i,y in yticks.items() if rect.x1<plot.x0 and abs(y-cy)<1]
            tick, at = unique(xmatch+ymatch,f"chart-tick-label-ambiguous:{obj['id']}")
            if tick in used_ticks:
                raise ValueError("chart-tick-label-duplicate")
            used_ticks.add(tick)
            if xmatch:
                tick_groups["x"].append(obj["id"])
                out.update(role="axis-tick",x=mapped((at,0))[0],y=bottom+10)
            else:
                tick_groups["y"].append(obj["id"])
                out.update(role="axis-tick",x=x0-6,y=mapped((0,at))[1],align="right")
        elif rect.y0>plot.y1 and obj["direction"]==[1,0] and "x" not in titles:
            titles.add("x")
            out.update(role="axis-title",x=x0+64,y=bottom+21)
        elif rect.x1<plot.x0 and obj["direction"]==[0,-1] and "y" not in titles:
            titles.add("y")
            out.update(role="axis-title",text=re.sub(r"\s*\(%\)$","/%",obj["text"]),
                       x=7,y=(y0+bottom)/2,rotation=90)
        else:
            raise ValueError(f"chart-text-role-ambiguous:{obj['id']}")
        texts.append(out)
    if used_ticks != set(xticks)|set(yticks) or titles != {"x","y"}:
        raise ValueError("chart-axis-text-incomplete")
    points = []
    for _,a,b in series["items"]:
        if points and points[-1]!=a:
            raise ValueError("chart-series-discontinuous")
        if not points: points.append(a)
        points.append(b)
    paths.append(path(series_id,[mapped(p) for p in points]))
    for ident,d in drawings.items():
        bounds = fitz.Rect(d["rect"])
        if ident in lines or (d["fill"]==[1,1,1] and (
                (d["type"]=="f" and bounds in white) or (d["type"]=="fs" and bounds==frame))):
            continue
        if d["type"]!="fs" or d["fill"]!=series["color"] or [item[0] for item in d["items"]] != ["c"]*8:
            raise ValueError(f"chart-unbound-marker:{ident}")
        cx,cy = (bounds.tl+bounds.br)*.5
        if min(abs(fitz.Point(cx,cy)-fitz.Point(p)) for p in points)>.1:
            raise ValueError(f"chart-marker-off-series:{ident}")
        x,y = mapped((cx,cy))
        markers.append({"id":ident,"shape":"ellipse","rect":[x-.9,y-.9,x+.9,y+.9],"fill":0})
    paths.append(path(ref_id,[mapped(p) for p in lines[ref_id]["items"][0][1:]],dash=[3,2]))
    from journal_pdf.confirmed_spacing import horizontal_stroke_bounds
    from journal_pdf.editorial import display_content
    from journal_pdf.fonts import position_text
    from journal_pdf.legend_collision import boxes_overlap, segment_box_distance

    label = next(t for t in texts if t["id"] == legend["id"])
    measure = registry.measure(display_content(label["text"],"legend-label"),8,role="legend-label")
    label_box = position_text(measure,16,0,align="left")["bbox"]
    swatch_box = horizontal_stroke_bounds(path(swatch_id,[[0,0],[12,0]],dash=[3,2]))
    left, right = swatch_box[0]-4.75, label_box[2]+4.75
    top, base = min(label_box[1],swatch_box[1])-2.95,max(label_box[3],swatch_box[3])+2.95
    inset = 3
    y_top, y_bottom = y0+inset-top, bottom-inset-base
    x_right, x_left = x0+128-inset-right, x0+inset-left
    legend_backgrounds = []
    for x,y in ((x_right,y_top),(x_left,y_top),(x_right,y_bottom),(x_left,y_bottom)):
        rect = [x+left,y+top,x+right,y+base]
        if not fitz.Rect(x0+inset-.001,y0+inset-.001,x0+128-inset+.001,bottom-inset+.001).contains(fitz.Rect(rect)):
            continue
        if any(segment_box_distance(a,b,rect)<1.5 for p in paths if p["id"] in {series_id,ref_id}
               for a,b in zip(p["points"],p["points"][1:])):
            continue
        if any(boxes_overlap(rect,node["rect"],1.5) for node in markers):
            continue
        l,t,r,b = rect
        paths.append(path("legend-frame",[[l,t],[r,t],[r,b],[l,b],[l,t]]) | {"width":None})
        legend_backgrounds.append({"frame_id":"legend-frame","foreground_path_ids":["legend-frame",swatch_id],
                                   "foreground_text_ids":[label["id"]],"foreground_node_ids":[]})
        break
    else:
        shift = max(0,base-top+3-y0)
        for item in paths:
            item["points"] = [[x,y+shift] for x,y in item["points"]]
        for item in markers:
            item["rect"] = [coord+shift if i%2 else coord for i,coord in enumerate(item["rect"])]
        for item in texts:
            item["y"] += shift
        bottom += shift
        x,y = x_right, 1-top
    label.update(x=x+16,y=y)
    paths.append(path(swatch_id,[[x,y],[x+12,y]],dash=[3,2]))
    return {"kind":"scene","width_pt":164,"height_pt":bottom+27,"paths":paths,
            "texts":texts,"nodes":markers,
            "legend_backgrounds":legend_backgrounds,
            "legend_data_checks":[{"frame_id":"legend-frame","data_path_ids":[series_id,ref_id]}] if legend_backgrounds else [],
            "axis_tick_groups":[{"id":axis,"text_ids":ids} for axis,ids in tick_groups.items()]}
