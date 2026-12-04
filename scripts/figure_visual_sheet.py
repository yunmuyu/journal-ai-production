"""Create a local, labelled side-by-side figure review PNG."""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps


def thumbnail(path: Path, page: int, width: int, height: int) -> Image.Image:
    if path.suffix.lower() == ".pdf":
        import pymupdf

        with pymupdf.open(path) as doc:
            sheet = doc[page]
            scale = min(width/sheet.rect.width, height/sheet.rect.height)
            pixmap = sheet.get_pixmap(matrix=pymupdf.Matrix(scale,scale), colorspace=pymupdf.csRGB)
            return Image.frombytes("RGB",(pixmap.width,pixmap.height),pixmap.samples)
    if page not in (0,-1):
        raise ValueError("visual-source-image-page-invalid")
    with Image.open(path) as opened:
        rgba = ImageOps.exif_transpose(opened).convert("RGBA")
        rgba.thumbnail((width,height),Image.Resampling.LANCZOS)
        white = Image.new("RGBA",rgba.size,"white")
        white.alpha_composite(rgba)
        return white.convert("RGB")


def make_sheet(reference: Path, candidate: Path, output: Path, reference_page: int = -1) -> None:
    if reference.suffix.lower()==".pdf" and reference_page<0:
        import pymupdf

        with pymupdf.open(reference) as doc:
            if len(doc)!=1:
                raise ValueError("visual-reference-pdf-page-required")
    width, height = 780, 760
    panels = [thumbnail(reference,max(reference_page,0),width,height),
              thumbnail(candidate,0,width,height)]
    canvas = Image.new("RGB",(2*width+3*12,max(p.height for p in panels)+58),"#d6d6d6")
    draw = ImageDraw.Draw(canvas)
    for i,(label,panel) in enumerate(zip(("SOURCE / REFERENCE","CANDIDATE"),panels)):
        left=12+i*(width+12)
        draw.text((left,12),label,fill="black")
        draw.rectangle((left,42,left+width-1,canvas.height-13),fill="white")
        canvas.paste(panel,(left+(width-panel.width)//2,42))
    canvas.save(output,format="PNG")


if __name__=="__main__":
    reference,candidate,output,page=sys.argv[1:]
    make_sheet(Path(reference),Path(candidate),Path(output),int(page))
