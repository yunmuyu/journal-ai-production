"""Compile a reviewed raster chart text registration into a Direct PDF scene."""
from pathlib import Path

from PIL import Image

from prepare_route_specs import checked


def compile_registration(registration: dict, root: Path) -> dict:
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
    return {"version":1,"id":registration["id"],"author":registration["author"],"kind":"scene",
            "sources":[ref],"width_pt":x0+width*scale+3,
            "height_pt":max(y0+height*scale,max(t["y"] for t in texts))+8,
            "policy":{"column":"single","design_font_size_pt":8},
            "axis_tick_groups":[{"id":axis,"text_ids":ids} for axis,ids in groups.items()],
            "texts":texts,"assets":[{"id":"body","source_kind":"raster","path":ref["path"],
                "clip":clip,"target":[x0,y0,x0+width*scale,y0+height*scale],
                "masks":masks,"approved_empty_regions":masks,"text_replacements":replacements,"gray":True}]}


def audit_bitmap_layer(pdf: Path, registration: dict, root: Path) -> dict:
    """Compare the saved image streams over lossless source and white-mask pixels."""
    import pymupdf
    from PIL import ImageChops, ImageDraw

    spec = compile_registration(registration,root)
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
    args=parser.parse_args()
    registration=json.loads(args.registration.read_text(encoding="utf-8-sig"))
    if args.spec:
        with args.spec.open("x",encoding="utf-8") as stream:
            json.dump(compile_registration(registration,args.source_root.resolve()),stream,
                      ensure_ascii=False,indent=2)
    else:
        print(json.dumps(audit_bitmap_layer(args.audit_pdf,registration,args.source_root.resolve())))
