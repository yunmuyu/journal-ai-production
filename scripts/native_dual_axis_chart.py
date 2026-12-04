"""Bind a framed native PDF chart with ordered marker-bearing series and reviewed text."""
from __future__ import annotations

from itertools import groupby
from math import cos, pi, sin

import pymupdf as fitz

from native_flow_binding import unique

EPS = .12


def _eq(a, b):
    return abs(a-b)<=EPS


def _segments(path):
    return path["type"]=="s" and all(item[0]=="l" for item in path["items"])


def _frame(paths):
    lines=[(ident,fitz.Rect(path["rect"])) for ident,path in paths
           if _segments(path) and len(path["items"])==1]
    horizontal=[(ident,b) for ident,b in lines if b.width>30 and _eq(b.height,0)]
    vertical=[b for _,b in lines if b.height>30 and _eq(b.width,0)]
    matches=[]
    for ident,top in horizontal:
        for _,bottom in horizontal:
            if not (_eq(top.x0,bottom.x0) and _eq(top.x1,bottom.x1) and bottom.y0-top.y0>25):
                continue
            bounds=fitz.Rect(top.x0,top.y0,top.x1,bottom.y0)
            if all(any(_eq(b.x0,x) and _eq(b.y0,bounds.y0) and _eq(b.y1,bounds.y1)
                       for b in vertical) for x in (bounds.x0,bounds.x1)):
                matches.append((bounds,ident))
    if not matches:
        raise ValueError("native-chart-frame-no-four-sided-stroke")
    plot,first=max(matches,key=lambda item:item[0].get_area())
    if any(other!=plot and other.get_area()>=plot.get_area()*.85 for other,_ in matches):
        raise ValueError("native-chart-frame-nonunique")
    inside=[(b,i) for b,i in matches if plot.contains(b) and b!=plot]
    legend=unique(inside,"native-chart-legend-frame-nonunique")[0]
    return plot,legend,first


def _shape(path):
    ops=[item[0] for item in path["items"]]
    if path["type"] not in ("fs","f") or path["fill"]!=[0,0,0]:
        return None
    if ops==["re"]:
        return "square"
    if ops==["c"]*4:
        return "circle"
    if ops==["l"]*3:
        return "triangle"
    return None


def _clip_polygon(points, plot):
    for axis, edge, sign in [(0,plot.x0,1),(0,plot.x1,-1),(1,plot.y0,1),(1,plot.y1,-1)]:
        if not points:
            break
        clipped=[]
        for a,b in zip(points[-1:]+points[:-1],points):
            ain=(a[axis]-edge)*sign>=0
            bin=(b[axis]-edge)*sign>=0
            if ain!=bin:
                u=(edge-a[axis])/(b[axis]-a[axis])
                clipped.append([a[0]+u*(b[0]-a[0]),a[1]+u*(b[1]-a[1])])
            if bin:
                clipped.append(b)
        points=clipped
    return points


def _marker_points(shape, path):
    r=fitz.Rect(path["rect"])
    if shape=="square":
        return [list(p) for p in (r.tl,r.tr,r.br,r.bl)]
    if shape=="triangle":
        return [item[1] for item in path["items"]]
    return [[(r.x0+r.x1+r.width*cos(i*pi/16))/2,
             (r.y0+r.y1+r.height*sin(i*pi/16))/2] for i in range(32)]


def _series(paths, plot, first):
    cutoff=next(i for i,(ident,_) in enumerate(paths) if ident==first)
    batches=[list(rows) for _,rows in groupby(paths[:cutoff],key=lambda item:_segments(item[1]))]
    if len(batches) not in (4,6):
        raise ValueError("native-chart-series-paint-order-unbound")
    series={}
    for strokes,markers in zip(batches[::2],batches[1::2]):
        if not all(_segments(path) for _,path in strokes):
            raise ValueError("native-chart-unbound-curve-stroke")
        shape=unique(list({_shape(path) for _,path in markers}),"native-chart-series-marker-nonunique")
        if shape is None or shape in series:
            raise ValueError("native-chart-series-marker-nonunique")
        points=[]
        for _,stroke in strokes:
            pieces=[item[1:] for item in stroke["items"]]
            if any(a[-1]!=b[0] for a,b in zip(pieces,pieces[1:])):
                raise ValueError("native-chart-series-disconnected-object")
            line=[pieces[0][0],*[p[1] for p in pieces]]
            if any(b[0]<a[0]-EPS for a,b in zip(line,line[1:])):
                raise ValueError("native-chart-series-x-order-invalid")
            points.append(line)
        if (not _eq(points[0][0][0],plot.x0) or abs(points[-1][-1][0]-plot.x1)>3
                or any(not (plot.x0-EPS<=p[0]<=plot.x1+EPS and plot.y0-EPS<=p[1]<=plot.y1+EPS) for line in points for p in line)
                or any(b[0][0]<=a[-1][0] for a,b in zip(points,points[1:]))):
            raise ValueError("native-chart-series-outside-axis")
        vertices=[fitz.Point(p) for line in points for p in line]
        # Expanded bounding boxes account for triangle optical centre and
        # physically split dashes. Marker association also requires paint order.
        for _,mark in markers:
            box=fitz.Rect(mark["rect"])
            allowance=max(box.width,box.height)*2 if len(points)>1 else max(box.width,box.height)
            center=(box.tl+box.br)*.5
            if min(abs(v-center) for v in vertices)>allowance:
                raise ValueError("native-chart-marker-off-series")
        series[shape]=(strokes,markers,points)
    return series


def _major_ticks(paths, plot, legend):
    marks={"x":{},"left":{},"right":{}}
    for ident,path in paths:
        if not _segments(path) or len(path["items"])!=1:
            continue
        b=fitz.Rect(path["rect"])
        if legend.contains(b):
            continue
        if _eq(b.height,0) and 0<b.width<plot.width*.05 and plot.y0-EPS<=b.y0<=plot.y1+EPS:
            if _eq(b.x0,plot.x0):
                marks["left"][b.y0]=(b.width,ident)
            elif _eq(b.x1,plot.x1):
                marks["right"][b.y0]=(b.width,ident)
        if _eq(b.width,0) and 0<b.height<plot.height*.05 and _eq(b.y1,plot.y1):
            marks["x"][b.x0]=(b.height,ident)
    if not all(marks.values()):
        raise ValueError("native-chart-missing-axis-ticks")
    return {side:[(position,ident,length>=max(v[0] for v in ticks.values())*.8)
                  for position,(length,ident) in sorted(ticks.items(),reverse=side!="x")]
            for side,ticks in marks.items()}


def dual_axis_spec(page, registry, review):
    from journal_pdf.editorial import LABEL_CLEARANCE, TICK_CLEARANCE, display_content
    from journal_pdf.common import PT_PER_MM

    if page["rotation"] or page["counts"]["images"]:
        raise ValueError("native-chart-source-not-vector-upright")
    drawings=[(o["id"],o["geometry"]) for o in page["objects"] if o["kind"]=="native-path"]
    plot,legend,first=_frame(drawings)
    series=_series(drawings,plot,first)
    cutoff=next(i for i,(ident,_) in enumerate(drawings) if ident==first)
    ticks=_major_ticks(drawings[cutoff:],plot,legend)
    swatches=sorted([(shape,path) for _,path in drawings if (shape:=_shape(path)) and legend.contains(fitz.Rect(path["rect"]))],
                    key=lambda row:row[1]["rect"][1])
    rows=review["legend"]
    if len(rows)!=len(swatches) or len(swatches)!=len(series) or set(series)!={shape for shape,_ in swatches}:
        raise ValueError("native-chart-legend-series-binding")
    axis=review["axes"]
    if set(axis)!={"x","left","right"}:
        raise ValueError("native-chart-axis-text-review-required")
    if any(sum(major for _,_,major in ticks[side])!=len(axis[side]["ticks"]) for side in ticks):
        raise ValueError("native-chart-major-tick-count-mismatch")
    if set(r["side"] for r in rows)!={"left","right"}:
        raise ValueError("native-chart-series-axis-review-required")
    texts,paths=[],[]
    def text(ident,value,x,y,role,align="center",rotation=0):
        texts.append({"id":ident,"text":value,"x":x,"y":y,"align":align,"rotation":rotation,"role":role})
    def ink(value,role):
        m=registry.measure(display_content(value,role),8,role=role)
        return m["width"],m["height"]
    def line(ident,points,**style):
        paths.append({"id":ident,"points":points,"semantic_role":"decorative","width":.5,**style})
    def marker(ident,points):
        line(ident,points,closed=True,fill=0,width=0)
    legend_data=[]
    for row,(shape,swatch) in zip(rows,swatches):
        legend_data.append((row,shape,swatch,ink(row["text"],"legend-label")))
    legend_width=9+sum(w+15 for _,_,_,(w,_) in legend_data)+6*(len(rows)-1)
    left_tick=max(ink(x,"axis-tick")[0] for x in axis["left"]["ticks"])
    right_tick=max(ink(x,"axis-tick")[0] for x in axis["right"]["ticks"])
    lt=ink(axis["left"]["title"],"axis-title")[1]
    rt=ink(axis["right"]["title"],"axis-title")[1]
    x0=1+lt+LABEL_CLEARANCE+left_tick+TICK_CLEARANCE
    right=1+rt+LABEL_CLEARANCE+right_tick+TICK_CLEARANCE
    pw=60*PT_PER_MM-2-x0-right
    width=x0+pw+right
    if legend_width>width-2 or pw<=60:
        raise ValueError("native-chart-legend-or-axis-width")
    legend_top=1
    legend_height=max(h for _,_,_,(_,h) in legend_data)+5.4
    y0=legend_top+legend_height+4
    # Equal scaling keeps curve point positions relative to both source axes.
    scale=pw/plot.width
    bottom=y0+plot.height*scale
    def mapped(p):
        return [x0+(p[0]-plot.x0)*scale,y0+(p[1]-plot.y0)*scale]
    for shape,(strokes,markers,parts) in series.items():
        for (ident,_),points in zip(strokes,parts):
            line(ident,[mapped(p) for p in points])
        for ident,m in markers:
            polygon=_clip_polygon(_marker_points(shape,m),plot)
            if polygon:
                marker(ident,[mapped(p) for p in polygon])
    line("plot-frame",[[x0,y0],[x0+pw,y0],[x0+pw,bottom],[x0,bottom],[x0,y0]])
    groups=[]
    title_gaps=[]
    # The shared lower-right/left corner needs room for the bottommost
    # vertical tick. Move the entire horizontal-label row as one unit.
    x_label_top=max(TICK_CLEARANCE,2+max(
        ink(value,"axis-tick")[1]/2 for side in ("left","right") for value in axis[side]["ticks"]))
    x_label_height=max(ink(value,"axis-tick")[1] for value in axis["x"]["ticks"])
    for side,positions in ticks.items():
        labels=iter(axis[side]["ticks"])
        label_ids=[]
        for at,ident,major in positions:
            reach=2.5 if major else 1.4
            if side=="x":
                x,_=mapped((at,0))
                line(ident,[[x,bottom],[x,bottom-reach]])
            else:
                _,y=mapped((0,at))
                x=x0 if side=="left" else x0+pw
                line(ident,[[x,y],[x+(reach if side=="left" else -reach),y]])
            if not major:
                continue
            label=next(labels)
            ident += "-label"
            label_ids.append(ident)
            w,h=ink(label,"axis-tick")
            if side=="x":
                text(ident,label,x,bottom+x_label_top+x_label_height-h/2,"axis-tick")
            else:
                text(ident,label,x+(-TICK_CLEARANCE if side=="left" else TICK_CLEARANCE),y,
                     "axis-tick","right" if side=="left" else "left")
        groups.append({"id":side,"text_ids":label_ids})
    h=max(ink(x,"axis-tick")[1] for x in axis["x"]["ticks"])
    title=axis["x"]["title"]
    th=ink(title,"axis-title")[1]
    text("x-title",title,x0+pw/2,bottom+x_label_top+h+LABEL_CLEARANCE+th/2,"axis-title")
    text("left-title",axis["left"]["title"],1+lt/2,(y0+bottom)/2,"axis-title",rotation=90)
    text("right-title",axis["right"]["title"],width-1-rt/2,(y0+bottom)/2,"axis-title",rotation=90)
    for group in groups:
        side=group["id"]
        title_gaps.append({"title_id":side+"-title","tick_ids":group["text_ids"],
                           "side":"bottom" if side=="x" else side,"gap_pt":LABEL_CLEARANCE})
    cursor=(width-legend_width)/2+4.5
    cy=legend_top+legend_height/2
    for i,(row,shape,swatch,(w,_)) in enumerate(legend_data):
        ident="legend-"+str(i)
        box=fitz.Rect(swatch["rect"])
        samples=[]
        for _,candidate in drawings[cutoff:]:
            bounds=fitz.Rect(candidate["rect"])
            if (_segments(candidate) and len(candidate["items"])==1 and _eq(bounds.height,0)
                    and legend.contains(bounds) and not _eq(bounds.y0,legend.y0)
                    and not _eq(bounds.y0,legend.y1) and box.y0<=bounds.y0<=box.y1):
                samples.append(bounds)
        if not samples or len(samples)>2 or any(not _eq(b.y0,samples[0].y0) for b in samples):
            raise ValueError("native-chart-legend-line-ambiguous")
        sx0=min(b.x0 for b in samples)
        sx1=max(b.x1 for b in samples)
        sy=samples[0].y0
        def mapped_symbol(x,y):
            return [cursor+(x-sx0)*12/(sx1-sx0),cy+(y-sy)*scale]
        for j,sample in enumerate(samples):
            line(ident+"-line-"+str(j),[mapped_symbol(sample.x0,sy),mapped_symbol(sample.x1,sy)])
        marker(ident+"-marker",[mapped_symbol(x,y) for x,y in _marker_points(shape,swatch)])
        text(ident,row["text"],cursor+15,cy,"legend-label","left")
        cursor+=w+21
    return {"kind":"scene","width_pt":width,"height_pt":bottom+x_label_top+h+LABEL_CLEARANCE+th+2,
            "paths":paths,"texts":texts,"axis_tick_groups":groups,"axis_label_gap_checks":title_gaps,
            "native_chart_topology":{"frame":list(plot),"mappedFrame":[x0,y0,x0+pw,bottom],
                                     "series":[{"shape":shape,"axis":row["side"],"label":row["text"],
                                                "sourcePaths":[ident for ident,_ in series[shape][0]]}
                                               for row,(shape,_) in zip(rows,swatches)]}}
