"""Redraw frames around a proven native PDF flowchart skeleton."""
from __future__ import annotations

import math
import re

import pymupdf as fitz

from .assets import Asset
from .common import FigureError, contains, digest_file, digest_json, resolve_source
from .editorial import PAD_X, PAD_Y, STROKE
from .font_review import ABSOLUTE_INK_GAP, multiline_ink_gap
from .ingest_native import pdf_pages
from .scene import Scene
from .source_icons import path_record


def _gray(color):
    if not color or len(color) not in (1, 3) or max(color)-min(color) > .005:
        raise FigureError("skeleton-source-paint", "保骨架仅接受已确认中性灰度的源图元")
    return color[0]


def _paint(row, page, scale, origin):
    """Write PDF path commands directly to preserve the source Bezier segments."""
    def xy(point):
        return ((point.x-origin[0])*scale+1, page.rect.height-((point.y-origin[1])*scale+1))

    def operands(values, op):
        return " ".join(format(v, ".8f") for v in values)+" "+op

    color,fill=row["color"],row["fill"]
    stroke=row["type"] in ("s","fs")
    filled=row["type"] in ("f","fs")
    if not (stroke or filled) or any(row.get(key) not in (None,1) for key in ("fill_opacity","stroke_opacity")):
        raise FigureError("skeleton-source-paint", "暂不支持透明或未知绘制方式")
    commands=["q"]
    if stroke:
        caps=set(row["lineCap"])
        join=row["lineJoin"]
        if len(caps)!=1 or join not in (0,1,2):
            raise FigureError("skeleton-source-paint", "描边端帽或连接样式无法安全重放")
        commands.extend([operands((_gray(color),),"G"),operands((0 if row["width"]==0 else STROKE,),"w"),
                         f"{next(iter(caps))} J",f"{int(join)} j"])
        dash=re.fullmatch(r"\[([0-9.\s]*)\]\s+([0-9.]+)",row["dashes"])
        if not dash:
            raise FigureError("skeleton-source-paint", "找不到可验证的原线型")
        lengths=" ".join(format(float(v)*scale,".8f") for v in dash[1].split())
        commands.append(f"[{lengths}] {float(dash[2])*scale:.8f} d")
    if filled:
        commands.append(operands((_gray(fill),),"g"))
    last=None
    for kind,*data in row["items"]:
        if kind=="re":
            rect,direction=data
            x0,y0=xy(rect.tl)
            x1,y1=xy(rect.br)
            if direction==1:
                y0,y1=y1,y0
            commands.append(operands((x0,y0,x1-x0,y1-y0),"re"))
            last=None
        elif kind in ("l","c"):
            if last!=data[0]:
                commands.append(operands(xy(data[0]),"m"))
            commands.append(operands([v for point in data[1:] for v in xy(point)],kind))
            last=data[-1]
        else:
            raise FigureError("skeleton-source-path", "路径含未支持的原始操作", operation=kind)
    if row["closePath"]:
        commands.append("h")
    commands.extend([("B" if stroke else "f")+("*" if row["even_odd"] else "") if filled else "S","Q"])
    return "\n".join(commands)


def _records(rows):
    """Path signatures modulo a single global translation, including curves."""
    paths=[path_record(row) for row in rows]
    if not paths:
        return []
    ox,oy=paths[0].coordinates[:2]
    return [{"tokens":list(row.tokens),"kind":paint["type"],
             "coordinates":[v-(ox if i%2==0 else oy) for i,v in enumerate(row.coordinates)]}
            for row,paint in zip(paths,rows)]


def verify_paths(page, evidence, *, stroke_tolerance=.005):
    seen=page.get_drawings()
    expected=evidence["paths"]
    actual=_records(seen)
    if len(actual)!=len(expected) or any(
        a["tokens"]!=b["tokens"] or a["kind"]!=b["kind"] or len(a["coordinates"])!=len(b["coordinates"])
        or any(abs(x-y)>.005 for x,y in zip(a["coordinates"],b["coordinates"]))
        for a,b in zip(actual,expected)
    ):
        raise ValueError("skeleton-path-geometry: missing, extra or displaced native paths")
    exceptions={row["index"]:row["reason"] for row in evidence["stroke_exceptions"]}
    bad=[]
    checked=0
    for i,row in enumerate(seen):
        if row["type"]=="f" and exceptions.get(i)=="fill-only":
            continue
        if row["type"] in ("s","fs") and row["width"]==0 and exceptions.get(i)=="source-hairline":
            continue
        checked+=1
        if row["type"] not in ("s","fs") or i in exceptions or abs(row["width"]-STROKE)>stroke_tolerance+1e-9:
            bad.append({"index":i,"widthPt":row["width"],"type":row["type"]})
    if bad or any(type(i) is not int or not 0<=i<len(seen) for i in exceptions):
        raise ValueError(f"skeleton-stroke-width: {bad}")
    return {"strokesChecked":checked,"targetPt":STROKE,"tolerancePt":stroke_tolerance,
            "strokeExceptions":evidence["stroke_exceptions"],"geometryPaths":len(seen)}


def _source(spec,root):
    receipt=spec["native_skeleton"]
    path=resolve_source(root,receipt["path"])
    source_hash=next((ref["sha256"] for ref in spec["sources"] if ref["path"]==receipt["path"]),None)
    if digest_file(path)!=source_hash:
        raise FigureError("skeleton-source-hash","原位骨架须绑定原 PDF 哈希")
    index=receipt["page"]
    page=pdf_pages(path,None,write_preview=False)[index]
    with fitz.open(path) as document:
        pdf=document[index]
        paths=pdf.get_drawings()
        structural=[row for row in pdf.get_drawings(extended=True) if row["type"] in ("clip","group")]
        if (pdf.rotation or pdf.get_image_info() or next(pdf.annots(),None) is not None
            or any(kind not in ("fill-path","stroke-path","fill-text") for kind,_ in pdf.get_bboxlog())
            or any(r["type"]!="group" or r["level"]!=0 or r["opacity"]!=1 or r["knockout"]
                   or r["blendmode"]!="Normal" for r in structural)):
            raise FigureError("skeleton-source-complex-paint","裁切、嵌套透明组、图像或其他特殊绘制须人工复核")
    return path,source_hash,page,paths,len(structural)


def build_skeleton(spec,reg,assets,root,limit,design_size,floor):
    from .label_layout import layout_label

    receipt=spec["native_skeleton"]
    path,source_hash,page,paths,groups=_source(spec,root)
    ids=[obj["id"] for obj in page["objects"] if obj["kind"]=="native-path"]
    nodes,edges=receipt["nodes"],receipt["edges"]
    omitted=set(receipt["page_background_ids"])
    declared=[node["id"] for node in nodes]+[edge[key] for edge in edges for key in ("id","head")]+list(omitted)
    if sorted(ids)!=sorted(declared):
        raise FigureError("skeleton-source-incomplete","每个原生路径都须唯一绑定框、线、箭头或背景")
    indexed={obj["id"]:obj for obj in page["objects"]}
    texts={obj["id"] for obj in page["objects"] if obj["kind"]=="native-text"}
    if sorted(texts)!=sorted(ref for node in nodes for ref in node["text"]):
        raise FigureError("skeleton-source-incomplete","每条原文都须唯一归框")
    active=[(ident,row) for ident,row in zip(ids,paths) if ident not in omitted]
    bounds=fitz.Rect()
    for _,row in active:
        bounds|=row["rect"]
    scale=(limit-2)/bounds.width
    frame_ids={node["id"] for node in nodes}

    def mapped(values, ratio):
        return [(v-(bounds.x0 if i%2==0 else bounds.y0))*ratio+1 for i,v in enumerate(values)]

    def at_size(size, trial_scale):
        scene=Scene(reg,size)
        scene.width,scene.height=bounds.width*trial_scale+2,bounds.height*trial_scale+2
        ownership=[]
        for node in nodes:
            original=indexed[node["id"]]["rect"]
            if node["rect"]!=original:
                raise FigureError("skeleton-frame-binding","文字框与源轮廓不一致")
            region=mapped(original,trial_scale)
            lines=sorted((indexed[ref] for ref in node["text"]),key=lambda item:item["rect"][1])
            if not lines or any(x["direction"]!=[1.,0.] or any(v["flags"]&3 for v in x["runs"]) for x in lines):
                raise FigureError("skeleton-source-text","旋转、斜体、角标或无原文的框须人工绑定")
            text="".join(item["text"].strip() for item in lines)
            left,top,right,bottom=region
            padx=PAD_X*size/8+STROKE/2
            pady=PAD_Y*size/8+STROKE/2
            safe=[left+padx,top+pady,right-padx,bottom-pady]
            if safe[2]<=safe[0] or safe[3]<=safe[1]:
                return None
            limit_width=safe[2]-safe[0]
            from .fonts import position_text
            cx,cy=(left+right)/2,(top+bottom)/2
            def fits(label):
                return contains(safe,position_text(reg.measure(label,size),cx,cy)["bbox"])

            label="\n".join(item["text"].strip() for item in lines)
            if not fits(label):
                try:
                    label=layout_label(reg,text,size,wrap_width_pt=limit_width*8/size)
                except FigureError as error:
                    if error.code!="label_word_too_wide":
                        raise
                    label=text
            if not fits(label):
                # Tall, narrow source frames may split Chinese at a character
                # boundary; Latin and numeric tokens remain indivisible.
                chunks=re.findall(r"[\u3400-\u9fff]|[^\u3400-\u9fff\s]+|\s+",text)
                pieces=[]
                for part in chunks:
                    if not pieces or not fits(pieces[-1]+part):
                        pieces.append(part.lstrip())
                    else:
                        pieces[-1]+=part
                label="\n".join(part.rstrip() for part in pieces if part.strip())
                if not fits(label):
                    return None
            placed=scene.text(node["id"]+":label",label,cx,cy)
            from .editorial import display_content
            if "".join(placed["measurement"]["text"].split())!="".join(display_content(text,"label").split()):
                raise FigureError("skeleton-text-conservation","换行后源文字未守恒")
            ownership.append({"id":placed["id"],"sourceText":text,"framePt":region})
        return scene,ownership

    token=ABSOLUTE_INK_GAP.set(True)
    try:
        # One uniform size for the whole figure. Try the 8 pt design first.
        sizes=[design_size]+[i/20 for i in range(math.ceil(design_size*20)-1,math.ceil(floor*20)-1,-1)]
        found=next((value for size in sizes if (value:=at_size(size,scale)) is not None),None)
        if found is not None:
            # Keep the selected uniform font and shrink only the source
            # viewport until a checked layout stops getting narrower.
            low,high=0.,scale
            best=found
            for _ in range(9):
                trial=(low+high)/2
                candidate=at_size(best[0].size,trial)
                if candidate is None:
                    low=trial
                else:
                    high,best=trial,candidate
            scale,found=high,best
        gap=multiline_ink_gap(design_size)
    finally:
        ABSOLUTE_INK_GAP.reset(token)
    if found is None:
        raise FigureError("skeleton-label-capacity","原框内在允许字号内无法保留原文和净距")
    scene,ownership=found
    width,height=scene.width,scene.height
    key=digest_json(["native-skeleton",source_hash,receipt,scale])
    if key not in assets._cache:
        from .render import draw_node

        with fitz.open() as document, fitz.open() as frames:
            target=document.new_page(width=width,height=height)
            scratch=frames.new_page(width=width,height=height)
            streams=[]
            for ident,row in active:
                if ident not in frame_ids:
                    streams.append(_paint(row,target,scale,(bounds.x0,bounds.y0)).encode("ascii"))
                    continue
                rect=mapped(row["rect"],scale)
                rounded=any(item[0]=="c" for item in row["items"])
                kind="roundrect" if rounded else "rectangle"
                draft={"kind":kind,"rect":rect,"width":STROKE,"gray":0}
                if row["fill"] is not None:
                    if _gray(row["fill"])!=1:
                        raise FigureError("skeleton-frame-fill","只自动替换白底或空底的框")
                    draft["fill"]=1
                draw_node(scratch,draft)
                streams.append(frames.xref_stream(scratch.get_contents()[-1]))
            content=b"\n".join(streams)
            xref=document.get_new_xref()
            document.update_object(xref,"<<>>")
            document.update_stream(xref,content)
            target.set_contents(xref)
            data=document.tobytes(garbage=4,deflate=True)
        asset=Asset(key,"pdf",str(path),source_hash,[0,0,width,height],data,{"mode":"normalized-native-skeleton"})
        asset.doc=fitz.open(stream=data,filetype="pdf")
        assets._cache[key]=asset
    asset=assets._cache[key]
    prepared_paths=asset.doc[0].get_drawings()
    prepared_records=_records(prepared_paths)
    source_records=_records([row for _,row in active])
    redrawn_frames=[]
    if len(source_records)!=len(prepared_records):
        raise FigureError("skeleton-source-replay","原路径数量未能守恒")
    for index,((ident,row),before,after) in enumerate(zip(active,source_records,prepared_records)):
        if ident in frame_ids:
            actual=prepared_paths[index]
            original_extent=mapped(row["rect"],scale)
            if max(abs(x-y) for x,y in zip(original_extent,actual["rect"]))>.005:
                raise FigureError("skeleton-frame-extent","换框改变了原框位置或边界")
            redrawn_frames.append({"id":ident,"index":index,"rectPt":original_extent,
                                   "type":"roundrect" if any(item[0]=="c" for item in row["items"]) else "rectangle"})
            continue
        if (before["tokens"]!=after["tokens"] or before["kind"]!=after["kind"]
                or len(before["coordinates"])!=len(after["coordinates"])):
            raise FigureError("skeleton-source-replay","连线或箭头绘制操作发生变化")
        # Compare endpoints and control points in the same absolute reference;
        # frame path token order is free to change when replacing the frame.
        left=path_record(row).coordinates
        right=path_record(prepared_paths[index]).coordinates
        if any(abs(x-y)>.005 for x,y in zip(mapped(left,scale),right)):
            raise FigureError("skeleton-source-replay","连线或箭头坐标未等比守恒")

    replacements={item["id"]:item for item in redrawn_frames}
    for edge in edges:
        for node_id,key in ((edge["from"],"tail"),(edge["to"],"tip")):
            frame=replacements[node_id]
            x,y=mapped(edge[key],scale)
            l,t,r,b=frame["rectPt"]
            if frame["type"]=="roundrect":
                straight=[(u,v) for op,*points in prepared_paths[frame["index"]]["items"]
                          if op=="l" for u,v in [points]]
                on_side=any(min(abs(y-u.y),abs(y-v.y))<=.03 and min(u.x,v.x)-.03<=x<=max(u.x,v.x)+.03
                            if u.y==v.y else min(abs(x-u.x),abs(x-v.x))<=.03 and min(u.y,v.y)-.03<=y<=max(u.y,v.y)+.03
                            for u,v in straight)
            else:
                on_side=(min(abs(x-l),abs(x-r))<=.03 and t-.03<=y<=b+.03
                         or min(abs(y-t),abs(y-b))<=.03 and l-.03<=x<=r+.03)
            if not on_side:
                raise FigureError("skeleton-frame-port","标准框的接点不能确定，保留人工复核",edge=edge["id"],node=node_id)
    evidence={"sourcePath":receipt["path"],"sourcePage":receipt["page"],"sourceSha256":source_hash,
              "scale":scale,"nodes":len(nodes),"edges":edges,"orthogonalStages":receipt["orthogonal_stages"],
              "sourcePresentationGroups":groups,"pageBackgroundsOmitted":sorted(omitted),
              "paths":prepared_records,"redrawnFrames":redrawn_frames,"textOwnership":ownership,
              "stroke_exceptions":[{"index":i,"sourceId":ident,"reason":"fill-only" if row["type"]=="f" else "source-hairline"}
                                   for i,(ident,row) in enumerate(active) if ident not in frame_ids and (row["type"]=="f" or row["width"]==0)],
              "multilineInkGapPt":gap,"designFontPt":design_size,"bodyFontPt":scene.size}
    scene.embed("source-skeleton",asset,[0,0,width,height],role="native-skeleton")
    scene.layout_evidence["native_skeleton"]=evidence
    return scene
