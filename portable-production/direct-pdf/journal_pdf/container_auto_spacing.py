"""Review likely direct framed children; geometry does not prove semantics."""
from __future__ import annotations
import math
from .common import FigureError
from .editorial import COMPACT_GAP

def parse_container_spacing_exceptions(value):
    if not isinstance(value,list):raise FigureError('container_spacing_exception_invalid','容器间距例外须为数组')
    result=[];seen=set()
    for item in value:
        if (not isinstance(item,dict) or set(item)!={'container','child','side','gap_pt','reason'}
                or not isinstance(item['container'],str) or not item['container']
                or not isinstance(item['child'],str) or not item['child']
                or item['side'] not in ('top','bottom') or isinstance(item['gap_pt'],bool)
                or not isinstance(item['gap_pt'],(int,float)) or not math.isfinite(item['gap_pt']) or item['gap_pt']<0
                or not isinstance(item['reason'],str) or not item['reason'].strip()):
            raise FigureError('container_spacing_exception_invalid','例外须指定容器、方向、实测值与原因')
        key=(item['container'],item['side'])
        if key in seen:raise FigureError('container_spacing_exception_invalid','容器例外重复')
        seen.add(key);result.append(dict(item))
    return result

def _inside(inner,outer):
    a=inner['rect'];b=outer['rect']
    return (a[0]>b[0]+.01 and a[1]>b[1]+.01 and a[2]<b[2]-.01 and a[3]<b[3]-.01)

def audit_automatic_container_spacing(scene, *, source_scaled_frames=()):
    nodes=[n for n in scene.nodes if n.get('kind')=='rectangle' and not n.get('invisible')
           and isinstance(n.get('width'),(int,float)) and n['width']>0]
    result=[];notes=[];issues=[];reference=COMPACT_GAP*scene.size/8;matched=set()
    exceptions={(item['container'],item['side']):item for item in scene.container_spacing_exceptions}
    for container in nodes:
        if not container.get('container'):continue
        inside=[n for n in nodes if n is not container and _inside(n,container)]
        direct=[n for n in inside if not any(other is not n and _inside(n,other) for other in inside)]
        stage_members = scene.measurement_groups.get(container['id'] + ':members')
        if scene.template == 'bounded-measured-stage-grid' and stage_members:
            member_ids = set(stage_members['nodes'])
            direct = [n for n in scene.nodes if n['id'] in member_ids and not n.get('invisible')]
        else:
            stage_members = None
        if not direct:continue
        outer=container['rect'];outer_half=container['width']/2
        titles=[t for t in scene.texts if t.get('owner')==container['id']]
        dividers=[
            p for p in scene.paths if not p['arrow'] and len(p['points'])==2
            and abs(p['points'][0][1]-p['points'][1][1])<.01
            and abs(min(pt[0] for pt in p['points'])-outer[0])<.01
            and abs(max(pt[0] for pt in p['points'])-outer[2])<.01
            and outer[1]<p['points'][0][1]<min(n['rect'][1] for n in direct)
            and any(t['position']['bbox'][3]<=p['points'][0][1] for t in titles)
        ]
        divider=max(dividers,key=lambda p:p['points'][0][1],default=None)
        for side in ('top','bottom'):
            # A container-owned title occupies this space; the title-to-frame
            # relationship is governed by its own rule, not an empty margin.
            if side=='top' and titles and divider is None:continue
            def gap(n):
                box=n['rect'];half=n['width']/2
                if side=='bottom':return outer[3]-outer_half-(box[3]+half)
                edge=divider['points'][0][1]+divider['width']/2 if divider else outer[1]+outer_half
                return box[1]-half-edge
            child=min(direct,key=gap);actual=gap(child)
            row={'container':container['id'],'child':child['id'],'side':side,'gap_pt':actual,'reference_pt':reference,
                 'scope':'geometry-inferred immediate rectangles; verify semantic relation and exceptions'}
            exception=exceptions.get((container['id'],side))
            if exception:
                matched.add((container['id'],side))
                if child['id']==exception['child'] and abs(actual-exception['gap_pt']*scene.size/8)<=.15*scene.size/8:
                    row['exception_reason']=exception['reason']
            result.append(row)
            tolerance = .15 * scene.size / 8
            unbalanced = abs(actual-reference)>tolerance
            if stage_members and len(direct) == 1 and divider:
                child_rect = child['rect']
                opposite = (outer[3] - outer_half - child_rect[3] - child['width']/2 if side == 'top'
                            else child_rect[1] - child['width']/2 - divider['points'][0][1] - divider['width']/2)
                unbalanced = actual < reference - tolerance or abs(actual-opposite)>tolerance
            if divider and unbalanced and 'exception_reason' not in row:
                issues.append({'code':'titled_container_clearance','id':container['id'],'child':child['id'],
                               'side':side,'gap_pt':actual,'reference_pt':reference,
                               'message':'标题分隔线下方和组底按实际描边留出相同净距；移动子框或调整容器高度后重试。'})
            # A verified source-scaled layer has already passed the minimum
            # padding audit on all four sides. Extra clearance preserves its proportions.
            if container['id'] in source_scaled_frames and actual >= reference - tolerance:
                row['scope']='verified source geometry; minimum container padding'
            elif abs(actual-reference)>tolerance and 'exception_reason' not in row:
                notes.append({'code':'container_spacing_review','id':container['id'],'child':child['id'],
                              'side':side,'gap_pt':actual,'reference_pt':reference,
                              'message':'可能的容器与内部框上下净距偏离参考；先核对层级和布局需求。'})
    for key,exception in exceptions.items():
        if key not in matched:
            notes.append({'code':'container_exception_unverified','id':exception['container'],'side':exception['side'],
                          'message':'容器例外未匹配到实际直接内部框，须重新核对。'})
    return {'checks':result,'notes':notes,'issues':issues}
