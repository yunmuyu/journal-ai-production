"""Opt-in raster chart legend replacement with exact retained image pixels."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

from prepare_route_specs import checked


def _overlap(a, b):
    return max(a[0], b[0]) < min(a[2], b[2]) and max(a[1], b[1]) < min(a[3], b[3])


def _contains(a, b):
    return a[0] <= b[0] < b[2] <= a[2] and a[1] <= b[1] < b[3] <= a[3]


def _source_image(path: Path) -> Image.Image:
    with Image.open(path) as source:
        white = Image.new("RGBA", source.size, "white")
        white.alpha_composite(source.convert("RGBA"))
        return white.convert("L")


def _legend_source(registration: dict, root: Path):
    ref = registration["source"]
    bound = checked(root / ref["path"], ref["sha256"], root)
    source = _source_image(root / bound["path"])
    legend = registration["legend_reuse"]
    mask, symbols = legend["mask"], legend["symbols"]
    labels = [row for row in registration["labels"] if row["role"] == "legend-label"]
    if (len(labels) != 3 or not registration["protected"]
            or len({row["id"] for row in labels}) != 3
            or set(symbols) != {row["id"] for row in labels}):
        raise ValueError("raster-legend-reuse-row-binding")
    boxes = [mask, *symbols.values(), *registration["protected"], *(row["box"] for row in labels)]
    if any(len(box) != 4 or any(type(v) is not int for v in box)
           or not _contains([0, 0, *source.size], box) for box in boxes):
        raise ValueError("raster-legend-reuse-region-invalid")
    if any(_overlap(mask, protected) for protected in registration["protected"]):
        raise ValueError("raster-legend-reuse-mask-protected-overlap")
    if any(not _contains(mask, box) for box in [*symbols.values(), *(row["box"] for row in labels)]):
        raise ValueError("raster-legend-reuse-crop-outside-mask")
    for index, row in enumerate(labels):
        symbol = symbols[row["id"]]
        label = row["box"]
        if (symbol[2] > label[0] or symbol[1] >= label[3] or symbol[3] <= label[1]
                or index and symbols[labels[index-1]["id"]][3] > symbol[1]
                or source.crop(symbol).getextrema()[0] >= 180):
            raise ValueError("raster-legend-reuse-swatch-unbound")
    left, top, right, bottom = mask
    if not (0 < left < right < source.width and 0 < top < bottom < source.height):
        raise ValueError("raster-legend-reuse-mask-border-not-clear")
    border = Image.new("L", source.size, 0)
    pen = ImageDraw.Draw(border)
    pen.rectangle((left-1, top-1, right, bottom), outline=255)
    if Image.composite(source, Image.new("L", source.size, 255), border).getextrema()[0] < 245:
        raise ValueError("raster-legend-reuse-mask-border-not-clear")
    return bound, source, mask, symbols, labels


def add_legend_reuse(spec: dict, registration: dict, root: Path, registry) -> dict:
    from journal_pdf.editorial import PAD_X, PAD_Y, STROKE, display_content
    from journal_pdf.journal_rules import load_rules
    from raster_chart_reletter import text_box

    bound, source, mask, symbols, labels = _legend_source(registration, root)
    rules = load_rules()["normative"]
    gap = rules["multiline_ink_gap_pt"]
    above = registration["legend_reuse"].get("placement")=="above-horizontal"
    body = spec["assets"][0]
    x0,y0,x1,_ = body["target"]
    source_scale = (x1-x0)/source.width
    texts, assets = [], []
    top = PAD_Y
    cursor = PAD_X
    for row in labels:
        ident = row["id"]
        label = {"id":ident,"role":"legend-label","text":display_content(row.get("display",row["text"]),"legend-label"),
                 "x":0,"y":0,"align":"left","rotation":0}
        ink = text_box(label,registry)
        clip = symbols[ident]
        sw,sh = (clip[2]-clip[0])*source_scale,(clip[3]-clip[1])*source_scale
        symbol_width = sw if above else max((q[2]-q[0])*source_scale for q in symbols.values())
        label.update(x=cursor+symbol_width+gap-ink[0],y=top-ink[1])
        placed = text_box(label,registry)
        x = cursor+(symbol_width-sw)/2
        y = (placed[1]+placed[3]-sh)/2
        texts.append(label)
        assets.append({"id":"swatch-"+ident,"role":"legend-swatch","source_kind":"raster",
                       "path":bound["path"],"clip":clip,"target":[x,y,x+sw,y+sh],"gray":True})
        if above:
            cursor = placed[2]+2*gap
        else:
            top = placed[3]+gap
    if above:
        tallest=max(max(text_box(label,registry)[3],symbol["target"][3])
                    for label,symbol in zip(texts,assets))
        topmost=min(min(text_box(label,registry)[1],symbol["target"][1])
                    for label,symbol in zip(texts,assets))
        if topmost<PAD_Y:
            shift=PAD_Y-topmost
            for label,symbol in zip(texts,assets):
                label["y"]+=shift
                symbol["target"]=[v+shift if i%2 else v for i,v in enumerate(symbol["target"])]
            tallest+=shift
        frame_height=tallest+PAD_Y
        frame_width=max(text_box(label,registry)[2] for label in texts)+PAD_X
        if frame_width+1>spec["width_pt"]:
            raise ValueError("raster-legend-reuse-capacity: horizontal legend exceeds chart")
        left=max(.5,min((x0+x1-frame_width)/2,spec["width_pt"]-frame_width-.5))
        frame_top=.5
        shift=max(0,frame_top+frame_height+gap-y0)
        for label in spec["texts"]:
            label["y"]+=shift
        body["target"]=[v+shift if i%2 else v for i,v in enumerate(body["target"])]
        spec["height_pt"]+=shift
        rect=[left,frame_top,left+frame_width,frame_top+frame_height]
        safe=None
    else:
        frame_width=max(text_box(label,registry)[2] for label in texts)+PAD_X
        frame_height=top-gap+PAD_Y
        viewport=registration["legend_reuse"]["plot"]
        anchor=registration["legend_reuse"]["anchor"]
        if not _contains([0,0,*source.size],viewport) or len(anchor)!=2:
            raise ValueError("raster-legend-reuse-plot-region-invalid")
        left,frame_top=x0+anchor[0]*source_scale,y0+anchor[1]*source_scale
        rect=[left,frame_top,left+frame_width,frame_top+frame_height]
        padding=(1.5+STROKE/2)/source_scale
        from math import floor,ceil
        safe=[floor(anchor[0]-padding),floor(anchor[1]-padding),
              ceil(anchor[0]+frame_width/source_scale+padding),
              ceil(anchor[1]+frame_height/source_scale+padding)]
        cleared=source.copy()
        ml,mt,mr,mb=mask
        ImageDraw.Draw(cleared).rectangle((ml,mt,mr-1,mb-1),fill=255)
        if not _contains(viewport,safe) or cleared.crop(safe).getextrema()!=(255,255):
            raise ValueError("raster-legend-reuse-capacity: plot anchor needs 1.5 pt clear ink buffer")
    for label,symbol in zip(texts,assets):
        label["x"]+=left
        label["y"]+=frame_top
        x,y,r,b=symbol["target"]
        symbol["target"]=[x+left,y+frame_top,r+left,b+frame_top]
    # Adjacent pixel strips cover one continuous rectangle and preserve the
    # engine's existing one registered source region per replacement label.
    seams = [mask[1], *( (a["box"][3]+b["box"][1])//2 for a,b in zip(labels,labels[1:])), mask[3]]
    strips = [[mask[0],a,mask[2],b] for a,b in zip(seams,seams[1:])]
    replacements = [{"source_text":row["text"],"source_bbox":strip,"target_text_id":row["id"],
                     **({"target_text":label["text"],"change_reason":"期刊图例文字规范"}
                        if label["text"]!=row["text"] else {})}
                    for row,label,strip in zip(labels,texts,strips)]
    if any(_overlap(mask,box) for box in body["masks"]):
        raise ValueError("raster-legend-reuse-mask-label-overlap")
    body["approved_empty_regions"] = [*body["masks"],mask]
    body["masks"].extend(strips)
    body["text_replacements"].extend(replacements)
    spec["texts"].extend(texts)
    spec["assets"].extend(assets)
    spec["nodes"] = [{"id":"reletter-legend-frame","rect":rect,"width":None,"fill":1}]
    spec["raster_legend_reuse"] = {"gapPt":gap,"frame":rect,"mask":mask,"strips":strips,
                                 "safePixels":safe,"placement":"above-horizontal" if above else "inside-vertical","protected":registration["protected"],
                                 "textIds":[row["id"] for row in labels]}
    return spec


def audit_legend_layer(page, report: dict, spec: dict, root: Path | None = None) -> dict:
    import pymupdf
    from journal_pdf.journal_rules import load_rules

    proof = spec["raster_legend_reuse"]
    assets = spec["assets"]
    images = page.get_image_info(xrefs=True)
    if len(images)!=4 or len(assets)!=4 or any(not img["xref"] for img in images):
        raise ValueError("raster-legend-reuse-image-binding")
    body = images[0]["bbox"]
    target = assets[0]["target"]
    dx,dy = body[0]-target[0],body[1]-target[1]
    translated = lambda box: [box[0]+dx,box[1]+dy,box[2]+dx,box[3]+dy]
    def equal(a,b):
        return all(abs(x-y)<=.015 for x,y in zip(a,b))

    mask = proof["mask"]
    strips = proof["strips"]
    if (not all(strip in assets[0]["masks"] for strip in strips) or len(strips)!=3 or strips[0][1]!=mask[1] or strips[-1][3]!=mask[3]
            or any(strip[0]!=mask[0] or strip[2]!=mask[2] for strip in strips)
            or any(a[3]!=b[1] for a,b in zip(strips,strips[1:]))
            or any(_overlap(proof["mask"], box) for box in proof["protected"])
            or any(asset.get("masks") for asset in assets[1:])):
        raise ValueError("raster-legend-reuse-mask-proof")
    for image, asset in zip(images,assets):
        if not equal(image["bbox"],translated(asset["target"])):
            raise ValueError("raster-legend-reuse-image-placement")
        if root is not None:
            expected = _source_image(root/asset["path"]).crop(asset["clip"])
            for l,t,r,b in asset.get("masks",[]):
                ImageDraw.Draw(expected).rectangle((l,t,r-1,b-1),fill=255)
            actual = pymupdf.Pixmap(page.parent,image["xref"])
            if actual.n!=1 or (actual.width,actual.height)!=expected.size or actual.samples!=expected.tobytes():
                raise ValueError(f"raster-legend-reuse-pixels-changed:{asset['id']}")
    from math import floor,ceil
    base = pymupdf.Pixmap(page.parent,images[0]["xref"])
    scale=(target[2]-target[0])/base.width
    padding=1.75/scale
    frame=proof["frame"]
    expected_safe=[floor((frame[0]-target[0])/scale-padding+1e-7),
                   floor((frame[1]-target[1])/scale-padding+1e-7),
                   ceil((frame[2]-target[0])/scale+padding-1e-7),
                   ceil((frame[3]-target[1])/scale+padding-1e-7)]
    safe=proof["safePixels"]
    above=proof["placement"]=="above-horizontal"
    if above:
        if safe is not None or proof["frame"][3]+3-.015>target[1]:
            raise ValueError("raster-legend-reuse-above-clearance")
    elif (safe!=expected_safe or base.n!=1
          or not _contains([0,0,base.width,base.height],safe)
          or Image.frombytes("L",(base.width,base.height),base.samples).crop(safe).getextrema()!=(255,255)):
        raise ValueError("raster-legend-reuse-output-unsafe")
    for symbol in assets[1:]:
        l,t,r,b=symbol["target"]
        x0,y0,x1,y1=symbol["clip"]
        if abs((r-l)/(x1-x0)-scale)>1e-6 or abs((b-t)/(y1-y0)-scale)>1e-6:
            raise ValueError("raster-legend-reuse-swatch-scale")
    strokes = page.get_drawings()
    if (len(strokes)!=1
            or not equal(strokes[0]["rect"],translated(proof["frame"]))
            or strokes[0]["type"]!="f" or strokes[0].get("fill")!=(1.,1.,1.)
            or strokes[0].get("fill_opacity")!=1):
        raise ValueError("raster-legend-reuse-frame-stroke")
    ink = {row["id"]:row["ink_bounds"] for row in report["layout"]["texts"]}
    rows = [ink[ident] for ident in proof["textIds"]]
    gaps = ([assets[i+2]["target"][0]-rows[i][2] for i in range(len(rows)-1)] if above
            else [b[1]-a[3] for a,b in zip(rows,rows[1:])])
    required = load_rules()["normative"]["multiline_ink_gap_pt"]
    if (len(rows)!=3 or proof["gapPt"]!=required
            or any(g<required-.015 if above else abs(g-required)>.015 for g in gaps)
            or any(not _contains(proof["frame"], row) for row in rows)
            or any(not _contains(proof["frame"], asset["target"]) for asset in assets[1:])):
        raise ValueError("raster-legend-reuse-ink-gap")
    return {"swatches":3,"legendInkGapsPt":[round(g,5) for g in gaps],"symbolPtPerPx":scale,
            "frameStrokePt":0.0,"legendClearancePt":1.5,"pixelEquality":root is not None}
