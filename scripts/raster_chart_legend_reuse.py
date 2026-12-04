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


def compile_legend_reuse(registration: dict, root: Path, registry) -> dict:
    from journal_pdf.editorial import EXPORT_PAD, PAD_X, PAD_Y, STROKE, display_content
    from journal_pdf.journal_rules import load_rules
    from raster_chart_reletter import text_box

    bound, source, mask, symbols, labels = _legend_source(registration, root)
    rules = load_rules()["normative"]
    gap = rules["multiline_ink_gap_pt"]
    target = rules["simple_chart_mm"]
    maximum = rules["single_column_mm"]
    width = target*72/25.4 - 2*EXPORT_PAD - 1
    texts, assets = [], []
    row_bottom = 2 + PAD_Y
    symbol_width = 12
    label_x = PAD_X + symbol_width + gap
    for row in labels:
        ident = row["id"]
        label = {"id":ident,"role":"legend-label","text":display_content(row.get("display",row["text"]),"legend-label"),
                 "x":0,"y":0,"align":"left","rotation":0}
        ink = text_box(label, registry)
        label.update(x=label_x-ink[0],y=row_bottom-ink[1])
        placed = text_box(label,registry)
        clip = symbols[ident]
        scale = min(symbol_width/(clip[2]-clip[0]),(placed[3]-placed[1])/(clip[3]-clip[1]))
        sw, sh = (clip[2]-clip[0])*scale, (clip[3]-clip[1])*scale
        x = PAD_X+(symbol_width-sw)/2
        y = (placed[1]+placed[3]-sh)/2
        texts.append(label)
        assets.append({"id":"swatch-"+ident,"role":"legend-swatch","source_kind":"raster",
                       "path":bound["path"],"clip":clip,"target":[x,y,x+sw,y+sh],"gray":True})
        row_bottom = placed[3]+gap
    frame_right = max(text_box(item,registry)[2] for item in texts) + PAD_X
    frame_bottom = row_bottom-gap+PAD_Y
    if frame_right+2 > width:
        raise ValueError("raster-legend-reuse-frame-too-wide")
    offset = width-frame_right-2
    for label in texts:
        label["x"] += offset
    for symbol in assets:
        x0,y0,x1,y1 = symbol["target"]
        symbol["target"] = [x0+offset,y0,x1+offset,y1]
    top = frame_bottom+gap
    height = top + source.height*(width-4)/source.width
    # Adjacent pixel strips cover one continuous rectangle and preserve the
    # engine's existing one registered source region per replacement label.
    seams = [mask[1], *( (a["box"][3]+b["box"][1])//2 for a,b in zip(labels,labels[1:])), mask[3]]
    strips = [[mask[0],a,mask[2],b] for a,b in zip(seams,seams[1:])]
    replacements = [{"source_text":row["text"],"source_bbox":strip,"target_text_id":row["id"],
                     **({"target_text":label["text"],"change_reason":"期刊图例文字规范"}
                        if label["text"]!=row["text"] else {})}
                    for row,label,strip in zip(labels,texts,strips)]
    body = {"id":"body","source_kind":"raster","path":bound["path"],"clip":[0,0,*source.size],
            "target":[2,top,width-2,height],"masks":strips,"approved_empty_regions":[mask],"text_replacements":replacements,"gray":True}
    rect = [offset,2,width-2,frame_bottom]
    return {"version":1,"id":registration["id"],"author":registration["author"],"kind":"scene",
            "sources":[bound],"width_pt":width,"height_pt":height+2,
            "policy":{"column":"single","design_font_size_pt":8,"strict_route":"chart-60mm-8pt",
                      "targetWidthMm":target,"maxWidthMm":maximum},
            "texts":texts,"assets":[body,*assets],
            "nodes":[{"id":"reletter-legend-frame","rect":rect,"width":STROKE,"fill":1}],
            "raster_legend_reuse":{"gapPt":gap,"frame":rect,"mask":mask,
                                  "protected":registration["protected"],"textIds":[row["id"] for row in labels]}}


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
    strips = assets[0].get("masks",[])
    if (len(strips)!=3 or strips[0][1]!=mask[1] or strips[-1][3]!=mask[3]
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
    strokes = page.get_drawings()
    if (len(strokes)!=1 or _overlap(proof["frame"],target)
            or not equal(strokes[0]["rect"],translated(proof["frame"]))
            or abs(strokes[0]["width"]-.5)>.005 or strokes[0].get("fill")!=(1.,1.,1.)
            or strokes[0].get("fill_opacity")!=1):
        raise ValueError("raster-legend-reuse-frame-stroke")
    ink = {row["id"]:row["ink_bounds"] for row in report["layout"]["texts"]}
    rows = [ink[ident] for ident in proof["textIds"]]
    gaps = [b[1]-a[3] for a,b in zip(rows,rows[1:])]
    required = load_rules()["normative"]["multiline_ink_gap_pt"]
    if (len(rows)!=3 or len(ink)!=3 or proof["gapPt"]!=required
            or any(abs(g-required)>.015 for g in gaps)
            or any(not _contains(proof["frame"], row) for row in rows)
            or any(not _contains(proof["frame"], asset["target"]) for asset in assets[1:])):
        raise ValueError("raster-legend-reuse-ink-gap")
    return {"swatches":3,"legendInkGapsPt":[round(g,5) for g in gaps],
            "frameStrokePt":strokes[0]["width"],"pixelEquality":root is not None}
