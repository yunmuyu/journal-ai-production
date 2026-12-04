"""Compile a reviewed raster chart text registration into a Direct PDF scene."""
from pathlib import Path

from PIL import Image

from prepare_route_specs import checked


def text_box(item, registry):
    from journal_pdf.fonts import position_text
    from journal_pdf.font_review import audit_multiline_spacing

    measured = registry.measure(item["text"], 8, role=item["role"])
    audit_multiline_spacing(item["id"], measured)
    rotation = item["rotation"]
    return position_text(measured, item["x"], item["y"], item["align"], rotation,
                         rotated_ink=registry.rotated_ink_bounds(measured, rotation)
                         if rotation % 90 else None)["bbox"]


def place_axes(texts, groups, registry, mode, bitmap, target):
    from journal_pdf.common import FigureError
    from journal_pdf.editorial import LABEL_CLEARANCE, TICK_CLEARANCE
    from journal_pdf.label_fit import plan
    from journal_pdf.legend_collision import boxes_overlap

    def bbox(item):
        return text_box(item, registry)

    items = {item["id"]: item for item in texts}
    horizontal = sorted((items[key] for key in groups["x"]), key=lambda item: item["x"])
    vertical_boxes = [bbox(items[key]) for key in groups["y"]]
    if len({item["y"] for item in horizontal}) != 1 or any(len(item["text"].splitlines()) != 1 for item in horizontal):
        raise ValueError("raster-chart-staggered-ticks: align all x tick anchors on one row")
    space = next(g["advance"] for g in registry.measure("1 000",8,role="axis-tick")["glyphs"] if g["ch"]==" ")
    top = min(bbox(item)[1] for item in horizontal)
    if mode=="wrap" and not any(item["role"]=="axis-category" for item in horizontal):
        raise ValueError("raster-chart-tick-collision: only category labels can wrap")
    boxes = []
    for index,item in enumerate(horizontal):
        item["rotation"] = 45 if mode=="tilt" else 0
        if mode=="tilt":
            item["align"]="right"
        if mode=="wrap" and item["role"]=="axis-category":
            distances = [abs(other["x"]-item["x"]) for other in horizontal[max(0,index-1):index+2] if other is not item]
            if distances:
                def measure_label(text, size):
                    return registry.measure(text, size, role="axis-category")
                try:
                    fitted=plan(item["text"],width_pt=min(distances),
                                measure=measure_label,size=8,max_lines=2)
                except FigureError as error:
                    if error.code!="label_does_not_fit":
                        raise
                    raise ValueError("raster-chart-tick-collision: category does not fit in two lines") from error
                item["text"]="\n".join(fitted["lines"])
        # Align first-row top ink, using the same measured offset as fit.anchor=top.
        item["y"] += top-bbox(item)[1]
        boxes.append(bbox(item))
    for index,(left,right) in enumerate(zip(boxes,boxes[1:])):
        numeric=any(item["role"]=="axis-tick" for item in horizontal[index:index+2])
        if right[0]-left[2] <= (space if mode!="tilt" and numeric else 2 if mode!="tilt" else 0):
            raise ValueError("raster-chart-tick-collision: adjacent x labels touch")
    for step in range(int(2*LABEL_CLEARANCE)+1):
        shifted=[[l,t+step/2,r,b+step/2] for l,t,r,b in boxes]
        if not any(boxes_overlap(a,b) for a in shifted for b in vertical_boxes) and not any(
                overlaps_protected(box,bitmap,target,TICK_CLEARANCE) for box in shifted):
            for item in horizontal:
                item["y"]+=step/2
            boxes=shifted
            break
    else:
        raise ValueError("raster-chart-tick-collision: horizontal labels cannot clear lower-left ticks or baseline")
    items["xt"]["y"] += max(box[3] for box in boxes)+LABEL_CLEARANCE-bbox(items["xt"])[1]
    items["yt"]["x"] += min(box[0] for box in vertical_boxes)-LABEL_CLEARANCE-bbox(items["yt"])[2]
    checks = [{"title_id":ident,"tick_ids":groups[axis],"side":side,"gap_pt":LABEL_CLEARANCE}
              for ident, axis, side in (("xt","x","bottom"),("yt","y","left"))]
    return checks


def protected_ink(gray, regions):
    """Retain every nonwhite pixel in the registered graph regions."""
    mask=Image.new("L",gray.size)
    for box in regions:
        mask.paste(gray.crop(box).point(lambda pixel: 255 if pixel < 255 else 0),tuple(box))
    return mask


def overlaps_protected(box, bitmap, target, gap):
    from math import floor, ceil
    left,top,right,bottom=target
    sx=bitmap.width/(right-left)
    sy=bitmap.height/(bottom-top)
    window=(floor((box[0]-gap-left)*sx),floor((box[1]-gap-top)*sy),
            ceil((box[2]+gap-left)*sx),ceil((box[3]+gap-top)*sy))
    l,t,r,b=window
    clipped=(max(0,l),max(0,t),min(bitmap.width,r),min(bitmap.height,b))
    return clipped[0]<clipped[2] and clipped[1]<clipped[3] and bool(bitmap.crop(clipped).getbbox())


def place_plot_labels(texts,registry,bitmap,target):
    from journal_pdf.editorial import LABEL_CLEARANCE
    from journal_pdf.legend_collision import boxes_overlap

    for item in texts:
        if item["role"] not in ("numeric-value","annotation"):
            continue
        origin=item["y"]
        others=[text_box(other,registry) for other in texts if other is not item]
        # Keep the original x anchor and move upward only, in half-point steps.
        # Stop at 3 line gaps from the original anchor to avoid ambiguous ownership.
        for step in range(int(6*LABEL_CLEARANCE)+1):
            item["y"]=origin-step/2
            box=text_box(item,registry)
            if box[1]>=0 and not overlaps_protected(box,bitmap,target,LABEL_CLEARANCE) and not any(
                    boxes_overlap(box,other,1) for other in others):
                break
        else:
            raise ValueError(f"raster-chart-label-clearance: {item['id']} cannot clear protected ink")


def compile_registration(registration: dict, root: Path, registry) -> dict:
    if registry is None:
        raise ValueError("raster-chart-font-profile-required: measure all axis text before export")
    legend_reuse = registration.get("legend_reuse")
    from journal_pdf.editorial import EXPORT_PAD
    from journal_pdf.journal_rules import load_rules

    rules=load_rules()["normative"]
    source=registration["source"]
    binding=checked(root/source["path"],source["sha256"],root)
    with Image.open(root/binding["path"]) as image:
        source_width=image.width
    left,top,original_scale=registration["placement"]
    tiers=[rules["simple_chart_mm"],rules["single_column_mm"]]
    above = bool(legend_reuse and legend_reuse.get("placement")=="above-horizontal")
    if above:
        tiers=tiers[:1]
    failures=[]
    for tier in tiers:
        available=tier*72/25.4-2*EXPORT_PAD-.5
        max_scale=(available-left-3)/source_width
        if max_scale<=0:
            continue
        for mode in (("tilt",) if above else ("horizontal",) if legend_reuse else ("horizontal","wrap","tilt")):
            for scale in dict.fromkeys((min(original_scale,max_scale),max_scale)):
                trial=dict(registration,placement=[left,top,scale])
                try:
                    axis_trial = dict(trial,labels=[row for row in trial["labels"] if row["role"]!="legend-label"]) if legend_reuse else trial
                    spec=_compile_registration(axis_trial,root,registry,mode=mode)
                    if legend_reuse:
                        from raster_chart_legend_reuse import add_legend_reuse
                        spec = add_legend_reuse(spec,trial,root,registry)
                except ValueError as error:
                    if not str(error).startswith(("raster-chart-tick-collision:", "raster-chart-label-clearance:", "raster-legend-reuse-capacity:")):
                        raise
                    failures.append(str(error))
                    continue
                if spec["width_pt"]<=available+1e-7:
                    spec["policy"].update(strict_route="chart-60mm-8pt",targetWidthMm=tiers[0],maxWidthMm=tiers[-1])
                    spec["raster_chart_protection"]={"regions":registration["protected"],
                                                      "plot_label_ids":[item["id"] for item in spec["texts"]
                                                                        if item["role"] in ("numeric-value","annotation")]}
                    return spec
    raise ValueError("raster-chart-layout-blocked: "+("; ".join(dict.fromkeys(failures)) or "width exceeds 80 mm"))


def _compile_registration(registration: dict, root: Path, registry, *, mode="horizontal") -> dict:
    from journal_pdf.editorial import display_content
    from journal_pdf.legend_collision import boxes_overlap
    source = registration["source"]
    ref = checked(root/source["path"],source["sha256"],root)
    with Image.open(root/ref["path"]) as image:
        width,height=image.size
        gray=image.convert("RGB").convert("L") if registry else None
    clip=[0,0,width,height]
    protected=registration["protected"]
    if not protected:
        raise ValueError("raster-chart-protection-required")
    for box in [*protected,*(row["box"] for row in registration["labels"])]:
        if len(box)!=4 or any(type(x) is not int for x in box) or not (
                0<=box[0]<box[2]<=width and 0<=box[1]<box[3]<=height):
            raise ValueError("raster-chart-region-invalid")
    x0,y0,scale=registration["placement"]
    texts,replacements,masks=[],[],[]
    groups={"x":[],"y":[]}
    for row in registration["labels"]:
        mask=row["box"]
        if any(boxes_overlap(mask,box) for box in [*protected,*masks]):
            raise ValueError(f"raster-chart-mask-protected-overlap:{row['id']}")
        x,y=row["anchor"]
        style={"align":row.get("align","center"),"rotation":row.get("rotation",0),"role":row["role"]}
        text=display_content(row.get("display",row["text"]),row["role"])
        texts.append({"id":row["id"],"text":text,"x":x0+x*scale,"y":y0+y*scale,**style})
        replacement={"source_text":row["text"],"source_bbox":mask,"target_text_id":row["id"]}
        if text!=row["text"]:
            replacement.update(target_text=text,change_reason="期刊数字或单位格式")
        replacements.append(replacement)
        masks.append(mask)
        if row.get("axis") in groups:
            groups[row["axis"]].append(row["id"])
    if not all(groups.values()):
        raise ValueError("raster-chart-ticks-required")
    checks,bounds=[],[]
    if registry:
        mapped=[x0,y0,x0+width*scale,y0+height*scale]
        space=protected_ink(gray,protected)
        checks=place_axes(texts,groups,registry,mode,space,mapped)
        place_plot_labels(texts,registry,space,mapped)
        bounds=[text_box(item,registry) for item in texts]

    numeric_ticks={item["id"] for item in texts if item["role"]=="axis-tick"}
    return {"version":1,"id":registration["id"],"author":registration["author"],"kind":"scene",
            "sources":[ref],"width_pt":max([x0+width*scale,*[box[2] for box in bounds]])+3,
            "axis_label_gap_checks":checks,
            "height_pt":max(y0+height*scale,*[t["y"] for t in texts],*[box[3] for box in bounds])+8,
            "policy":{"column":"single","design_font_size_pt":8},
            "axis_tick_groups":[{"id":axis,"text_ids":numeric_ids} for axis,ids in groups.items()
                                if (numeric_ids:=[ident for ident in ids if ident in numeric_ticks])],
            "texts":texts,"assets":[{"id":"body","source_kind":"raster","path":ref["path"],
                "clip":clip,"target":[x0,y0,x0+width*scale,y0+height*scale],
                "masks":masks,"approved_empty_regions":masks,"text_replacements":replacements,"gray":True}]}


def audit_bitmap_layer(pdf: Path, registration: dict, root: Path) -> dict:
    """Compare the saved image streams over lossless source and white-mask pixels."""
    import pymupdf
    from PIL import ImageChops, ImageDraw
    import json

    if "legend_reuse" in registration:
        from raster_chart_legend_reuse import audit_legend_layer, _legend_source

        bound, _, mask, symbols, labels = _legend_source(registration, root)
        spec = json.loads(pdf.with_name("figure.spec.json").read_text(encoding="utf8"))
        report = json.loads(pdf.with_name("report.json").read_text(encoding="utf8"))
        if (spec["sources"] != [bound] or spec["raster_legend_reuse"]["mask"] != mask
                or spec["raster_legend_reuse"]["protected"] != registration["protected"]
                or [a["clip"] for a in spec["assets"][1:]] != [symbols[row["id"]] for row in labels]):
            raise ValueError("raster-legend-reuse-registration-mismatch")
        with pymupdf.open(pdf) as document:
            return audit_legend_layer(document[0], report, spec, root) | audit_plot_clearance(document[0],report,spec)

    spec = _compile_registration(registration,root,None)
    asset = spec["assets"][0]
    with Image.open(root/asset["path"]) as original:
        expected = original.convert("RGB").convert("L")
    draw = ImageDraw.Draw(expected)
    for l,t,r,b in asset["masks"]:
        draw.rectangle((l,t,r-1,b-1),fill=255)
    with pymupdf.open(pdf) as document:
        images = document[0].get_image_info(xrefs=True)
        if len(images)!=1 or not images[0]["xref"]:
            raise ValueError("raster-chart-output-image-binding")
        pixmap = pymupdf.Pixmap(document,images[0]["xref"])
        saved = Image.frombytes("L",(pixmap.width,pixmap.height),pixmap.samples)
    if expected.size!=saved.size or ImageChops.difference(expected,saved).getbbox():
        raise ValueError("raster-chart-output-pixels-changed")
    report=json.loads(pdf.with_name("report.json").read_text(encoding="utf8"))
    rendered_spec=json.loads(pdf.with_name("figure.spec.json").read_text(encoding="utf8"))
    if rendered_spec.get("raster_chart_protection"):
        with pymupdf.open(pdf) as document:
            clearance=audit_plot_clearance(document[0],report,rendered_spec)
    else:
        clearance={}
    return {"pixelEquality":True,"checkedMasks":len(asset["masks"]),
            "protectedRegions":len(registration["protected"]),**clearance}


def audit_plot_clearance(page,report,spec):
    """Verify the saved PDF's protected-image placement and audited glyph positions."""
    import pymupdf
    from journal_pdf.editorial import LABEL_CLEARANCE

    texts_by_id={item["id"]: item for item in report["layout"]["texts"]}
    checks=spec.get("axis_label_gap_checks",[])
    if ({check.get("side") for check in checks}!={"left","bottom"} or len(checks)!=2
            or not report.get("pdf_audit",{}).get("text_multiset_exact")
            or any(texts_by_id.get(check.get("title_id"),{}).get("role")!="axis-title"
                   or not check.get("tick_ids")
                   or any(texts_by_id.get(ident,{}).get("role") not in ("axis-tick","axis-category")
                          for ident in check["tick_ids"]) for check in checks)):
        raise ValueError("raster-chart-axis-vector-text-missing")
    proof=spec["raster_chart_protection"]
    images=page.get_image_info(xrefs=True)
    if len(images)!=(4 if "raster_legend_reuse" in spec else 1) or not images[0]["xref"] or not report.get("pdf_audit",{}).get("text_font_styles",{}).get("ok"):
        raise ValueError("raster-chart-clearance-evidence: verified image and glyph positions required")
    pixmap=pymupdf.Pixmap(page.parent,images[0]["xref"])
    if pixmap.n!=1:
        raise ValueError("raster-chart-clearance-evidence: expected one grayscale image")
    regions=proof["regions"]
    if not regions or any(len(box)!=4 or any(type(v) is not int for v in box)
                          or not (0<=box[0]<box[2]<=pixmap.width and 0<=box[1]<box[3]<=pixmap.height)
                          for box in regions):
        raise ValueError("raster-chart-clearance-evidence: invalid protected bitmap regions")
    protected=protected_ink(Image.frombytes("L",(pixmap.width,pixmap.height),pixmap.samples),regions)
    target=next(item["target"] for item in spec["assets"] if item["id"]=="body")
    actual=images[0]["bbox"]
    dx,dy=actual[0]-target[0],actual[1]-target[1]
    if abs(actual[2]-target[2]-dx)>.01 or abs(actual[3]-target[3]-dy)>.01:
        raise ValueError("raster-chart-clearance-evidence: bitmap changed scale after layout")
    plot_ids=set(proof["plot_label_ids"])
    entries={item["id"]:item for item in report["layout"]["texts"]}
    if plot_ids != {item["id"] for item in entries.values() if item.get("role") in ("numeric-value","annotation")}:
        raise ValueError("raster-chart-clearance-evidence: missing plot labels")
    for ident in plot_ids:
        left,top,right,bottom=entries[ident]["ink_bounds"]
        if overlaps_protected([left+dx,top+dy,right+dx,bottom+dy],protected,actual,LABEL_CLEARANCE-.01):
            raise ValueError(f"raster-chart-output-label-clearance:{ident}")
    return {"plotLabelsChecked":len(plot_ids),"plotLabelGapPt":LABEL_CLEARANCE}



if __name__ == "__main__":
    import argparse
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("registration",type=Path)
    parser.add_argument("source_root",type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--spec",type=Path)
    mode.add_argument("--audit-pdf",type=Path)
    parser.add_argument("--profile",type=Path)
    args=parser.parse_args()
    registration=json.loads(args.registration.read_text(encoding="utf-8-sig"))
    if args.spec:
        if not args.profile:
            parser.error("--spec requires --profile")
        from journal_pdf.fonts import FontRegistry
        spec = compile_registration(registration,args.source_root.resolve(),FontRegistry(args.profile))
        with args.spec.open("x",encoding="utf-8") as stream:
            json.dump(spec,stream,
                      ensure_ascii=False,indent=2)
    else:
        print(json.dumps(audit_bitmap_layer(args.audit_pdf,registration,args.source_root.resolve())))
