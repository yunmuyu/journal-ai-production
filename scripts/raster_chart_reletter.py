"""Compile a reviewed raster chart text registration into a Direct PDF scene."""
from pathlib import Path

from PIL import Image

from prepare_route_specs import checked


def place_axes(texts, groups, registry):
    from journal_pdf.editorial import LABEL_CLEARANCE
    from journal_pdf.fonts import position_text
    from journal_pdf.label_fit import plan
    from journal_pdf.legend_collision import boxes_overlap

    def measure(text, size):
        return registry.measure(text, size, role="axis-tick")

    def bbox(item):
        measured = registry.measure(item["text"], 8, role=item["role"])
        rotation = item["rotation"]
        return position_text(measured, item["x"], item["y"], item["align"], rotation,
                             rotated_ink=registry.rotated_ink_bounds(measured, rotation)
                             if rotation % 90 else None)["bbox"]

    items = {item["id"]: item for item in texts}
    horizontal = sorted((items[key] for key in groups["x"]), key=lambda item: item["x"])
    vertical_boxes = [bbox(items[key]) for key in groups["y"]]
    if len({item["y"] for item in horizontal}) != 1 or any(len(item["text"].splitlines()) != 1 for item in horizontal):
        raise ValueError("raster-chart-staggered-ticks: align all x tick anchors on one row")
    space = next(g["advance"] for g in measure("1 000", 8)["glyphs"] if g["ch"] == " ")
    top = min(bbox(item)[1] for item in horizontal)
    for angle in (0, 45, 90):
        boxes = []
        for item in horizontal:
            item["rotation"] = angle
            if angle:
                def measure_label(text, size):
                    return registry.measure(text, size, role=item["role"])

                measured = measure_label(item["text"], 8)
                plan(item["text"], width_pt=measured["width"]+measured["height"],
                     measure=measure_label, size=8, max_lines=1, allow_angles=(angle,), force_angle=True)
            item["y"] += top-bbox(item)[1]
            boxes.append(bbox(item))
        if (all(right[0]-left[2] > (space if not angle else 0)
                for left,right in zip(boxes,boxes[1:]))
                and not any(boxes_overlap(a,b) for a in boxes for b in vertical_boxes)):
            break
    else:
        raise ValueError("raster-chart-tick-collision: horizontal, 45-degree and vertical layouts failed")
    items["xt"]["y"] += max(box[3] for box in boxes)+LABEL_CLEARANCE-bbox(items["xt"])[1]
    items["yt"]["x"] += min(box[0] for box in vertical_boxes)-LABEL_CLEARANCE-bbox(items["yt"])[2]
    checks = [{"title_id":ident,"tick_ids":groups[axis],"side":side,"gap_pt":LABEL_CLEARANCE}
              for ident, axis, side in (("xt","x","bottom"),("yt","y","left"))]
    return checks, [bbox(item) for item in texts]


def compile_registration(registration: dict, root: Path, registry) -> dict:
    if registry is None:
        raise ValueError("raster-chart-font-profile-required: measure all axis text before export")
    return _compile_registration(registration, root, registry)


def _compile_registration(registration: dict, root: Path, registry) -> dict:
    from journal_pdf.editorial import display_content
    from journal_pdf.legend_collision import boxes_overlap
    source = registration["source"]
    ref = checked(root/source["path"],source["sha256"],root)
    with Image.open(root/ref["path"]) as image:
        width,height=image.size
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
    checks, bounds = place_axes(texts, groups, registry) if registry else ([], [])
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
    return {"pixelEquality":True,"checkedMasks":len(asset["masks"]),
            "protectedRegions":len(registration["protected"])}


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
