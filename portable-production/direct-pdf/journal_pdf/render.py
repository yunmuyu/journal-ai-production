from __future__ import annotations
import collections, hashlib, io, math, os, re, tempfile, time
from pathlib import Path
import pymupdf as fitz
from PIL import Image,ImageChops
from . import __version__
from .common import FigureError, atomic_json, digest_file, digest_json, safe_name, resolve_source, PT_PER_MM, contains, finite
from .fonts import draw_text, register_document_font
from .pdf_fonts import finalize_font_descriptors
from .font_descriptors import FontSafetyError, audit_document
from dataclasses import asdict
from .scene import audit_scene, arrow_shaft_trim, block_arrow_vertices, path_arrow_vertices
from .layouts import DIAGRAMS
from .charts import chart
from .editorial import engine_signature,RULESET
from .numeric_audit import missing_numeric_labels


def numeric_values_missing(expected, extracted_text):
    """Match complete numeric values even when PDF extraction joins adjacent labels."""
    if not expected:return {}
    variants=sorted(expected,key=len,reverse=True)
    pattern=re.compile(r'(?<![\d.,+\-])(?:'+'|'.join(re.escape(value) for value in variants)+r')(?![\d.,])')
    actual=collections.Counter(match.group() for line in extracted_text.splitlines() for match in pattern.finditer(line))
    return dict(expected-actual)


def draw_path(page,p):
    pts=[list(v) for v in p['points']]
    if p.get('arrow_style')=='block-outline':
        sh=page.new_shape();sh.draw_polyline(block_arrow_vertices(pts,scale=p.get('arrow_scale',1),both=p.get('both',False)))
        sh.finish(width=p['width'],color=(0,),fill=(1,),closePath=True);sh.commit();return
    heads=[]
    for start in ([False,True] if p['both'] else [False] if p['arrow'] else []):
        heads.append(path_arrow_vertices(p, at_start=start))
    # Same notched-arrow dimensions as the current project contract.
    for idx,nextidx in ([(len(pts)-1,len(pts)-2),(0,1)] if p['both'] else [(len(pts)-1,len(pts)-2)] if p['arrow'] else []):
        tip,prev=pts[idx],pts[nextidx];length=math.dist(tip,prev)
        ux,uy=(tip[0]-prev[0])/length,(tip[1]-prev[1])/length
        pts[idx]=[tip[0]-arrow_shaft_trim(p)*ux,tip[1]-arrow_shaft_trim(p)*uy]
    fill=p.get('fill')
    if fill is not None or p.get('closed') or p.get('gray',0) not in (None,0):
        closed=bool(p.get('closed'))
        poly=pts+([pts[0]] if closed and pts[0]!=pts[-1] else [])
        sh=page.new_shape();sh.draw_polyline(poly)
        stroke=None if p.get('width') in (None,0) else (p.get('gray',0),)
        sh.finish(width=p.get('width') or 0,color=stroke,fill=(fill,) if fill is not None else None,
                  dashes=('['+' '.join(map(str,p['dash']))+'] 0') if p['dash'] else None,closePath=closed,
                  fill_opacity=p.get('opacity',1))
        sh.commit()
        return
    sh=page.new_shape();sh.draw_polyline(pts)
    if p['width'] is None:
        return  # Geometry-only boundary for a separately painted opaque background.
    sh.finish(width=p['width'],color=(0,),dashes=('['+' '.join(map(str,p['dash']))+'] 0') if p['dash'] else None,closePath=False)
    sh.commit()
    for vertices in heads:
        sh=page.new_shape()
        if p.get('arrow_style') == 'triangle-outline':
            sh.draw_polyline([*vertices, vertices[0]])
            sh.finish(width=p['width'], color=(0,), closePath=True, lineJoin=1)
        else:
            sh.draw_polyline(vertices)
            sh.finish(color=None, fill=(0,), closePath=True)
        sh.commit()


def draw_scene_elements(page,scene,assets,reg):
    """Render one scene, preserving backgrounds and keeping arrows above ordinary objects."""
    reports=[]
    # Register scene subsets first: imported PDF forms may already expose the
    # same resource names with different, incomplete glyph subsets.
    for face in (reg.document_fonts if scene.texts else ()):
        register_document_font(page,reg,face)
    for a in scene.assets:
        if a['role']!='legend-swatch':reports.append(assets.place(page,a['asset'],a['rect'])|{'id':a['id'],'role':a['role']})
    if scene.legend_backgrounds:
        if any(a['role']=='legend-swatch' for a in scene.assets):
            raise FigureError('legend_background_asset_unsupported','白底图例暂不支持未显式分组的图例资产')
        legend_foreground={i for bg in scene.legend_backgrounds for i in bg['foreground_path_ids']}
        legend_nodes={i for bg in scene.legend_backgrounds for i in bg['foreground_node_ids']}
        legend_texts={i for bg in scene.legend_backgrounds for i in bg['foreground_text_ids']}
        for p in scene.paths:
            if p['id'] not in legend_foreground:draw_path(page,p)
        for n in scene.nodes:
            if not n.get('invisible') and n['id'] not in legend_nodes:draw_node(page,n)
        for t in scene.texts:
            if t['id'] not in legend_texts:draw_text(page,reg,t)
        for bg in scene.legend_backgrounds:
            page.draw_rect(fitz.Rect(bg['rect']),color=None,fill=(1,1,1),width=0,overlay=True)
            for p in scene.paths:
                if p['id'] in bg['foreground_path_ids']:draw_path(page,p)
            for n in scene.nodes:
                if n['id'] in bg['foreground_node_ids'] and not n.get('invisible'):draw_node(page,n)
            for t in scene.texts:
                if t['id'] in bg['foreground_text_ids']:draw_text(page,reg,t)
        scene.layout_evidence['legend_backgrounds']=[{'frame_id':bg['frame_id'],'rect':bg['rect'],'fill':'opaque-white'} for bg in scene.legend_backgrounds]
    else:
        for p in scene.paths:
            if not p.get('arrow') and not p.get('both'):draw_path(page,p)
        for n in scene.nodes:
            if not n.get('invisible') and 'fill' not in n:draw_node(page,n)
        for p in scene.paths:
            if p.get('arrow') or p.get('both'):draw_path(page,p)
        for n in scene.nodes:
            if not n.get('invisible') and 'fill' in n:draw_node(page,n)
        for a in scene.assets:
            if a['role']=='legend-swatch':reports.append(assets.place(page,a['asset'],a['rect'])|{'id':a['id'],'role':a['role']})
        for t in scene.texts:draw_text(page,reg,t)
    return reports


def draw_node(page,n):
    r=fitz.Rect(n['rect']);kind=n['kind'];sh=page.new_shape()
    if kind=='rectangle':sh.draw_rect(r)
    elif kind=='roundrect':sh.draw_rect(r,radius=.22)
    elif kind=='terminator':sh.draw_rect(r,radius=.5)
    elif kind=='ellipse':sh.draw_oval(r)
    elif kind=='diamond':sh.draw_polyline([(r.x0+r.x1)/2,r.y0] if False else [[(r.x0+r.x1)/2,r.y0],[r.x1,(r.y0+r.y1)/2],[(r.x0+r.x1)/2,r.y1],[r.x0,(r.y0+r.y1)/2]])
    elif kind=='inputOutput':
        inset=min(r.height*.25,4)
        sh.draw_polyline([[r.x0+inset,r.y0],[r.x1,r.y0],[r.x1-inset,r.y1],[r.x0,r.y1]])
    elif kind=='frame':sh.draw_rect(r)
    elif kind=='actor':
        cx=(r.x0+r.x1)/2;head=min(r.width,r.height)*0.18
        sh.draw_oval(fitz.Rect(cx-head,r.y0,cx+head,r.y0+2*head))
        neck=r.y0+2*head;hip=r.y0+r.height*0.62
        sh.draw_line(fitz.Point(cx,neck),fitz.Point(cx,hip))
        sh.draw_line(fitz.Point(r.x0+r.width*0.15,neck+(hip-neck)*0.35),fitz.Point(r.x1-r.width*0.15,neck+(hip-neck)*0.35))
        sh.draw_line(fitz.Point(cx,hip),fitz.Point(r.x0+r.width*0.2,r.y1))
        sh.draw_line(fitz.Point(cx,hip),fitz.Point(r.x1-r.width*0.2,r.y1))
    elif kind=='checkbox':
        # 复选框符号：外框即勾选位，选中态画同心的内嵌方框，不引入填充。
        sh.draw_rect(r)
        if n.get('checked'):
            inset=min(r.width,r.height)*.24
            sh.draw_rect(fitz.Rect(r.x0+inset,r.y0+inset,r.x1-inset,r.y1-inset))
    # width=None 表示只填充不描边：渐变/色阶分段之间不能出现描边缝。
    sh.finish(width=n['width'] if n['width'] is not None else 0,
              color=None if n['width'] is None else (n.get('gray',0),),
              fill=(n['fill'],) if 'fill' in n else None,
              dashes=('['+' '.join(map(str,n['dash']))+'] 0') if n.get('dash') else None,closePath=kind!='actor');sh.commit()


def compile_figure(spec,reg,assets,root,verified_sources=None,export_padding_pt=0):
    from .common import digest_json
    capacity_spec=spec;capacity_spec_hash=digest_json(spec)
    from .rebuild_fidelity import prepare_rebuild_fidelity, audit_rebuild_fidelity
    spec=prepare_rebuild_fidelity(spec)
    from .editorial import scale_scene
    kind=spec.get('kind');policy=spec.get('policy',{});mode=policy.get('column','single')
    if mode not in ('single','double','auto'):raise FigureError('column_policy','栏宽选项为single/double/auto')
    from .journal_rules import load_rules, column_tiers
    normative=load_rules()['normative']
    floor=float(normative['scale_floor_pt']);body=float(normative['body_pt'])
    planned_width='maxWidthMm' in policy or 'targetWidthMm' in policy
    skeleton='native_skeleton' in spec
    if skeleton and (kind!='scene' or not planned_width or policy.get('strict_route')!='flowchart-80mm-8pt'):
        raise FigureError('skeleton-policy','原位骨架须使用逐图核准栏宽与框图路线')
    nested_layout = kind=='scene' and 'nested_source_layout' in spec
    if nested_layout:
        floor=body
    compact_grid = kind=='stage-grid' and policy.get('compact_native_grid') is True
    if planned_width and policy.get('strict_route') and not (skeleton or compact_grid):floor=body
    def check_layout(scene):
        if not (skeleton or compact_grid):
            return audit_scene(scene)
        from .font_review import ABSOLUTE_INK_GAP
        token=ABSOLUTE_INK_GAP.set(True)
        try:
            return audit_scene(scene)
        finally:
            ABSOLUTE_INK_GAP.reset(token)

    legacy=policy.get('font_sizes',[body])
    if not legacy or any(not isinstance(x,(int,float)) or isinstance(x,bool) or not math.isfinite(x) or x<floor or x>body for x in legacy):
        raise FigureError('font_sizes_policy',f'设计字号必须在{floor:g}—{body:g}pt之间')
    size=policy.get('design_font_size_pt',legacy[0])
    if not isinstance(size,(int,float)) or not math.isfinite(size) or not floor<=size<=body:
        raise FigureError('font_sizes_policy',f'设计字号必须在{floor:g}—{body:g}pt之间')
    def attach_trusted_sources(value):
        value.verified_source_bindings=dict(verified_sources or {})
        value.source_root=Path(root) if root is not None else None
        return value
    holder={'spec':spec}
    def build(font_size, chart_plot_width=None):
        spec=holder['spec']
        if kind=='chart':
            chart_spec=spec if chart_plot_width is None else dict(spec,plot_width_pt=chart_plot_width)
            if tier_log and tier_log[-1].get('reason')=='prefer-45-degree-category-ticks':
                chart_spec=dict(chart_spec,prefer_tilt_after_column_reflow=True)
            value=chart(chart_spec,reg,font_size,assets,root)
        elif kind in DIAGRAMS:
            if kind=='scene' and spec.get('chart_vector_layout') is not None:
                from .chart_vector_layout import layout_vector_chart
                laid_out,chart_evidence=layout_vector_chart(spec,reg,root,font_size)
                value=DIAGRAMS[kind](laid_out,reg,font_size)
                value.layout_evidence['chart_vector_layout']=chart_evidence
                from .axis_units import validate_chart_axis_title
                for text in value.texts:
                    if text.get('role')=='axis-title':
                        validate_chart_axis_title(text.get('source_content',text['content']), '图表')
            elif compact_grid:
                from .font_review import ABSOLUTE_INK_GAP
                token=ABSOLUTE_INK_GAP.set(True)
                try:
                    value=DIAGRAMS[kind](spec,reg,font_size,assets,root)
                finally:
                    ABSOLUTE_INK_GAP.reset(token)
            else:value=(DIAGRAMS[kind](spec,reg,font_size,assets,root) if kind=='stage-grid' else DIAGRAMS[kind](spec,reg,font_size))
        else:raise FigureError('unsupported_figure_kind','未实现的图种，不生成冒充成果的空页',kind=kind)
        value=attach_trusted_sources(value)
        if kind=='scene':
            if spec.get('assets') and assets is None:raise FigureError('scene_assets_unavailable','场景素材需要Assets实例')
            for item in spec.get('assets',[]):
                if sum(item.get(flag) is True for flag in ('source_icon','source_vector_body','source_vector_glyph','source_svg_group','source_mixed_body','source_registered_pdf_text'))>1:raise FigureError('source_asset_mode_conflict','每个源资产只能明确一种保真准备模式')
                if 'clipped_viewport' in item and item.get('source_svg_group') is not True:raise FigureError('source_svg_clip_unproven','源裁切选项仅用于SVG源图组')
                if 'source_shape_replacements' in item and item.get('source_mixed_body') is not True:raise FigureError('source_shape_mode','shape替换仅接受显式源混合图体')
                path=resolve_source(root,item['path']);source_kind=item['source_kind'];clip=item['clip']
                if source_kind=='raster':
                    replacements = item.get('text_replacements', [])
                    if item.get('reviewed_non_content_masks') is True:
                        if (policy.get('strict_route') != 'process-raster-to-pdf' or
                                'text_replacements' in item or not item.get('masks') or
                                item.get('masks') != item.get('approved_empty_regions')):
                            raise FigureError('raster-non-content-mask-policy', '非图内容遮盖仅允许保位图路线使用已审核区域，不与换字混用')
                        replacements = None
                    asset=assets.raster(path,clip,gray=item.get('gray',True),masks=item.get('masks'),
                                        approved_empty_regions=item.get('approved_empty_regions'),text_replacements=replacements)
                elif source_kind=='pdf':
                    if 'source_path_indices' in item and item.get('source_vector_glyph') is not True:raise FigureError('source_icon_selection_unavailable','源路径重放未通过真实像素验证，禁止使用')
                    if item.get('source_vector_body') is True and item.get('source_icon') is True:raise FigureError('source_asset_mode_conflict','源图体与源图标不可同时声明')
                    if item.get('source_registered_pdf_text') is True:
                        registration=item['text_registration']
                        asset=assets.registered_pdf_text(path,item.get('page',0),clip,resolve_source(root,registration['svg_path']),registration,text_replacements=item.get('text_replacements'),grayscale=item.get('grayscale',False))
                    elif item.get('source_mixed_body') is True:asset=assets.source_mixed_body(path,item.get('page',0),clip,text_replacements=item.get('text_replacements'),outline_text_replacements=item.get('outline_text_replacements'),source_shape_replacements=item.get('source_shape_replacements'))
                    elif item.get('source_vector_glyph') is True:asset=assets.source_vector_glyph(path,item.get('page',0),clip,item['source_path_indices'],gray=item.get('gray',True),text_replacements=item.get('text_replacements'))
                    elif item.get('source_vector_body') is True:asset=assets.source_vector_body(path,item.get('page',0),clip,text_replacements=item.get('text_replacements'))
                    elif item.get('source_icon') is True:asset=assets.source_icon(path,item.get('page',0),clip,text_replacements=item.get('text_replacements'))
                    else:asset=assets.pdf(path,item.get('page',0),clip)
                elif source_kind=='svg' and item.get('source_svg_group') is True:
                    asset=assets.source_svg_group(path,item['group_id'],clip,text_replacements=item.get('text_replacements'),
                                                  clipped_viewport=item.get('clipped_viewport',False))
                else:raise FigureError('scene_asset_kind','场景素材只接受已验证的raster/pdf或显式原SVG组入口',kind=source_kind)
                for replacement in asset.audit.get('text_replacements',[]):
                    target=next((t for t in value.texts if t['id']==replacement['target_text_id']),None)
                    from .quantity_spacing import normalize_quantity_spacing
                    expected=replacement.get('target_text',replacement['source_text'])
                    allowed={expected,normalize_quantity_spacing(expected,target.get('role','label') if target else 'label')}
                    if target is None or ''.join(target['measurement']['text'].splitlines()) not in allowed:
                        raise FigureError('source_icon_replacement_missing','原图清字后必须有同文可编辑目标',asset=item['id'])
                    if replacement.get('source_italic'):
                        glyphs=[g for g in target['measurement']['glyphs'] if g['ch'].isalpha()]
                        if glyphs and any(g['face']!='latin_italic' for g in glyphs):
                            raise FigureError('source_italic_required','原图中的斜体变量在换字后成了正体。请逐字符标记 italic，保留正体函数名，再重新导出。',text_id=target['id'])
                    if 'source_gray' in replacement and target.get('gray',0)!=replacement['source_gray']:
                        raise FigureError('source_text_color','登记文字须保持原黑白对比')
                value.embed(item['id'],asset,item['target'],item.get('role','source-mixed-body' if item.get('source_mixed_body') is True else 'source-vector-glyph' if item.get('source_vector_glyph') is True else 'source-vector-body' if item.get('source_vector_body') is True else 'source-svg-group' if item.get('source_svg_group') is True else 'icon'))
            if 'data_label_bindings' in spec:
                from .data_labels import validate_data_label_bindings
                validate_data_label_bindings(value, spec['data_label_bindings'])
            if 'source_plot_frame' in spec:
                from .source_plot_frame import validate_source_plot_frame
                validate_source_plot_frame(value, spec['source_plot_frame'])
            if any(row['asset'].audit.get('source_shape_bindings') for row in value.assets):
                import copy
                value.source_shape_target_declarations={node['id']:copy.deepcopy(node) for node in spec.get('nodes',[])}
            white_bound={q['target_text_id'] for a in value.assets if a['asset'].audit.get('mode')=='registered-native-pdf-text'
                         for q in a['asset'].audit['text_replacements'] if q['source_gray']==1}
            if 'source_text_bindings' in spec:
                from .source_text_bindings import bind_source_text
                white_bound.update(bind_source_text(value,spec['source_text_bindings'],root))
            if any(t.get('gray',0)==1 and t['id'] not in white_bound for t in value.texts):
                raise FigureError('source_text_color','白字仅用于已核对原白字的完整PDF文字登记')
            if spec.get('mixed_layout'):
                from .mixed_layout import apply_mixed_layout
                apply_mixed_layout(value,spec['mixed_layout'])
        return value
    def fits_width(scene, limit):
        return scene.width<=limit+1e-7
    def attempt_relayout(before_width):
        """Line-break pass. Does not delete text. Trees already tried compact_tree."""
        nonlocal layout_build_count
        current=holder['spec']
        if current.get('kind')=='tree' or kind=='tree':
            return None,'tree-wrap-already-attempted'
        nodes=current.get('nodes')
        if not isinstance(nodes,list) or not nodes:
            return None,'no-text-nodes'
        copied=[];changed=False
        for node in nodes:
            node=dict(node);text=node.get('text')
            if isinstance(text,str) and '\n' not in text and len(text)>=8 and 'wrap_chars' not in node:
                node['wrap_chars']=max(4,len(text)//2);changed=True
            copied.append(node)
        if not changed:
            return None,'no-wrap-candidate'
        holder['spec']={**current,'nodes':copied}
        try:
            layout_build_count+=1
            relaid=attach_trusted_sources(build(size))
        except FigureError:
            return None,'wrap-rejected'
        finally:
            holder['spec']=current
        if relaid.width+1e-6>=before_width:
            return None,'wrap-not-narrower'
        return relaid,'wrapped-labels'
    tiers=column_tiers(mode,spec,kind)
    initial_width=None
    layout_build_count=0
    tier_log=[]
    accepted=None
    last_attempt=None
    from .axis_units import _DECISIONS
    from .capacity import layout_capacity
    decision_token=_DECISIONS.set(policy.get('unit_decisions'))
    try:
        for col in tiers:
            limit=col*PT_PER_MM-2*export_padding_pt-.5
            try:
                if skeleton:
                    from .native_skeleton import build_skeleton
                    scene=attach_trusted_sources(build_skeleton(spec,reg,assets,root,limit,size,floor))
                else:
                    scene=build(size)
            except FigureError as error:
                if skeleton and col!=tiers[-1] and error.code=='skeleton-label-capacity':
                    tier_log.append({'column_mm':col,'result':'next-tier','reason':error.code})
                    continue
                if kind!='chart' or col==tiers[-1] or error.code not in (
                    'legend_must_be_inside','legend_safe_region_capacity','legend_source_region_capacity',
                    'legend_curve_collision','chart_plot_reflow_required',
                ):
                    raise
                tier_log.append({'column_mm':col,'result':'next-tier','reason':error.code})
                continue
            layout_build_count+=1
            if initial_width is None:
                initial_width=scene.width
            if nested_layout:
                # The source-scaled scene already includes the outer stroke in its width.
                limit=min(col,normative['single_column_mm'])*PT_PER_MM-2*export_padding_pt
            if kind=='tree' and scene.width>limit:
                from .layouts import compact_tree_to_width
                compact,attempts=compact_tree_to_width(holder['spec'],reg,size,limit,policy.get('max_height_mm',240)*PT_PER_MM)
                layout_build_count+=attempts
                if compact is not None:
                    scene=attach_trusted_sources(compact)
            factor=min(1.,limit/scene.width) if scene.width else 1.
            if nested_layout and factor<1:
                raise FigureError('nested-container-source-layout-does-not-fit',
                                  '源图比例在 8 pt 与确认留白下超出当前栏宽',
                                  width_pt=scene.width, available_width_pt=limit)
            rebuilt=False
            if kind=='chart' and factor<1:
                if 'panels' in spec:
                    if planned_width and col!=tiers[-1]:
                        tier_log.append({'column_mm':col,'result':'next-tier','reason':'chart_plot_reflow_required'})
                        continue
                    raise FigureError('chart_plot_reflow_required', '合并图超栏。请减小各绘图区的宽度，保留 8 pt 说明文字，或把子图拆为独立 PDF。')
                current_plot=float(spec.get('plot_width_pt',180))
                resized_plot=current_plot-(scene.width-limit)-.5
                if resized_plot<=0:
                    raise FigureError('chart_plot_reflow_required', '说明文字已经占满栏宽。请精简轴题、重排图例或更换栏宽，保留 8 pt 文字。')
                try:
                    scene=build(size,resized_plot)
                except FigureError as error:
                    if col==tiers[-1] or error.code not in (
                        'legend_must_be_inside','legend_safe_region_capacity','legend_source_region_capacity',
                        'legend_curve_collision','chart_plot_reflow_required',
                    ):
                        raise
                    tier_log.append({'column_mm':col,'result':'next-tier','reason':error.code})
                    continue
                layout_build_count+=1
                if scene.width>limit+1e-7:
                    if col!=tiers[-1]:
                        tier_log.append({'column_mm':col,'result':'next-tier','reason':'plot_only_fit_exceeds_width'})
                        continue
                    raise FigureError('chart_plot_reflow_required', '仅缩绘图区后仍超栏。请调整轴题、图例、刻度或分图，保留 8 pt 文字。', width_pt=scene.width, available_pt=limit)
                scene.layout_evidence['plot_only_column_fit']={'before_pt':current_plot,'after_pt':resized_plot,'font_pt':size}
                factor=1.
            if (kind=='chart' and col!=tiers[-1]
                    and spec.get('ingest_provenance',{}).get('categorical_x_without_title')
                    and scene.layout_evidence.get('x_tick_rotation')==90):
                tier_log.append({'column_mm':col,'result':'next-tier','reason':'prefer-45-degree-category-ticks'})
                continue
            if kind=='scene' and spec.get('chart_vector_layout') is not None and factor<1:
                if planned_width and col!=tiers[-1]:
                    tier_log.append({'column_mm':col,'result':'next-tier','reason':'chart_plot_reflow_required'})
                    continue
                raise FigureError('chart_plot_reflow_required', '图表场景超栏。请缩小绘图区或拆分子图并重排说明，保持 8 pt 文字。')
            font_matches_design_before_fit = scene.size == size
            if factor<1 and any(p.get('exact_terminal') for p in scene.paths):
                def rebuild(font_size):
                    nonlocal layout_build_count
                    layout_build_count+=1
                    return build(font_size)
                # Exact 3 mm terminals are a final-size constraint. Rebuild the layout at
                # the largest feasible font size instead of shrinking the completed scene.
                smallest=rebuild(floor)
                if smallest.width>limit+1e-7:
                    scene=smallest
                    factor=min(1.,limit/scene.width)
                else:
                    low,high,best=float(floor),float(size),smallest
                    for _ in range(16):
                        mid=(low+high)/2
                        candidate=rebuild(mid)
                        if candidate.width<=limit+1e-7:
                            low,best=mid,candidate
                        else:high=mid
                    scene=best
                    factor=1.
                    rebuilt=True
            relayout_note=None
            font_after=scene.size*factor
            font_fits=scene.is_raster_only or font_after>=floor-1e-9
            fits=font_fits and (fits_width(scene,limit) if rebuilt or factor>=1-1e-12 else True)
            if factor<1 and not rebuilt:
                fits=font_fits
            if not fits:
                relaid,relayout_note=attempt_relayout(scene.width)
                if relaid is not None:
                    trial=min(1.,limit/relaid.width) if relaid.width else 1.
                    if relaid.size*trial>=floor-1e-9:
                        scene,factor,fits,relayout_note=relaid,trial,True,relayout_note
            entry={'column_mm':col,'width_pt':scene.width,'factor':factor,'font_pt':None if scene.is_raster_only else scene.size*factor,'relayout':relayout_note}
            last_attempt=(scene,col,factor,limit)
            if fits and (kind=='chart' or planned_width) and col!=tiers[-1]:
                chart_issues=check_layout(scene)
                if chart_issues:
                    tier_log.append({**entry,'result':'next-tier','reason':'geometry-conflict','geometry_issues':chart_issues})
                    continue
            if fits:
                tier_log.append({**entry,'result':'accepted'})
                # The exact-terminal rebuild lowers the font for width even at scale 1.
                font_reduced_for_single_column = (
                    col == normative['single_column_mm']
                    and font_matches_design_before_fit
                    and relayout_note is None
                    and (factor < 1 or rebuilt)
                    and font_after < size
                )
                accepted=(scene,col,factor,limit,font_reduced_for_single_column)
                break
            tier_log.append({**entry,'result':'next-tier' if col!=tiers[-1] else 'stopped','reason':'width-at-required-font'})
    finally:
        _DECISIONS.reset(decision_token)
    if accepted is None:
        last_scene,last_col,last_factor,last_limit=last_attempt
        capacity=layout_capacity(capacity_spec,spec_hash=capacity_spec_hash,effective_column=mode,
            width_pt=last_scene.width,height_pt=last_scene.height,font_size_pt=last_scene.size,
            scale=last_factor,column_mm=last_col,available_width_pt=last_limit,export_padding_pt=export_padding_pt,
            verified_sources=verified_sources)
        raise FigureError('layout_reflow_required',f'在{floor:g}pt下限仍放不进当前档，换行重排后仍超宽。显式单栏不自动改双栏；自动档会先升下一档。不删内容。',
                          design_size=size,floor_pt=floor,width_pt=last_scene.width,column_mm=last_col,
                          proposed_size=last_scene.size*last_factor,tier_log=tier_log,owner_flag=True,capacity=capacity)
    scene,col,factor,limit,font_reduced_for_single_column=accepted
    capacity=layout_capacity(capacity_spec,spec_hash=capacity_spec_hash,effective_column=mode,
        width_pt=scene.width,height_pt=scene.height,font_size_pt=scene.size,
        scale=factor,column_mm=col,available_width_pt=limit,export_padding_pt=export_padding_pt,
        verified_sources=verified_sources,raster_only=scene.is_raster_only)
    legend_bindings=spec.get('source_legend_bindings',[])
    if isinstance(legend_bindings,list):
        for binding in legend_bindings:
            if not isinstance(binding,dict):continue
            for node in scene.nodes:
                if node['id']==binding.get('marker_node_id'):node['source_legend_marker']=True
            for path in scene.paths:
                if path['id']==binding.get('path_id'):path['source_legend_swatch']=True
    scene=scale_scene(scene,factor)
    source_tick_checks=spec.get('source_tick_gap_checks',[])
    if not isinstance(source_tick_checks,list):raise FigureError('source_tick_gap_invalid','源刻度检查须为数组')
    for item in source_tick_checks:
        if not isinstance(item,dict):raise FigureError('source_tick_gap_invalid','源刻度检查须为对象')
        gap=item.get('gap_pt',2.5)
        if isinstance(gap,bool) or not isinstance(gap,(int,float)) or not math.isfinite(gap) or gap<0:
            raise FigureError('source_tick_gap_invalid','源刻度净距须为有限非负数')
        scene.source_tick_gap_checks.append(dict(item,gap_pt=gap*factor))
    if 'source_legend_bindings' in spec:
        from .source_legend import validate_source_legends
        validate_source_legends(scene,spec['source_legend_bindings'])
    issues=check_layout(scene)
    if scene.height>policy.get('max_height_mm',240)*PT_PER_MM:issues.append({'code':'page_height_overflow'})
    capacity.update(status='blocked-geometry' if issues else 'layout-checked',geometry_issues=issues)
    if issues:capacity['summary']+='实际几何检查未通过：'+ '、'.join(dict.fromkeys(i['code'] for i in issues))+'。'
    else:capacity['summary']+='当前布局几何检查通过；仍需实际PDF、来源与视觉核对。'
    scene.layout_evidence['capacity']=capacity
    attempts=[{'column_mm':col,'design_font_size_pt':size,'font_size_pt':scene.size,'whole_artwork_scale':factor,
               'width_pt':scene.width,'height_pt':scene.height,'issues':issues}]
    scene.layout_evidence.update({'fit_attempts':attempts,'column_mm':col,'tier_log':tier_log,
        'layout_build_count':layout_build_count,'pdf_font_ladder_renders':False,
        'initial_design_font_size_pt':size,'initial_design_width_pt':initial_width,
        'font_reduced_for_single_column':font_reduced_for_single_column,
        'priority':('default-8pt-first' if size==8 else 'explicit-design-size-input')+'; no exhaustive 8/7/6 PDF rendering',
        'production_font_policy':spec.get('ingest_provenance',{}).get('production_font_policy'),
        'optimization_claim':'feasible measured template layout; not a proven global optimum'})
    if planned_width:
        auto_double=(mode=='auto' and col==normative['double_column_mm']
                     and policy['targetWidthMm']<col)
        reasons=[entry['reason'] for entry in tier_log if entry['result']=='next-tier' and 'reason' in entry]
        scene.layout_evidence['widthDecision']={
            'column':mode,'targetWidthMm':policy['targetWidthMm'],'maxWidthMm':policy['maxWidthMm'],
            'acceptedTierMm':col,'autoDouble':auto_double,'reasons':reasons,
            'note': '已自动升双栏（80 → 160 mm）' if auto_double else None}
    if issues and nested_layout:
        raise FigureError('nested-container-source-layout-does-not-fit',
                          '源图比例排版未通过几何检查', attempts=attempts, capacity=capacity)
    if issues:raise FigureError('no_feasible_layout','布局未通过实际几何检查，不输出定稿',attempts=attempts,capacity=capacity)
    audit_rebuild_fidelity(scene,spec)
    return scene


def pdf_audit(path:Path,scene,reg):
    d=fitz.open(path);p=d[0]
    if len(d)!=1:raise FigureError('page_count','单图必须只有一页')
    try:
        descriptors=asdict(audit_document(d))
    except FontSafetyError as error:
        d.close()
        raise FigureError('font_descriptor_incomplete',str(error),xref=error.xref,reason=error.code) from error
    # Ignore only formatting whitespace. Missing scientific symbols remain failures.
    actual=collections.Counter(c for c in p.get_text() if not c.isspace())
    scene_expected=collections.Counter(c for t in scene.texts for c in t['measurement']['text'] if not c.isspace())
    imported_expected=collections.Counter(c for a in scene.assets for c in a['asset'].audit.get('source_text','') if not c.isspace())
    expected=scene_expected+imported_expected
    content_ok=actual==expected
    missing=dict(expected-actual);extra=dict(actual-expected)
    fontrows=[]
    for row in p.get_fonts(full=True):
        info=d.extract_font(row[0]);fontrows.append({'xref':row[0],'name':row[3],'embedded':bool(info[3])})
    pix=p.get_pixmap(dpi=300,colorspace=fitz.csRGB,alpha=False)
    img=Image.frombytes('RGB',(pix.width,pix.height),pix.samples)
    from production_rules.gray import channel_delta_image
    from .journal_rules import load_rules
    delta=channel_delta_image(img);hist=delta.histogram()
    max_delta=int(load_rules()['normative']['grayscale_channel_delta_max'])
    off=sum(hist[max_delta+1:]);color_ok=off==0
    ink=ImageChops.difference(img,Image.new('RGB',img.size,'white')).getbbox()
    if not ink:raise FigureError('empty_pdf','最终PDF没有可见内容')
    text_bounds=[span['bbox'] for block in p.get_text('dict')['blocks'] if block['type']==0 for line in block['lines'] for span in line['spans'] if span['text'].strip()]
    text_margin=min((min(box[0],box[1],p.rect.width-box[2],p.rect.height-box[3]) for box in text_bounds),default=None)
    from .axis_units import audit_axis_titles
    axis_units=audit_axis_titles(scene,p.get_text())
    from .quantity_spacing import audit_quantity_spacing
    quantity_spacing=audit_quantity_spacing(scene,p.get_text())
    numeric_labels=[(t['measurement']['text'],(t['position']['bbox'][0],t['position']['bbox'][1],
                     t['position']['bbox'][2],t['position']['bbox'][3]),t['position']['rotation'])
                    for t in scene.texts if t['role'] in ('axis-tick','numeric-value','number')]
    numeric_missing=missing_numeric_labels(p,numeric_labels)
    trace=p.get_texttrace()
    from .text_geometry import audit_pdf_rotations
    rotation_audit=audit_pdf_rotations(scene.texts,trace)
    from .pdf_font_styles import audit_pdf_font_styles
    font_style_audit=audit_pdf_font_styles(scene.texts,trace,reg.postscript_names,p.cropbox_position)
    from .font_review import multiline_ink_gap
    if imported_expected and font_style_audit['ok']:
        mixed_sizes=[pt for pt in font_style_audit['unmatched_visible_sizes_pt'] if abs(pt-scene.size)>=.01]
        if mixed_sizes:
            d.close()
            raise FigureError('imported_body_font_mismatch',
                              '源 PDF 保留的可编辑文字与全图字号不一致。请登记并替换原文字，真正的上下标须按语义标记。',
                              expected_pt=scene.size, imported_sizes_pt=mixed_sizes)
    black_ok=all(all(abs(v)<1e-8 for v in t['color']) for t in trace)
    expected_colors=collections.Counter((ord(g['ch']),t.get('gray',0)) for t in scene.texts for g in t['measurement']['glyphs'] if not g['ch'].isspace())
    actual_colors=collections.Counter((c[0],round(t['color'][0])) for t in trace for c in t['chars'] if not chr(c[0]).isspace())
    declared_colors_ok=(actual_colors==expected_colors and all(all(abs(v-t['color'][0])<1e-8 for v in t['color']) and min(abs(t['color'][0]),abs(t['color'][0]-1))<1e-8 for t in trace))
    text_color_ok=black_ok or (any(t.get('gray',0)==1 for t in scene.texts) and declared_colors_ok)
    if not text_color_ok:
        examples = [
            {"text": "".join(chr(c[0]) for c in span["chars"])[:48],
             "color": list(span["color"]), "bbox": list(span["bbox"])}
            for span in trace if any(value != 0 for value in span["color"])
        ][:8]
        raise FigureError(
            "editable_text_color",
            "实际 PDF 的可编辑文字颜色不合规。白底文字请设为 #000000；"
            "若非白底确需反白，请逐项核实背景并在对应文字节点声明 gray=1。"
            "发现源图带入的灰字或偏色字时，请先重新换字再导出。",
            examples=examples,
        )
    from .source_icons import audit_icon_paths
    icon_audit=audit_icon_paths(p,scene.assets,scene)
    stroke_bad=icon_audit['stroke_violations']
    skeleton_evidence=scene.layout_evidence.get('native_skeleton')
    skeleton_audit=None
    if skeleton_evidence:
        from .native_skeleton import verify_paths
        try:
            skeleton_audit=verify_paths(p,skeleton_evidence)
        except ValueError as error:
            raise FigureError('skeleton-path-audit',str(error)) from error
        stroke_bad=[]  # All paths and explicit exceptions were independently matched above.
    from .source_tick_gap import audit_source_tick_gaps
    source_tick_gap=audit_source_tick_gaps(p,scene,scene.source_tick_gap_checks)
    result={'page_count':len(d),'width_mm':p.rect.width/PT_PER_MM,'height_mm':p.rect.height/PT_PER_MM,
            'expected_text_characters':sum(expected.values()),'actual_text_characters':sum(actual.values()),
            'expected_scene_text_characters':sum(scene_expected.values()),
            'expected_imported_text_characters':sum(imported_expected.values()),
            'text_multiset_exact':content_ok,'missing_characters':missing,'extra_characters':extra,
            'all_fonts_embedded':all(x['embedded'] for x in fontrows),'fonts':fontrows,
            'font_descriptors':descriptors,
            'neutral_rgb_300dpi':color_ok,'nonneutral_pixels':off,'max_channel_difference':max(i for i,v in enumerate(hist) if v),
            'image_resource_count':len(p.get_images()),'vector_drawing_count':len(p.get_drawings()),
            'axis_unit_notation':axis_units,'quantity_unit_spacing':quantity_spacing,'source_tick_gap':source_tick_gap,'numeric_grouping_in_actual_pdf':not numeric_missing,'numeric_missing':numeric_missing,
            'editable_text_pure_black':black_ok,'editable_text_declared_black_white_exact':declared_colors_ok,'effective_path_strokes_05pt':not stroke_bad,
            'editable_text_rotation_exact':rotation_audit['ok'],'text_rotation':rotation_audit,
            'editable_text_font_styles_exact':font_style_audit['ok'],'text_font_styles':font_style_audit,
            'body_font_size_pt':scene.size,'multiline_ink_gap_pt':skeleton_evidence['multilineInkGapPt'] if skeleton_evidence else multiline_ink_gap(scene.size),
            'pre_export_font_bbox_margin_pt':text_margin,'editable_text_margin_passed':None,
            'audited_stroke_count':icon_audit['audited_stroke_count'],'stroke_violations':stroke_bad,
            'source_path_ownership':icon_audit,
            'source_image_ownership':icon_audit['image_ownership'],
            'source_mixed_body_paths':{'bindings':[row for row in icon_audit['bindings'] if row['mode']=='source-mixed-body'],'shared_path_audit':'source_path_ownership'},
            'source_icon_paths':icon_audit,
            'source_vector_body_paths':{'bindings':[row for row in icon_audit['bindings'] if row['mode']=='source-vector-body'],
                'placement_count':sum(row['mode']=='source-vector-body' for row in icon_audit['bindings']),'shared_path_audit':'source_path_ownership'},
            'source_vector_glyph_paths':{'bindings':[row for row in icon_audit['bindings'] if row['mode']=='source-vector-glyph'],
                'placement_count':sum(row['mode']=='source-vector-glyph' for row in icon_audit['bindings']),'shared_path_audit':'source_path_ownership'},
            'source_svg_group_paths':{'bindings':[row for row in icon_audit['bindings'] if row['mode']=='source-svg-group'],
                'placement_count':sum(row['mode']=='source-svg-group' for row in icon_audit['bindings']),'shared_path_audit':'source_path_ownership'},
            'stroke_scope':'Visible PDF stroke paths only; raster curves, fills and glyph outlines are not stroke-width checks',
            'not_pdfx_certified':True,'font_profile_is_preview':reg.is_preview,
            'requires_semantic_visual_review':True,'requires_indesign_placement_test':True}
    if not content_ok or not color_ok or not result['all_fonts_embedded'] or numeric_missing or not text_color_ok or not rotation_audit['ok'] or not font_style_audit['ok'] or stroke_bad or not axis_units['ok'] or not quantity_spacing['ok'] or not source_tick_gap['ok']:
        raise FigureError('actual_pdf_audit_failed','实际PDF检查失败',audit=result)
    d.close();return result,img


def validate_render_policy(spec):
    """Reject invalid export policy before source, identity or output checks."""
    diagnostic_only=spec.get('policy',{}).get('diagnostic_only',False)
    if not isinstance(diagnostic_only,bool):raise FigureError('diagnostic_policy','diagnostic_only must be boolean')
    from .journal_rules import load_rules
    required_padding=float(load_rules()['normative']['margin_pt'])
    requested=spec.get('policy',{}).get('export_crop_padding_pt', required_padding)
    if isinstance(requested,bool) or not isinstance(requested,(int,float)) or not math.isfinite(requested) or abs(float(requested)-required_padding)>1e-9:
        raise FigureError('export_crop_padding_invalid','矢量 PDF 留白只使用规则文件中的 margin_pt', expected=required_padding)
    return required_padding,diagnostic_only


def compile_bound_figure(spec,reg,assets,source_root:Path):
    """Shared source-bound layout preparation for render and early capacity checks."""
    crop_padding,diagnostic_only=validate_render_policy(spec)
    # Bind source bytes before constructing any derivative. References are never edited.
    bindings=[]
    for v in spec.get('sources',[]):
        p=resolve_source(source_root,v['path']);sha=digest_file(p)
        if sha!=v['sha256']:raise FigureError('source_hash_mismatch','原始素材与制作说明绑定的版本不同',source=v['path'])
        bindings.append({'path':v['path'],'sha256':sha,'role':v.get('role','source')})
    if not bindings and not spec.get('synthetic',False):raise FigureError('source_identity_missing','真实图件必须绑定原始素材哈希')
    scene=compile_figure(spec,reg,assets,source_root,
                         verified_sources={b['path']:b['sha256'] for b in bindings},export_padding_pt=crop_padding)
    allowed={str(resolve_source(source_root,b['path'])):b['sha256'] for b in bindings}
    for a in scene.assets:
        asset=a['asset']
        if allowed.get(str(Path(asset.source_path).resolve()))!=asset.source_hash:
            raise FigureError('unbound_asset','版位引用的素材没有在来源清单中绑定',asset=a['id'])
        if asset.audit.get('mode')=='registered-native-pdf-text' and allowed.get(asset.audit['svg_path'])!=asset.audit['text_registration']['svg_sha256']:
            raise FigureError('unbound_asset','完整文字登记的伴随SVG须在来源清单中绑定',asset=a['id'])
    return scene,bindings,crop_padding,diagnostic_only


def render_one(spec,reg,assets,source_root:Path,output_root:Path,*,overwrite=False,write_preview=True):
    start=time.perf_counter()
    validate_render_policy(spec)
    from .common import validate_output_isolation
    validate_output_isolation(source_root, output_root)
    id=safe_name(spec['id']);author=safe_name(spec.get('author','未归属'))
    scene,bindings,crop_padding,diagnostic_only=compile_bound_figure(spec,reg,assets,source_root)
    compact_signals = spec.get('compact_links', []) if spec.get('kind') == 'stage-grid' else []
    if spec.get('kind')=='scene':
        frames=[x['id'] for x in scene.paths+scene.nodes if x['id']=='legend-frame']
        bound={bg['frame_id'] for bg in scene.legend_backgrounds}
        if any(frame not in bound for frame in frames):
            scene.notes.append({'code':'legend_background_unverified','message':'图例框未声明遮底和前景分组；白底、边距与覆盖范围须核对。'})
        from .legend_collision import scene_legend_clear
        if any(not scene_legend_clear(scene,bg) for bg in scene.legend_backgrounds):
            scene.notes.append({'code':'legend_data_overlap_unverified','message':'白底可能遮住源数据；未完成完整数据覆盖证明，须对照原图复核。'})
    from .original_asset_reference import audit_original_references
    original_asset_references=audit_original_references(spec,scene.assets,assets,source_root,bindings)
    from .source_structure_contract import audit_source_structure
    source_structure_audit=audit_source_structure(spec,scene,source_root,bindings)
    from .source_route_contract import audit_source_routes
    source_route_audit=audit_source_routes(spec,scene,source_root,bindings)
    layout_finished=time.perf_counter()
    folder=output_root/author/id;folder.mkdir(parents=True,exist_ok=True)
    pdf=folder/(id+'.pdf');preview=folder/(id+'.png');report=folder/'report.json'
    if pdf.exists() and not overwrite:raise FigureError('output_exists','输出已存在，拒绝覆盖；用新目录或显式--overwrite',path=str(pdf))
    tempdir=Path(tempfile.mkdtemp(prefix='.build-',dir=folder));tmp=tempdir/'figure.pdf'
    try:
        reg.prepare_document_fonts(scene.texts)
        doc=fitz.open();page=doc.new_page(width=scene.width,height=scene.height)
        asset_reports=draw_scene_elements(page,scene,assets,reg)
        doc.set_metadata({'title':id,'author':'Journal Direct PDF candidate','subject':'实验样张；须真实字体和本机终检，不自动发布',
                          'creator':f'journal-direct-pdf {__version__}','producer':'PyMuPDF direct vector/mixed renderer; no Adobe runtime'})
        from .export_padding import ink_rect
        # Use the same precision as final normalization; never preclip at 300 dpi.
        ink=ink_rect(page)
        # Keep a temporary audit guard even for an explicit zero-margin final.
        audit_padding=max(crop_padding,0.5)
        crop=(ink + (-audit_padding,-audit_padding,audit_padding,audit_padding)) & page.rect
        scene.layout_evidence['export_crop']={'method':'actual-PDF-1200dpi-ink','source_page_rect':list(page.rect),
              'crop_box':list(crop),'protection_pt':crop_padding,'audit_guard_pt':audit_padding,'rescaled':False,'scene_coordinates':'before CropBox offset'}
        page.set_cropbox(crop)
        try:
            finalize_font_descriptors(doc)
        except FontSafetyError as error:
            raise FigureError('font_descriptor_incomplete',str(error),xref=error.xref,reason=error.code) from error
        doc.save(tmp,garbage=3 if any(a["asset"].audit.get("mode")=="source-mixed-body" for a in scene.assets) else 4,deflate=True);doc.close()
        drawing_finished=time.perf_counter()
        audit,img=pdf_audit(tmp,scene,reg)
        if scene.layout_evidence.get('chart_vector_layout'):
            from .chart_vector_layout import audit_vector_chart_pdf
            audit['chart_vector_layout']=audit_vector_chart_pdf(tmp,scene)
        from .final_visibility import audit_final_visibility
        require_final_visibility=spec.get('policy',{}).get('require_final_visibility',False)
        if not isinstance(require_final_visibility,bool):
            raise FigureError('final_visibility_policy','最终可见性开关必须为布尔值')
        final_visibility_audit=audit_final_visibility(tmp,scene,reg,assets,original_asset_references,source_structure_audit,
            required=require_final_visibility or source_route_audit['status']=='checked',
            asset_contacts=spec.get('asset_boundary_contacts'))
        from .export_padding import normalize_pdf_padding
        if compact_signals:
            from .compact_flow_links import verify_exported_dashed_links
            with fitz.open(tmp) as uncropped:
                verify_exported_dashed_links(uncropped[0], scene, compact_signals)
        padded_tmp=tempdir/'padded.pdf'
        export_padding_audit=normalize_pdf_padding(tmp,padded_tmp,crop_padding)
        # Scene-coordinate audits precede the final page-box normalization.
        # Its separate saved-PDF audit verifies margins and original rendering.
        os.replace(padded_tmp,tmp)
        audit['minimum_text_margin_pt']=min(export_padding_audit['pages'][0]['measured_margins_pt'])
        audit['editable_text_margin_passed']=True
        audit['text_margin_scope']='saved PDF visible ink; verified by export_padding_audit'
        with fitz.open(tmp) as padded_doc:
            if compact_signals:
                from .compact_flow_links import verify_exported_dashed_links
                verify_exported_dashed_links(padded_doc[0], scene, compact_signals)
            audit['pre_export_page_mm']=[audit['width_mm'],audit['height_mm']]
            audit['width_mm']=padded_doc[0].rect.width/PT_PER_MM
            audit['height_mm']=padded_doc[0].rect.height/PT_PER_MM
            if audit['width_mm']>scene.layout_evidence['column_mm']+.01:
                code=('nested-container-source-layout-does-not-fit' if 'nested_source_layout' in scene.layout_evidence
                      else 'export_column_width')
                raise FigureError(code,'最终留白归一化后的实际PDF超过栏宽，须重新紧凑排版',
                                  width_mm=audit['width_mm'],column_mm=scene.layout_evidence['column_mm'])
            if write_preview:
                padded_pix=padded_doc[0].get_pixmap(dpi=300,colorspace=fitz.csRGB,alpha=False)
                img=Image.frombytes('RGB',(padded_pix.width,padded_pix.height),padded_pix.samples)
                preview_tmp=tempdir/'figure.png';img.save(preview_tmp,optimize=True)
        warnings=[dict(w) for w in spec.get('warnings',[])]+list(scene.notes)
        from .font_review import font_size_notices
        if 'native_skeleton' not in spec:
            warnings.extend(font_size_notices(scene))
        unit_changes=[ev for ev in scene.layout_evidence.get('axis_title_normalization',{}).values() if ev['changed']]
        if unit_changes:
            for w in warnings:
                if w.get('code')=='literal_scientific_notation_retained':
                    w['message']='量名、原数值、刻度后缀及原样式含义保留；已知轴单位的括号已按现行量名/单位规则规范，未换算单位或推断下标。'
            warnings.append({'code':'axis_unit_notation_normalized','changes':unit_changes,'message':'单位标注已在测量前按公共规则规范，并核对实际PDF'})
        for a in asset_reports:
            if a['role']=='plot' and a.get('effective_ppi',9999)<spec.get('minimum_raster_ppi',300):
                warnings.append({'code':'low_source_resolution','effective_ppi':round(a['effective_ppi'],1),
                                 'message':'原位图清晰度不足；没有通过放大或AI补画伪造细节，须按实际印制要求评估'})
        if reg.is_preview:warnings.append({'code':'preview_font_profile','message':'使用显式标明的替代字体；不是正式宋体/汉仪中宋简/Times New Roman验收稿'})
        reg.verify_unchanged()
        # Detect source changes during a long render, not only before it.
        for b in bindings:
            if digest_file(resolve_source(source_root,b['path']))!=b['sha256']:
                raise FigureError('source_changed_during_render','输出前发现源文件变化')
        source_path_coverage={}
        declared_assets={a['id']:a for a in spec.get('assets',[])}
        for asset in asset_reports:
            declaration=declared_assets.get(asset['id'],{}).get('nontext_path_bindings')
            if declaration is not None and asset.get('mode')=='source-vector-body':
                from .source_path_text_coverage import validate_nontext_paths
                source_path_coverage[asset['id']]=validate_nontext_paths(Path(asset['source_path']),asset['source_page'],asset['source_clip'],declaration)
        unverified_assets=[{'id':a['id'],'mode':a['mode'],'source_sha256':a.get('source_sha256')}
                           for a in asset_reports if a.get('mode') in ('source-vector-body','source-mixed-body') and a['id'] not in source_path_coverage]
        typography_coverage={'status':'unverified' if unverified_assets else 'declared-scene-checked',
                             'unverified_assets':unverified_assets,'nontext_path_registration':source_path_coverage,
                             'scope':'Native PDF text checks do not inspect text retained as source paths or image pixels.'}
        if unverified_assets:
            warnings.append({'code':'source_text_coverage','message':'原图路径或像素中的文字尚未逐项核对；原生文字替换通过不等于全图字号、字体与布局合格。'})
        editorial_codes={'base_font_below_8_requires_review','reduced_nonscript_text_requires_review',
                         'axis_decimal_precision_mismatch','axis_tick_group_missing','legend_swatch_ink_review','legend_background_unverified',
                         'legend_data_overlap_unverified','legend_row_spacing_unverified','legend_data_clearance_review','legend_dash_length_review','data_label_placement_review','annotation_spacing_review','legend_marker_alignment_review','legend_marker_alignment_unverified','icon_ink_unverified','icon_ink_spacing_review','data_curve_unverified','data_curve_spacing_review',
                         'axis_tick_source_unverified','axis_tick_corner_exception','straight_connection_spacing_review','icon_group_center_review','container_spacing_review','container_exception_unverified','parallel_slant_review'}
        editorial_review=[w['code'] for w in warnings if w.get('code') in editorial_codes]
        candidate_status=('candidate-unverified-source-text' if unverified_assets else
                          'candidate-editorial-review' if editorial_review else 'candidate-rendered')
        result={'schema_version':1,'engine_version':__version__,'engine_signature':engine_signature(),
                'editorial_ruleset':RULESET,'editorial_coverage':'partial-see-RULE-COVERAGE.md','id':id,'author':author,'kind':spec['kind'],
                'status':candidate_status,
                'mechanical_checks_passed':True,'overall_checks_passed':not unverified_assets and not diagnostic_only and not editorial_review,
                'typography_coverage':typography_coverage,'ready_for_publication':False,
                'backend':'direct-pdf','required_artifact':'pdf','ai_required':False,
                'editable_policy':spec.get('policy',{}),'spec_hash':digest_json(spec),'source_bindings':bindings,'font':reg.summary(),
                'layout':scene.export(),'assets':asset_reports,'pdf_audit':audit,'warnings':warnings,
                'original_asset_references':original_asset_references,
                'source_structure_audit':source_structure_audit,
                'source_route_audit':source_route_audit,
                'final_visibility_audit':final_visibility_audit,
                'export_padding_audit':export_padding_audit,
                'original_asset_reference_coverage':{
                    'checked':len(original_asset_references),'total':len(scene.assets),
                    'status':'not-applicable' if not scene.assets else 'complete' if len(original_asset_references)==len(scene.assets) else 'partial' if original_asset_references else 'not-checked',
                    'scope':'prepared-assets-only; excludes rebuilt topology and final overlay occlusion'},
                'needs_review':['source-pairing-and-topology','font-profile-equivalence','actual-size-visual-review','InDesign-placement']+editorial_review,
                'timings_ms':{'compile':round((layout_finished-start)*1000,3),
                              'pdf_write_and_font_subset':round((drawing_finished-layout_finished)*1000,3),
                              'actual_pdf_audit_and_preview':round((time.perf_counter()-drawing_finished)*1000,3),
                              'total':round((time.perf_counter()-start)*1000,3)},
                'pdf_sha256':digest_file(tmp),'output_pdf':str(pdf.relative_to(output_root))}
        os.replace(tmp,pdf)
        if write_preview:
            result['preview']=str(preview.relative_to(output_root))
            os.replace(preview_tmp,preview)
        atomic_json(report,result)
        atomic_json(folder/'figure.spec.json',spec)
        if unverified_assets:
            raise FigureError('source_text_coverage','已保存诊断预览，但源图路径或像素中的文字覆盖尚未验证，不能进入合格候选。',
                              typography_coverage=typography_coverage,output_pdf=result['output_pdf'])
        return result
    finally:
        import shutil;shutil.rmtree(tempdir,ignore_errors=True)
