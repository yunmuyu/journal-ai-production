"""Original graphic viewport + measured labels + bound legend swatches."""
from __future__ import annotations
import math
from pathlib import Path
from .common import FigureError, resolve_source, contains, segment_hits, digest_file, digest_json
from .scene import Scene
from .chart_titles import finish_chart_title
from .legend_grid import pack_legend_columns
from .chart_annotations import source_annotations, place_source_annotations
from .fonts import position_text
from .axis_units import normalize_axis_title, axis_title_evidence
from .axis_units import plain_content
from .tick_precision import precision_notice
from .editorial import group_number, TICK_CLEARANCE, LABEL_CLEARANCE, STROKE, PAD_X
from PIL import Image
import io


def require_legend_annotation_clearance(legend_box, annotations, size: float) -> None:
    """Block legends too close to chart-owned value and section labels."""
    required = LABEL_CLEARANCE * size / 8
    for ident, box in annotations:
        dx = max(legend_box[0] - box[2], box[0] - legend_box[2], 0.)
        dy = max(legend_box[1] - box[3], box[1] - legend_box[3], 0.)
        distance = math.hypot(dx, dy)
        if distance < required - .01:
            raise FigureError('legend_annotation_clearance',
                              '图例与柱顶数值或数据标注间距不足。请把图例移到图内空白处，'
                              '或在绘图区上方预留独立图例空间，再重新量距。',
                              id=ident, actual_pt=distance, expected_pt=required)


def place_bar_top_labels(groups, measure, *, ink_gap_pt, plot_rect,
                         min_horizontal_gap_pt=2., rotation=0):
    if rotation not in (0,90):raise FigureError('bar_label_rotation','柱顶标签只支持横排或竖排')
    if not math.isfinite(ink_gap_pt) or ink_gap_pt < 0:
        raise FigureError('bar_label_gap','柱顶标签净距必须为有限非负值')
    if not math.isfinite(min_horizontal_gap_pt) or min_horizontal_gap_pt < 0:
        raise FigureError('bar_label_horizontal_gap','柱顶标签横向净距必须为有限非负值')
    if len(plot_rect) != 4:
        raise FigureError('bar_plot_rect','柱图绘图区必须为四元边界')
    placed=[]
    for group_index,group in enumerate(groups):
        for bar_index,bar in enumerate(group):
            rect=bar.get('rect');runs=bar.get('runs')
            if not isinstance(rect,(list,tuple)) or len(rect)!=4 or runs is None:
                raise FigureError('bar_label_input','每个柱必须显式提供rect和runs',group=group_index,bar=bar_index)
            x0,y0,x1,y1=map(float,rect)
            if not all(math.isfinite(v) for v in (x0,y0,x1,y1)) or x1<=x0 or y1<=y0:
                raise FigureError('bar_rect','柱边界无效',group=group_index,bar=bar_index,rect=rect)
            measured=measure(runs)
            probe=position_text(measured,(x0+x1)/2,0,align='center',rotation=rotation)
            h=probe['bbox'][3]-probe['bbox'][1]
            position=position_text(measured,(x0+x1)/2,y0-ink_gap_pt-h/2,align='center',rotation=rotation)
            bbox=position['bbox']
            if bbox[0] < plot_rect[0]-1e-6 or bbox[2] > plot_rect[2]+1e-6 or bbox[1] < plot_rect[1]-1e-6:
                raise FigureError('bar_label_outside_plot','柱顶标签超出绘图区',group=group_index,bar=bar_index,bbox=bbox)
            placed.append({'group':group_index,'bar':bar_index,'runs':runs,
                           'measurement':measured,'position':position,'bar_rect':[x0,y0,x1,y1]})
    ordered=sorted(placed,key=lambda item:item['position']['bbox'][0])
    separations=[]
    for left,right in zip(ordered,ordered[1:]):
        sep=right['position']['bbox'][0]-left['position']['bbox'][2]
        separations.append(sep)
        if sep < min_horizontal_gap_pt-1e-6:
            raise FigureError('bar_label_collision','柱顶标签横向净距不足',actual=sep,required=min_horizontal_gap_pt)
    gaps=[item['bar_rect'][1]-item['position']['bbox'][3] for item in placed]
    return placed, {'count':len(placed),'required_ink_gap_pt':ink_gap_pt,
                    'actual_ink_gaps_pt':gaps,
                    'required_horizontal_gap_pt':min_horizontal_gap_pt,
                    'minimum_horizontal_gap_pt':min(separations) if separations else None}


def tick_content(tick, base_size_pt=8):
    """A numeric component plus an explicitly verified suffix, never guessed.

    The original spelling is retained in `text`. A scientific prefix on a
    tick is NOT silently interpreted as an axis-unit conversion.
    `power10` supplies a verified integer exponent; only matching explicit
    power notation is accepted, never a guessed decimal-to-log conversion.
    """
    if 'scientific' in tick:
        from .scientific_text import power_of_ten
        source=tick['scientific']
        coefficient,exponent=source['coefficient'],source['exponent']
        compact=''.join(str(tick['text']).split()).replace('−','-')
        if compact!=f'{coefficient}×10{exponent}':
            raise FigureError('tick_scientific_source_mismatch','科学计数刻度必须与原始尾数和上标一致')
        runs=power_of_ten(exponent,base_size_pt=base_size_pt)
        runs[0]['text']=group_number(coefficient)+'×10'
        runs[1]['script']='superscript'
        return runs
    if tick.get('categorical') is True:
        return tick['text']
    raw=str(tick['text'])
    if 'power10' in tick:
        from .scientific_text import power_of_ten
        if 'number' in tick or 'suffix' in tick:
            raise FigureError('tick_semantics_conflict','十的幂刻度不能同时声明数值后缀')
        runs=power_of_ten(tick['power10'],base_size_pt=base_size_pt)
        exponent=runs[1]['text']
        superscript=exponent.translate(str.maketrans('-0123456789','⁻⁰¹²³⁴⁵⁶⁷⁸⁹'))
        if raw not in {'10'+superscript,'10^'+exponent,'10^'+exponent.replace('-','−')}:
            raise FigureError('tick_power10_mismatch','刻度原文与显式确认的十的幂指数不一致',text=raw)
        return runs
    if 'number' not in tick:
        return group_number(raw)
    number=str(tick['number']);suffix=tick.get('suffix','')
    if not isinstance(suffix,str) or number+suffix != raw:
        raise FigureError('tick_component_mismatch','刻度数值部分和后缀必须与原文字完全一致',text=raw)
    group_number(number)  # Strict validation; no parsing through float.
    return [{'text':number,'role':'number'},{'text':suffix,'role':'suffix'}]


def choose_tick_rotation(positions,measurements,gap):
    """Preserve all tick anchors and rotate labels if horizontal text cannot fit."""
    for rotation in (0,90):
        boxes=sorted((position_text(m,x,0,rotation=rotation)['bbox'] for x,m in zip(positions,measurements)),key=lambda box:box[0])
        if all(right[0]-left[2]>=gap-.1 for left,right in zip(boxes,boxes[1:])):return rotation
    raise FigureError('chart_tick_spacing','刻度文字在现有字号和栏宽下无法满足间距')


def _inside_legend_corner(plot: list[float], width: float, height: float,
                          points: list[list[list[float]]], clearance: float, *, occupancy=None) -> tuple[float, float]:
    obstacles = occupancy if occupancy is not None else [(line,clearance) for line in points]
    x0, y0, x1, y1 = plot
    candidates = [(x1-width-4, y0+5), (x0+4, y0+5),
                  (x1-width-4, y1-height-5), (x0+4, y1-height-5)]
    safe = [x0+STROKE,y0+STROKE,x1-STROKE,y1-STROKE]
    for x, y in candidates:
        box = [x, y, x+width, y+height]
        if contains(safe, box) and not any(
            segment_hits(a, b, box, pad) for line, pad in obstacles for a, b in zip(line, line[1:])
        ):
            return x, y
    raise FigureError('legend_must_be_inside', '四个图内角落都放不下或会挡住数据。请试缩短图例措辞、分行或增加绘图区留白，保留 8 pt 起排。')


def _opaque_legend_occupancy(path, frame, axes_id, series_ids, protected, reference_ids):
    """Allow explicit, source-verified reference lines under an opaque legend."""
    from .assets import NS, XLINK, element, svg_root
    from .ingest_native import simple_path_points

    root = svg_root(path)
    axes = element(root, axes_id)
    remaining = list(protected)
    for ident in reference_ids:
        group = element(root, ident)
        paths = group.findall('s:path', NS)
        if (ident not in series_ids or group.getparent() != axes or len(group) != 1
                or len(paths) != 1 or any(node.get('transform') for node in (paths[0], group, *group.iterancestors()))):
            raise FigureError('legend_reference_binding', '图例可遮盖线须绑定原绘图区内无标记的参考线', group=ident)
        node = paths[0]
        style = dict(token.split(':', 1) for token in node.get('style','').split(';') if ':' in token)
        points = simple_path_points(node.get('d'))
        dash = style.get('stroke-dasharray', node.get('stroke-dasharray','none')).strip()
        spans = False
        if len(points) == 2:
            for axis in (0, 1):
                constant = 1-axis
                start, end = sorted(point[axis] for point in points)
                spans |= (abs(start-frame[axis]) <= .001 and abs(end-frame[axis+2]) <= .001
                          and points[0][constant] == points[1][constant]
                          and frame[constant]+.001 < points[0][constant] < frame[constant+2]-.001)
        if (not spans or dash in ('', 'none') or style.get('fill', node.get('fill')) != 'none'
                or style.get('stroke', node.get('stroke')) in (None, 'none') or remaining.count(points) != 1):
            raise FigureError('legend_reference_geometry', '仅允许遮盖贯通绘图区、无标记且与边框分离的参考虚线', group=ident)
        remaining.remove(points)

    # SVG markers are <use> instances, so they are absent from the path list.
    # Use conservative control-point bounds (including the final stroke pad).
    marker_obstacles = []
    import re
    number = r'[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?'
    marker_boxes = {}
    for ident in dict.fromkeys(series_ids):
        for marker in element(root, ident).findall('.//s:use', NS):
            href = marker.get(XLINK, marker.get('href',''))
            if href not in marker_boxes:
                definition = element(root, href.removeprefix('#'))
                data = definition.get('d','')
                values = list(map(float,re.findall(number,data)))
                commands = re.sub(number,'',data)
                if (not href.startswith('#') or not values or len(values)%2
                        or re.search(r'[^MLCQZz,\s]',commands) or definition.get('transform')):
                    raise FigureError('legend_marker_geometry', '无法证明源数据标记占位', group=ident)
                marker_boxes[href] = (min(values[::2]), min(values[1::2]), max(values[::2]), max(values[1::2]))
            if any(node.get('transform') for node in (marker, *marker.iterancestors())):
                raise FigureError('legend_marker_geometry', '无法证明带变换的源数据标记占位', group=ident)
            x,y = float(marker.get('x','0')),float(marker.get('y','0'))
            l,t,r,b = marker_boxes[href]
            # A horizontal segment with expanded clearance protects the entire marker box.
            marker_obstacles.append(([[x+l,y+(t+b)/2],[x+r,y+(t+b)/2]],(b-t)/2))
    return [(line,0) for line in remaining]+marker_obstacles


def chart(spec,reg,size,assets,root,*,outside_headroom=0,auto_fallback=False):
    placement_request = spec.get('legend_placement')
    if placement_request == 'above' or (placement_request == 'outside-top' and spec.get('source_kind') not in ('pdf', 'svg')):
        raise FigureError('legend_must_be_inside', '请把图例放在绘图区内，先试空角和分行；空间不足时调整绘图区留白。')
    if 'panels' in spec:
        if spec.get('panel_delivery') != 'combined-approved':
            raise FigureError('split_chart_panels', '多子图请按 (a)、(b)… 拆成独立图件，各保留分图题，并为每个子图输出一份 PDF。仅在明确批准合并时，填写 panel_delivery=combined-approved。')
        from .chart_panels import compose_chart_panels
        return compose_chart_panels(spec,reg,size,assets,root,chart)
    s=Scene(reg,size);s.template='chart-'+spec['source_kind'];path=resolve_source(root,spec['source'])
    categorical_x=spec.get('x_title') is None and spec['source_kind']=='svg' and spec.get(
        'ingest_provenance',{}).get('categorical_x_without_title') is True
    if categorical_x and not all(tick.get('categorical') is True for tick in spec['x_ticks']):
        raise FigureError('svg_untitled_numeric_axis','仅登记为无轴题的分类轴可省略横轴题')
    from .axis_units import validate_chart_axis_title
    for axis in (('y',) if categorical_x else ('x','y')):
        validate_chart_axis_title(spec[axis+'_title'], axis)
    if spec['source_kind'] == 'pdf':
        import pymupdf
        with pymupdf.open(path) as source:
            if len(source) > 1 and (type(spec.get('page')) is not int or not 0 <= spec['page'] < len(source)
                                    or not spec.get('plot_title')):
                raise FigureError('split_chart_source_pdf', '原图 PDF 含多页。请为每个子图建立独立图件，填写源页 page（从 0 开始）和带分图编号的 plot_title，再分别输出 PDF。', pages=len(source))
    entries=spec.get('series')
    if not isinstance(entries,list):raise FigureError('legend_series','图例系列须为数组')
    if any(e.get('line_style') not in (None,'dashed') for e in entries):raise FigureError('svg_series_style_unsupported','不支持的系列线型')
    if spec.get('source_kind')!='svg' and any(e.get('line_style') for e in entries):raise FigureError('svg_series_style_unsupported','线型调整仅支持已绑定的SVG系列')
    no_legend=not entries
    if no_legend:
        review=spec.get('legend_review',{})
        if not isinstance(review,dict) or review.get('present') is not False or review.get('source_sha256')!=digest_file(path) or not isinstance(review.get('reason'),str) or not review['reason'].strip():
            raise FigureError('legend_absence_review','无图例须绑定当前源文件及明确核对依据')
        if spec.get('masks') or spec.get('approved_empty_regions'):
            raise FigureError('no_legend_mask','无图例不能清除图例区域或遮盖曲线')
        if spec['source_kind']=='svg' and (not isinstance(spec.get('series_source_groups'),list) or not spec['series_source_groups']):
            raise FigureError('svg_series_identity','无图例时仍须绑定原始曲线系列')
    if spec['source_kind']=='registered-outline-svg':
        from .source_outline_chart import validate_chart_spec
        validate_chart_spec(path,spec)
    clip=spec['plot_clip'];srcw=clip[2]-clip[0];srch=clip[3]-clip[1]
    pw=float(spec.get('plot_width_pt',180));scale=pw/srcw
    if spec['source_kind']=='registered-outline-svg':
        frame=spec['axis_frame_source'];scale=pw/(frame[2]-frame[0]);pw=srcw*scale
    ph=srch*scale
    from .chart_bar_bindings import bind_bar_labels
    bar_rows,sections=bind_bar_labels(spec,Path(root))
    yms=[reg.measure(tick_content(v,size),size) for v in spec['y_ticks']]
    xms=[reg.measure(tick_content(v,size),size) for v in spec['x_ticks']]
    # Reflow the complete tick row when horizontal ink overlaps. Use the
    # existing native quarter-turn renderer; this is not source-angle recovery.
    ordered=sorted((v['position']*scale,position_text(m,0,0)['bbox'][2]-position_text(m,0,0)['bbox'][0])
                   for v,m in zip(spec['x_ticks'],xms))
    min_gap=spec.get('x_tick_min_gap_pt',0.0)
    if isinstance(min_gap,bool) or not isinstance(min_gap,(int,float)) or not math.isfinite(min_gap) or min_gap<0:
        raise FigureError('x_tick_min_gap','刻度最小净距须为非负有限数',value=min_gap)
    horizontal_gaps=[b[0]-b[1]/2-(a[0]+a[1]/2) for a,b in zip(ordered,ordered[1:])]
    xrotation=90 if any(g<min_gap for g in horizontal_gaps) else 0
    if categorical_x and (xrotation or spec.get('prefer_tilt_after_column_reflow')):
        tilted=[position_text(m,0,0,align='right',rotation=45,rotated_ink=reg.rotated_ink_bounds(m,45))['bbox'] for m in xms]
        gaps=[(b['position']-a['position'])*scale+right[0]-left[2]
              for a,b,left,right in zip(spec['x_ticks'],spec['x_ticks'][1:],tilted,tilted[1:])]
        if all(g>=min_gap for g in gaps):
            xrotation=45
    xbounds=[position_text(m,0,0,align='right' if xrotation==45 else 'center',rotation=xrotation,
                           rotated_ink=reg.rotated_ink_bounds(m,xrotation) if xrotation%90 else None)['bbox']
             for m in xms]
    xwidths=[b[2]-b[0] for b in xbounds]
    xheights=[b[3]-b[1] for b in xbounds]
    tick_rotation=xrotation;x_widths=xwidths;x_heights=xheights
    tick_len=float(spec.get('tick_length_source_units',0))*scale
    # Mandatory formatting precedes ALL measurement and capacity decisions.
    xtitlem={'height':0} if categorical_x else reg.measure(normalize_axis_title(spec['x_title']),size)
    titlem=reg.measure(normalize_axis_title(spec['y_title']),size)
    left=max(float(spec.get('left_margin_pt',0)),max(m['width'] for m in yms)+titlem['height']+TICK_CLEARANCE+LABEL_CLEARANCE+2+tick_len+STROKE/2)
    top=max(m['height']/2 for m in yms)+1
    if bar_rows:top=max(top,max(reg.measure(row.text,size,role='numeric-value')['width'] for row in bar_rows)+2*size/8+2)
    if spec.get('figure_title'):
        tm=reg.measure(spec['figure_title'],size);tb=spec['title_source_bbox']
        top=max(top,1+tm['height']/2-((tb[1]+tb[3])/2-clip[1])*scale)
    bottom=25.;right=3.;x0=left;y0=top+outside_headroom
    # SVG tick endpoints must be identified in source units, not guessed from frame.
    tick_len=float(spec.get('tick_length_source_units',0))*scale
    tick_gap=TICK_CLEARANCE if spec.get('restore_verified_tick_stubs') else TICK_CLEARANCE+STROKE/2
    axis=spec.get('axis_frame_source',clip)
    x_tick_edge=y0+(axis[3]-clip[1])*scale+tick_len+tick_gap
    y_tick_edge=x0+(axis[0]-clip[0])*scale-tick_len-tick_gap
    # Keep source tick x anchors. If the lower-left labels collide, move the
    # x-label ROW outward just enough rather than shrinking 8pt or moving data.
    original_x_tick_edge=x_tick_edge
    corner_gap=float(spec.get('corner_tick_clearance_pt',2.*size/8))
    if not math.isfinite(corner_gap) or corner_gap<0:raise FigureError('corner_tick_clearance','角部刻度净距必须非负且有限')
    for xv,xwidth in zip(spec['x_ticks'],xwidths):
        xx=x0+(xv['position']-clip[0])*scale
        xl,xr=xx-xwidth/2,xx+xwidth/2
        for yv,ym in zip(spec['y_ticks'],yms):
            if xl<y_tick_edge and xr>y_tick_edge-ym['width']:
                yy=y0+(yv['position']-clip[1])*scale
                x_tick_edge=max(x_tick_edge,yy+ym['height']/2+corner_gap)
    verified_annotations=source_annotations(spec,Path(root))
    replaced_groups=[row['source_text_group'] for row in spec.get('source_annotations',[])]
    dashed=[v['source_group'] for v in entries if v.get('line_style')=='dashed']
    if spec['source_kind']=='registered-outline-svg':
        a=assets.registered_outline_chart(path,spec['outline_chart_registration'])
    elif spec['source_kind']=='svg':
        if not dashed and len(entries)==2 and all(entry.get('source_groups',[entry['source_group']])==[entry['source_group']] for entry in entries):
            from .assets import indistinct_solid_pair
            dashed=indistinct_solid_pair(path,[v['source_group'] for v in entries])
        source_groups=spec['series_source_groups'] if no_legend else [group for entry in entries for group in entry.get('source_groups',[entry['source_group']])]
        if not no_legend:
            source_groups += spec.get('source_unlabeled_series',[])
        title_ref=spec.get('ingest_provenance',{}).get('plot_title_ref')
        if title_ref is not None and spec.get('plot_title'):
            replaced_groups=[*replaced_groups,title_ref]
        a=assets.svg_chart(path,spec['axes_id'],clip,source_groups,spec.get('legend_source_id'),dashed_series=dashed,replaced_text_groups=replaced_groups)
    elif spec['source_kind']=='raster':
        a=assets.raster(path,clip,masks=spec.get('masks'),approved_empty_regions=spec.get('approved_empty_regions'))
    elif spec['source_kind']=='pdf':a=assets.pdf(path,spec.get('page',0),clip)
    else:raise FigureError('chart_source_kind','未知曲线来源类型')
    if no_legend and spec['source_kind']=='svg' and a.audit.get('geometry_before')==digest_json([]):
        raise FigureError('svg_series_empty','无图例时原始系列必须包含可核验的曲线几何')
    s.embed('plot',a,[x0,y0,x0+pw,y0+ph])
    bar_layout=None
    if bar_rows:
        mapped=[{'rect':[x0+(r.rect[0]-clip[0])*scale,y0+(r.rect[1]-clip[1])*scale,x0+(r.rect[2]-clip[0])*scale,y0+(r.rect[3]-clip[1])*scale],'runs':r.text} for r in bar_rows]
        measure=lambda value:reg.measure(group_number(value),size,role='numeric-value')
        kwargs={'ink_gap_pt':2*size/8,'plot_rect':[x0,1,x0+pw,y0+ph],'min_horizontal_gap_pt':2*size/8}
        try:placed,bar_proof=place_bar_top_labels([mapped],measure,**kwargs);bar_rotation=0
        except FigureError as error:
            if error.code!='bar_label_collision':raise
            placed,bar_proof=place_bar_top_labels([mapped],measure,rotation=90,**kwargs);bar_rotation=90
        for row,placement in zip(bar_rows,placed):
            bbox=placement['position']['bbox'];s.text(row.id,row.text,(bbox[0]+bbox[2])/2,(bbox[1]+bbox[3])/2,role='numeric-value',rotation=bar_rotation)
        bar_layout={'count':len(bar_rows),'rotation':bar_rotation,'bindings':[{**binding,'source_text':row.text,'source_bar_rect':list(row.rect)} for binding,row in zip(spec['bar_labels'],bar_rows)],'section_bindings':[{'id':ident,'source_text':text,'source_anchor':list(anchor),'text_group':binding['text_group']} for binding,(ident,text,anchor) in zip(spec.get('section_labels',[]),sections)],'layout':bar_proof}
    if sections:
        bar_tops=[t['position']['bbox'][1] for t in s.texts if any(t['id']==r.id for r in bar_rows)]
        if not bar_tops:raise FigureError('bar_binding','区段标题需要已绑定柱顶文字')
        for ident,text,anchor in sections:
            measured=reg.measure(text,size)
            s.text(ident,text,x0+(anchor[0]-clip[0])*scale,min(bar_tops)-LABEL_CLEARANCE-measured['height']/2,align='left')
    annotations=source_annotations(spec,root)
    annotation_right=place_source_annotations(s,annotations,clip,scale,x0,y0)
    right=max(right,annotation_right-x0-pw+2)
    # Restore clipped outward tick stubs ONLY when verified in the SVG source.
    if spec.get('restore_verified_tick_stubs'):
        if spec['source_kind']!='svg' or not spec.get('tick_source_evidence') or tick_len<=0:
            raise FigureError('tick_source_identity','重建刻线需要SVG源坐标与明确证据')
        for i,v in enumerate(spec['x_ticks']):
            x=x0+(v['position']-clip[0])*scale;y=y0+(axis[3]-clip[1])*scale
            s.line('source-xtick-'+str(i),[[x,y],[x,y+tick_len]])
        for i,v in enumerate(spec['y_ticks']):
            x=x0+(axis[0]-clip[0])*scale;y=y0+(v['position']-clip[1])*scale
            s.line('source-ytick-'+str(i),[[x,y],[x-tick_len,y]])
    for i,v in enumerate(spec['x_ticks']):
        pos=x0+(v['position']-clip[0])*scale
        s.text('xtick'+str(i),tick_content(v,size),pos,x_tick_edge+xheights[i]/2,align='right' if xrotation==45 else 'center',rotation=xrotation,role='axis-category' if v.get('categorical') else 'axis-tick')
    for i,v in enumerate(spec['y_ticks']):
        pos=y0+(v['position']-clip[1])*scale
        s.text('ytick'+str(i),tick_content(v,size),y_tick_edge,pos,align='right',role='axis-category' if v.get('categorical') else 'axis-tick')
    for axis_name in ('x','y'):
        ordered=sorted(range(len(spec[axis_name+'_ticks'])),key=lambda i:spec[axis_name+'_ticks'][i]['position'])
        s.annotation_clearance_checks.extend({'kind':'ticks','first_id':f'{axis_name}tick{a}',
            'second_id':f'{axis_name}tick{b}','target_pt':2.,'reason':None} for a,b in zip(ordered,ordered[1:]))
    s.annotation_clearance_checks.extend({'kind':'ticks','first_id':f'xtick{i}','second_id':f'ytick{j}',
        'target_pt':2.,'reason':None} for i in range(len(spec['x_ticks'])) for j in range(len(spec['y_ticks'])))
    xtitle_top=x_tick_edge+max(xheights)+(0 if categorical_x else LABEL_CLEARANCE)
    if not categorical_x:
        s.text('xtitle',spec['x_title'],x0+((axis[0]+axis[2])/2-clip[0])*scale if spec['source_kind']=='registered-outline-svg' else x0+pw/2,xtitle_top+xtitlem['height']/2,role='axis-title')
        s.axis_label_gap_checks.append(
            {'title_id':'xtitle','tick_ids':[f'xtick{i}' for i in range(len(spec['x_ticks']))],'gap_pt':LABEL_CLEARANCE,'side':'bottom'})
    # The title's rotated ink height is the unrotated width.
    s.text('ytitle',spec['y_title'],y_tick_edge-max(m['width'] for m in yms)-LABEL_CLEARANCE-titlem['height']/2,y0+((axis[1]+axis[3])/2-clip[1])*scale if spec['source_kind']=='registered-outline-svg' else y0+ph/2,rotation=90,role='axis-title')
    s.axis_label_gap_checks.append(
        {'title_id':'ytitle','tick_ids':[f'ytick{i}' for i in range(len(spec['y_ticks']))],'gap_pt':LABEL_CLEARANCE,'side':'left'})
    if spec.get('restore_verified_tick_stubs'):
        s.axis_tick_gap_checks.extend({'path_id':f'source-ytick-{i}','text_id':f'ytick{i}',
                                       'side':'left','gap_pt':TICK_CLEARANCE} for i in range(len(spec['y_ticks'])))
        if abs(x_tick_edge-original_x_tick_edge)<.15:
            s.axis_tick_gap_checks.extend({'path_id':f'source-xtick-{i}','text_id':f'xtick{i}',
                                           'side':'bottom','gap_pt':TICK_CLEARANCE} for i in range(len(spec['x_ticks'])))
        else:s.notes.append({'code':'axis_tick_corner_exception','message':'角部避让使横轴刻度文字位置改变，需复核净距。'})
    else:
        s.notes.append({'code':'axis_tick_source_unverified','message':'源图刻度线端未绑定核验，不能据布局参数认定刻度净距通过。'})
    if spec.get('figure_title'):
        box=spec['title_source_bbox']
        s.text('figure-title',spec['figure_title'],x0+((box[0]+box[2])/2-clip[0])*scale,
               y0+((box[1]+box[3])/2-clip[1])*scale,role='figure-title')
    if no_legend:
        for axis_name in ('x','y'):
            notice=precision_notice(axis_name,[plain_content(tick['text']) for tick in spec[axis_name+'_ticks']])
            if notice:s.notes.append(notice)
        s.layout_evidence={'plot_width_pt':pw,'plot_height_pt':ph,'source_crop':clip,'scale':scale,
                           'legend_review':dict(spec['legend_review']),'legend_bindings':[],'legend_placement':'none','legend_frame':False,'legend_background_audit':None,
                           'source_annotation_bindings':spec.get('source_annotations',[]),
                           'axis_mapping':'original image/SVG positions, not inferred numeric spacing',
                           'axis_title_normalization':{key:axis_title_evidence(spec[key]) for key in ('x_title','y_title') if not (categorical_x and key=='x_title')},
                           'numeric_labels':[{'source':v['text'],'display':m['text']} for v,m in zip(spec['x_ticks']+spec['y_ticks'],xms+yms)],
                           'corner_tick_adjustment_pt':x_tick_edge-original_x_tick_edge,'x_tick_rotation':tick_rotation,
                           'axis_clearance_pt':{'tick':TICK_CLEARANCE,'title':LABEL_CLEARANCE,'source_tick_length':tick_len,'axis_frame_source':axis,'source_evidence':spec.get('tick_source_evidence')}}
        if bar_layout:s.layout_evidence['source_bar_labels']=bar_layout
        for key,ev in s.layout_evidence['axis_title_normalization'].items():
            if ev['status']=='semantic_review_needed':
                s.notes.append({'code':'axis_unit_semantics_pending','axis':key,'source':ev['source'],'message':'未知括号内容未按单位改写；需核对语义，不宣称全量轴单位通过'})
        if spec.get('tick_length_source_units') is None:
            s.notes.append({'code':'tick_endpoint_verification_pending','message':'未声明独立刻线长度，仅按给定轴框锚点；需核对真实刻线端点'})
        content_right=max(x0+pw+right,max(t['position']['bbox'][2] for t in s.texts)+1)
        return finish_chart_title(s,content_right,xtitle_top+xtitlem['height']+1,spec.get('plot_title'))
    columns=1;column_offsets=(0.,)
    requested_placement=spec.get('legend_placement','upper-right')
    source_has_curve_geometry=spec['source_kind'] in ('svg','pdf') and bool(spec.get('protected_path_points'))
    if requested_placement=='outside-top' and spec['source_kind']=='pdf' and not source_has_curve_geometry:
        raise FigureError('legend_inside_evidence_missing','外移前须用源 PDF 曲线路径实测图内容量；请绑定源曲线或指定已核对的图内安全区域')
    try_inside=(requested_placement=='auto-inside' or (requested_placement=='outside-top'
                and spec['source_kind']=='pdf' and source_has_curve_geometry and not outside_headroom))
    if not try_inside and requested_placement!='outside-top':
        entries=spec['series'];ids=[e['id'] for e in entries]
        if len(ids)!=len(set(ids)):raise FigureError('legend_duplicate_series','图例系列ID重复')
        if entries:
            s.notes.append({'code':'legend_marker_alignment_unverified',
                            'message':'图例样例保留源素材；若含点或方块，是否居中需人工复核。'})
            labelms=[reg.measure(e['label'],size) for e in entries]
            swatches=[]
            for e in entries:
                if spec['source_kind']=='registered-outline-svg':a=assets.registered_outline_chart(path,spec['outline_chart_registration'],swatch_id=e['id'])
                elif spec['source_kind']=='svg':a=assets.svg_swatch(path,e['swatch_group'],e['swatch_clip'],dashed=e['source_group'] in dashed)
                elif spec['source_kind']=='raster':a=assets.raster(path,e['swatch_clip'],swatch=True)
                else:
                    a=assets.pdf(path,spec.get('page',0),e['swatch_clip'])
                swatches.append(a)
            samplew=max((a.rect[2]-a.rect[0])*scale for a in swatches)
            framed=spec.get('legend_frame',False)
            if not isinstance(framed,bool):raise FigureError('legend_frame_type','legend_frame必须为布尔值')
            pad=float(spec.get('legend_padding_pt',(2.7*size/8+STROKE/2) if framed else 0.))
            if not math.isfinite(pad) or pad<0:raise FigureError('legend_padding','图例内边距必须非负且有限')
            if framed and pad+1e-6<2.7*size/8+STROKE/2:
                raise FigureError('legend_padding','图例框到内容的上下净距不足；请恢复默认内边距或改用实测能容纳的图内位置')
            pad_x=PAD_X*size/8+STROKE/2 if framed else 0.
            sgap=3.*size/8
            ink=[position_text(m,0,0)['bbox'] for m in labelms]
            swatch_heights=[(a.rect[3]-a.rect[1])*scale for a in swatches]
            row_top=[min(b[1],-h/2) for b,h in zip(ink,swatch_heights)]
            row_bottom=[max(b[3],h/2) for b,h in zip(ink,swatch_heights)]
            centers=[pad-row_top[0]]
            for i in range(1,len(entries)):
                ink_step=ink[i-1][3]-ink[i][1]+3.*size/8
                swatch_step=(swatch_heights[i-1]+swatch_heights[i])/2
                centers.append(centers[-1]+max(ink_step,swatch_step))
            lw=2*pad_x+samplew+sgap+max(m['width'] for m in labelms)
            lh=centers[-1]+row_bottom[-1]+pad
            placement=spec.get('legend_placement','upper-right')
            if placement=='upper-right':lx=x0+pw-lw-4;ly=y0+5
            elif placement=='lower-right':lx=x0+pw-lw-4;ly=y0+ph-lh-5
            elif placement=='registered-source-region':
                if spec['source_kind']!='registered-outline-svg':raise FigureError('legend_source_binding','该位置需原图元登记')
                region=spec['legend_safe_region'];original=spec['legend_original_region']
                lx=x0+(original[0]-clip[0])*scale;ly=y0+(original[1]-clip[1])*scale
                capacity=[lx,ly,x0+(region[2]-clip[0])*scale,y0+(original[3]-clip[1])*scale]
                # Only the approved width may grow. Never silently move or heighten the legend.
                if not contains(capacity,[lx,ly,lx+lw,ly+lh]):
                    raise FigureError('legend_source_region_capacity','8pt实测图例超出原高度或明确允许的宽度；不自动迁移或降字号',required=[lw,lh],capacity=capacity)
                lh=(original[3]-original[1])*scale
            elif placement=='source-region':
                region=spec['legend_safe_region'];lx=x0+(region[2]-clip[0])*scale-lw-1;ly=y0+(region[1]-clip[1])*scale+1
            else:raise FigureError('legend_placement','未知图例位置')
            legendbox=[lx,ly,lx+lw,ly+lh]
            if placement in ('upper-right','lower-right') and not contains([x0,y0,x0+pw,y0+ph],legendbox):
                raise FigureError('legend_inside_capacity','图例框超出绘图区；请试排图内多列或另一个安全位置，勿挤压文字')
            if spec['source_kind']=='raster' and placement!='outside-top':
                if placement!='source-region':raise FigureError('raster_legend_move','位图图例只允许放入已核对的原始安全区域')
                r=spec['legend_safe_region'];safe=[x0+(r[0]-clip[0])*scale,y0+(r[1]-clip[1])*scale,x0+(r[2]-clip[0])*scale,y0+(r[3]-clip[1])*scale]
                if not contains(safe,legendbox):raise FigureError('legend_safe_region_capacity','真实文字排版后图例放不进已核对的安全区域',legend=legendbox,safe=safe)
            else:
                # Optional occupancy lines come from original SVG path coordinates, NOT reconstructed data.
                for line in spec.get('protected_path_points',[]):
                    pts=[[x0+(x-clip[0])*scale,y0+(y-clip[1])*scale] for x,y in line]
                    if any(segment_hits(a,b,legendbox,3*scale) for a,b in zip(pts,pts[1:])):
                        raise FigureError('legend_curve_collision','图例与原始曲线路径重叠')
            if spec['source_kind']=='registered-outline-svg':
                for box in spec['protected_ink_boxes']:
                    mapped=[x0+(box[0]-clip[0])*scale,y0+(box[1]-clip[1])*scale,x0+(box[2]-clip[0])*scale,y0+(box[3]-clip[1])*scale]
                    if mapped[0]<legendbox[2] and mapped[2]>legendbox[0] and mapped[1]<legendbox[3] and mapped[3]>legendbox[1]:
                        raise FigureError('legend_curve_collision','登记图例与原系列墨迹可能重叠')
            occupancy_evidence=None
            if spec['source_kind']=='raster' and spec.get('verify_legend_background',False):
                gap=float(spec.get('legend_clearance_pt',3.))
                if not math.isfinite(gap) or gap<0:raise FigureError('legend_clearance','图例净距必须非负且有限')
                footprint=[(legendbox[0]-gap-x0)/scale,(legendbox[1]-gap-y0)/scale,
                           (legendbox[2]+gap-x0)/scale,(legendbox[3]+gap-y0)/scale]
                viewport=s.assets[0]['asset']
                with Image.open(io.BytesIO(viewport.data)) as img:
                    q=[max(0,math.floor(footprint[0])),max(0,math.floor(footprint[1])),
                       min(img.width,math.ceil(footprint[2])),min(img.height,math.ceil(footprint[3]))]
                    occupied=img.convert('L').crop(tuple(q)).point(lambda v:255 if v<180 else 0).getbbox()
                if occupied is not None:
                    raise FigureError('legend_background_occupied','图例及其净距范围仍有原图墨迹，禁止覆盖',source_local_rect=q,ink_bbox=occupied)
                occupancy_evidence={'checked':True,'clearance_pt':gap,'source_local_rect_px':q,
                                    'dark_pixel_threshold':180,'occupied':False,
                                    'scope':'post-approved-mask pixel occupancy; source mask semantic safety is reviewed separately'}

            # Figure background patch is explicitly an opaque legend, not an erased data region.
            if framed:
                n=s.shape('legend-frame',legendbox,container=True,width=.5);n['fill']=1.;n['gray']=.75
                s.notes.append({'code':'legend_swatch_ink_review','message':'图例样例沿用源素材裁切边界；需核实裁切边缘是否就是符号真实墨迹，再确认左侧4.5 pt净距。'})
                if len(entries)>1:
                    s.notes.append({'code':'legend_row_spacing_unverified','message':'文字行已按墨迹排布；源样例裁片与固定源区域的真实上下净距仍须人工复核。'})
            for i,(e,m,sw) in enumerate(zip(entries,labelms,swatches)):
                cy=ly+centers[i]
                w=(sw.rect[2]-sw.rect[0])*scale;h=(sw.rect[3]-sw.rect[1])*scale
                s.embed('swatch:'+e['id'],sw,[lx+pad_x+(samplew-w)/2,cy-h/2,lx+pad_x+(samplew+w)/2,cy+h/2],role='legend-swatch')
                s.text('legend:'+e['id'],e['label'],lx+pad_x+samplew+sgap,cy,align='left',owner='legend-frame' if framed else None,role='legend-label')
        else:
            # Explicit series=[] means no legend: do not invent a frame, swatch,
            # background mask or a safe-region requirement for a heatmap.
            placement='none';framed=False;occupancy_evidence=None
    else:
        ids=[e['id'] for e in entries]
        if len(ids)!=len(set(ids)):raise FigureError('legend_duplicate_series','图例系列ID重复')
        labelms=[reg.measure(e['label'],size) for e in entries]
        swatches=[]
        for e in entries:
            if spec['source_kind']=='registered-outline-svg':a=assets.registered_outline_chart(path,spec['outline_chart_registration'],swatch_id=e['id'])
            elif spec['source_kind']=='svg':a=assets.svg_swatch(path,e['swatch_group'],e['swatch_clip'],dashed=e['source_group'] in dashed)
            elif spec['source_kind']=='raster':a=assets.raster(path,e['swatch_clip'],swatch=True)
            else:
                a=assets.pdf(path,spec.get('page',0),e['swatch_clip'])
            swatches.append(a)
        samplew=max((a.rect[2]-a.rect[0])*scale for a in swatches)
        sampleh=max((a.rect[3]-a.rect[1])*scale for a in swatches)
        framed=spec.get('legend_frame',False)
        if not isinstance(framed,bool):raise FigureError('legend_frame_type','legend_frame必须为布尔值')
        pad=float(spec.get('legend_padding_pt',3. if framed else 0.))
        if not math.isfinite(pad) or pad<0:raise FigureError('legend_padding','图例内边距必须非负且有限')
        if framed and pad+1e-6<2.7*size/8+STROKE/2:
            raise FigureError('legend_padding','图例框到内容的上下净距不足；请恢复默认内边距并重新试排')
        pad_x=max(pad,PAD_X*size/8+STROKE/2) if framed else pad
        sgap=3.;rowh=max(max(m['height'] for m in labelms),sampleh)+3
        lw=2*pad_x+samplew+sgap+max(m['width'] for m in labelms);lh=2*pad+len(entries)*rowh-3
        columns=1;column_offsets=(0.,)
        placement='auto-inside' if try_inside else requested_placement
        occupancy=[(line,0) for line in spec.get('protected_path_points',[])]
        reference_ids=spec.get('legend_reference_groups',[])
        if placement=='auto-inside' and reference_ids:
            if (spec['source_kind']!='svg' or not isinstance(reference_ids,list)
                    or not all(isinstance(ident,str) for ident in reference_ids)
                    or len(set(reference_ids))!=len(reference_ids)):
                raise FigureError('legend_reference_binding','参考线须列出互不重复的源 SVG 组 ID')
            occupancy=_opaque_legend_occupancy(path,axis,spec['axes_id'],source_groups,
                                              spec['protected_path_points'],reference_ids)

        def mapped_occupancy():
            for line,pad in occupancy:
                yield ([[x0+(x-clip[0])*scale,y0+(y-clip[1])*scale] for x,y in line],
                       (3+pad)*scale)
        if placement=='auto-inside':
            if not source_has_curve_geometry:raise FigureError('legend_occupancy_missing','自动放置须有源曲线占位证据')
            widths=[samplew+sgap+m['width'] for m in labelms]
            inside_grid=pack_legend_columns(widths,pw-8.-2*pad_x,gap=6.*size/8.)
            columns=inside_grid.columns;column_offsets=inside_grid.offsets
            lw=2*pad_x+inside_grid.width;lh=2*pad+inside_grid.rows*rowh-3
            points=list(mapped_occupancy())
            try:
                lx,ly=_inside_legend_corner([x0,y0,x0+pw,y0+ph],lw,lh,[],3*scale,occupancy=points)
            except FigureError as error:
                if error.code!='legend_must_be_inside':
                    raise
                placement='outside-top'
        elif placement=='upper-right':lx=x0+pw-lw-4;ly=y0+5
        elif placement=='lower-right':lx=x0+pw-lw-4;ly=y0+ph-lh-5
        elif placement=='source-region':
            region=spec['legend_safe_region'];lx=x0+(region[2]-clip[0])*scale-lw-1;ly=y0+(region[1]-clip[1])*scale+1
        elif placement!='outside-top':raise FigureError('legend_placement','未知图例位置')
        if placement=='outside-top':
            grid=pack_legend_columns([samplew+sgap+m['width'] for m in labelms],x0+pw+right-2*pad_x,gap=6.*size/8.)
            columns=grid.columns;column_offsets=grid.offsets
            lw=2*pad_x+grid.width;lh=2*pad+grid.rows*rowh-3
            lx=max(0.,(x0+pw+right-lw)/2);ly=y0-lh-LABEL_CLEARANCE
            protected_ids={r.id for r in bar_rows}|{ident for ident,_,_ in sections}
            annotation_tops=[t['position']['bbox'][1] for t in s.texts if t['id'] in protected_ids]
            if annotation_tops:ly=min(ly,min(annotation_tops)-LABEL_CLEARANCE-lh)
            if ly<1 and not outside_headroom:
                return chart(dict(spec,legend_placement='outside-top'),reg,size,assets,root,
                             outside_headroom=1-ly,auto_fallback=try_inside)

        legendbox=[lx,ly,lx+lw,ly+lh]
        protected_ids={r.id for r in bar_rows}|{ident for ident,_,_ in sections}|{r.id for r in annotations}
        require_legend_annotation_clearance(
            legendbox, ((t['id'],t['position']['bbox']) for t in s.texts if t['id'] in protected_ids), size)
        if spec['source_kind']=='raster' and placement!='outside-top':
            if placement!='source-region':raise FigureError('raster_legend_move','位图图例只允许放入已核对的原始安全区域')
            r=spec['legend_safe_region'];safe=[x0+(r[0]-clip[0])*scale,y0+(r[1]-clip[1])*scale,x0+(r[2]-clip[0])*scale,y0+(r[3]-clip[1])*scale]
            if not contains(safe,legendbox):raise FigureError('legend_safe_region_capacity','真实文字排版后图例放不进已核对的安全区域',legend=legendbox,safe=safe)
        else:
            # Optional occupancy lines come from original SVG path coordinates, NOT reconstructed data.
            for pts,clearance in mapped_occupancy():
                if any(segment_hits(a,b,legendbox,clearance) for a,b in zip(pts,pts[1:])):
                    raise FigureError('legend_curve_collision','图例与原始曲线路径重叠')
        occupancy_evidence=None
        if spec['source_kind']=='raster' and spec.get('verify_legend_background',False):
            gap=float(spec.get('legend_clearance_pt',3.))
            if not math.isfinite(gap) or gap<0:raise FigureError('legend_clearance','图例净距必须非负且有限')
            footprint=[(legendbox[0]-gap-x0)/scale,(legendbox[1]-gap-y0)/scale,
                       (legendbox[2]+gap-x0)/scale,(legendbox[3]+gap-y0)/scale]
            viewport=s.assets[0]['asset']
            with Image.open(io.BytesIO(viewport.data)) as img:
                q=[max(0,math.floor(footprint[0])),max(0,math.floor(footprint[1])),
                   min(img.width,math.ceil(footprint[2])),min(img.height,math.ceil(footprint[3]))]
                occupied=img.convert('L').crop(tuple(q)).point(lambda v:255 if v<180 else 0).getbbox()
            if occupied is not None:
                raise FigureError('legend_background_occupied','图例及其净距范围仍有原图墨迹，禁止覆盖',source_local_rect=q,ink_bbox=occupied)
            occupancy_evidence={'checked':True,'clearance_pt':gap,'source_local_rect_px':q,
                                'dark_pixel_threshold':180,'occupied':False,
                                'scope':'post-approved-mask pixel occupancy; source mask semantic safety is reviewed separately'}

        # Figure background patch is explicitly an opaque legend, not an erased data region.
        if framed or placement=='auto-inside' and reference_ids:
            n=s.shape('legend-frame',legendbox,container=True,width=.5 if framed else None);n['fill']=1.;n['gray']=.75
        for i,(e,m,sw) in enumerate(zip(entries,labelms,swatches)):
            column=i%columns;row=i//columns
            column_left=lx+pad_x+column_offsets[column]
            cy=ly+pad+rowh*row+max(m['height'],sampleh)/2
            w=(sw.rect[2]-sw.rect[0])*scale;h=(sw.rect[3]-sw.rect[1])*scale
            s.embed('swatch:'+e['id'],sw,[column_left+(samplew-w)/2,cy-h/2,column_left+(samplew+w)/2,cy+h/2],role='legend-swatch')
            s.text('legend:'+e['id'],e['label'],column_left+samplew+sgap,cy,align='left',owner='legend-frame' if framed else None,role='legend-label')
    s.layout_evidence={'plot_width_pt':pw,'plot_height_pt':ph,'source_crop':clip,'scale':scale,'legend_placement':placement,
                      'axis_mapping':'original image/SVG positions, not inferred numeric spacing',
                      'legend_bindings':[{'series_id':e['id'],'source_group':e.get('source_group'),'swatch':e.get('swatch_group',e.get('swatch_clip')),'label':e['label']} for e in entries]}
    if bar_layout:s.layout_evidence['source_bar_labels']=bar_layout
    s.layout_evidence['axis_title_normalization']={key:axis_title_evidence(spec[key]) for key in ('x_title','y_title') if not (categorical_x and key=='x_title')}
    for key,ev in s.layout_evidence['axis_title_normalization'].items():
        if ev['status']=='semantic_review_needed':
            s.notes.append({'code':'axis_unit_semantics_pending','axis':key,'source':ev['source'],'message':'未知括号内容未按单位改写；需核对语义，不宣称全量轴单位通过'})
    s.layout_evidence['numeric_labels']=[{'source':v['text'],'display':m['text']} for v,m in zip(spec['x_ticks']+spec['y_ticks'],xms+yms)]
    for axis in ('x','y'):
        note=precision_notice(axis,[plain_content(v['text']) for v in spec[axis+'_ticks']])
        if note:s.notes.append(note)
    s.layout_evidence['corner_tick_adjustment_pt']=x_tick_edge-original_x_tick_edge
    s.layout_evidence['x_tick_rotation']=tick_rotation
    s.layout_evidence['x_tick_layout']={'rotation_degrees':xrotation,
        'reason':('horizontal-gap-below-minimum' if min_gap>0 else 'measured-horizontal-overlap') if xrotation else 'horizontal-ink-fits',
        'minimum_horizontal_gap_pt':min_gap,
        'measured_horizontal_gap_pt':round(min(horizontal_gaps),3) if horizontal_gaps else None,
        'source_anchors_preserved':True,'source_angle_preservation_claim':False}
    if try_inside and placement=='auto-inside':
        s.layout_evidence['legend_corner']=('upper-' if math.isclose(ly,y0+5) else 'lower-')+('right' if math.isclose(lx,x0+pw-lw-4) else 'left')
        if reference_ids:
            s.layout_evidence['legend_reference_groups']=reference_ids
    s.layout_evidence['legend_frame']=framed
    s.layout_evidence['source_annotation_bindings']=spec.get('source_annotations',[])
    s.layout_evidence['legend_columns']=columns
    s.layout_evidence['legend_rows']=math.ceil(len(entries)/columns)
    s.layout_evidence['legend_layout_priority']='inside-with-outside-fallback' if try_inside or auto_fallback else 'explicit'
    s.layout_evidence['legend_background_audit']=occupancy_evidence
    s.layout_evidence['axis_clearance_pt']={'tick':TICK_CLEARANCE,'title':LABEL_CLEARANCE,'source_tick_length':tick_len,'axis_frame_source':axis,'source_evidence':spec.get('tick_source_evidence')}
    if spec.get('tick_length_source_units') is None:
        s.notes.append({'code':'tick_endpoint_verification_pending','message':'未声明独立刻线长度，仅按给定轴框锚点；需核对真实刻线端点'})
    # End labels stay anchored to source ticks; the canvas must include their
    # measured overhang instead of assuming a fixed 3pt right margin is enough.
    content_right=max(x0+pw+right,max(t['position']['bbox'][2] for t in s.texts)+1.)
    return finish_chart_title(s,content_right,xtitle_top+xtitlem['height']+1,spec.get('plot_title'))
