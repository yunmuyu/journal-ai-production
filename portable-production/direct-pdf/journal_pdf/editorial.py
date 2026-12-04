"""Renderer-independent journal rules. Source snapshot is pinned, not a new style guide.
Normative overrides: 2026-10-13 fractional whole-artwork fitting; r21 final strokes.
Do not import the divergent root development diamond formula.
"""
from __future__ import annotations
import re, math, copy
from .common import FigureError, PT_PER_MM
from .mathematical_signs import normalize_mathematical_signs
from .journal_rules import load_rules

_NORM = load_rules()['normative']

RULESET = {
    'id': 'journal-editorial-20261016-r21-directpdf-bridge-4-unified-nodes',
    'repository': 'yunmuyu/journal-ai-production',
    'commit': 'ced82c85cb1a8490c52750e772a9415e6ac705f6',
    'profile': 'production-runtime/references/editorial-profile.md',
    'adapter': 'production-runtime/adobe/editorial-generator.jsx',
    'latest_override': 'release-notes/2026.10.14-r21.md',
}
PAD_X = float(_NORM['box_pad_x_pt'])
PAD_Y = float(_NORM['box_pad_y_pt'])
COMPACT_GAP = float(_NORM['compact_gap_pt'])
ARROW_LENGTH = float(_NORM['arrow_length_mm']) * PT_PER_MM
ARROW_DEPTH = float(_NORM['arrow_depth_pt'])
ARROW_BOUNDARY_GAP = ARROW_LENGTH
LABEL_CLEARANCE = float(_NORM['label_clearance_pt'])
TICK_CLEARANCE = float(_NORM['tick_clearance_pt'])
STROKE = float(_NORM['stroke_pt'])
EXPORT_PAD = float(_NORM['margin_pt'])

# ASCII spaces match the provided reference samples. No float conversion: zeros,
# signs, precision, exponent spelling, and leading zeros must survive.
NUMERIC = re.compile(r'^([+\-−]?)([0-9][0-9 \u00a0\u202f]*)(?:\.([0-9][0-9 \u00a0\u202f]*))?([eE][+\-−]?[0-9]+)?$')
def group_number(value):
    raw = str(value)
    m = NUMERIC.fullmatch(raw)
    if not m:
        raise FigureError('numeric_label_not_number', '数值标签不是单一数值，不能按三位分组', text=raw)
    sign, integer, fraction, exponent = m.groups()
    if sign == '−':
        sign = '-'
    integer = re.sub(r'[ \u00a0\u202f]', '', integer)
    integer = re.sub(r'(?<=\d)(?=(?:\d{3})+$)', ' ', integer)
    if fraction is not None:
        fraction = re.sub(r'[ \u00a0\u202f]', '', fraction)
        fraction = '.'.join(['', ' '.join(fraction[i:i+3] for i in range(0,len(fraction),3))])
    else: fraction = ''
    return sign + integer + fraction + (exponent or '')

_CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
_CJK_LINE = re.compile(r'^[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+$')
_ASCII_PARENS = re.compile(r'[ \t]*\(([^()]*)\)')
_TECHNICAL_UNIT = re.compile(r'^(?:[A-Za-zµμΩ℃°‰%]+)(?:/[A-Za-zµμΩ℃°‰%]+)*$')
_RANGE_NUMBER = r'[+\-−]?(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)'
_NUMERIC_RANGE = re.compile(r'(?<![A-Za-z0-9_./\\])'+_RANGE_NUMBER+r'[ \t]*(?P<connector>[~〜～])[ \t]*'+_RANGE_NUMBER+r'(?![A-Za-z0-9_./\\])')
_RANGE_ROLES = {'label','edge-label','legend-label','title','axis-title','axis-category','axis-tick','numeric-value','number'}
_LITERAL_ROLES = {'code','command','path','literal'}
_LABEL_NUMBER = re.compile(
    r'(?<![A-Za-z0-9_./\\,+−-])[+−-]?(?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]+)'
    r'(?:\.[0-9]+)?(?:[eE][+−-]?[0-9]+)?(?![A-Za-z0-9_./\\,+−-])'
)
_STANDARD_PREFIX = re.compile(r'(?:\b(?:GB(?:/T|/Z)?|ISO(?:/IEC)?|IEC|IEEE|RFC) +)$', re.IGNORECASE)


def group_label_numbers(content: str) -> str:
    """Group standalone numerical values while keeping years and identifiers intact."""
    def replace(match: re.Match[str]) -> str:
        value = match[0]
        if _STANDARD_PREFIX.search(content, 0, match.start()):
            return value
        if re.fullmatch(r'[12][0-9]{3}', value) and content[match.end():].startswith('年'):
            return value
        return group_number(value.replace(',', ''))

    return _LABEL_NUMBER.sub(replace, content)

def normalize_numeric_range_connectors(content):
    parts=[{'text':content}] if isinstance(content,str) else copy.deepcopy(content)
    raw=''.join(part['text'] for part in parts)
    connectors={match.start('connector') for match in _NUMERIC_RANGE.finditer(raw)}
    offset=0
    for part in parts:
        text=part['text']
        part['text']=''.join('～' if offset+index in connectors else char for index,char in enumerate(text))
        offset+=len(text)
    return parts[0]['text'] if isinstance(content,str) else parts

def normalize_manual_line_breaks(value):
    lines = str(value).split('\n')
    for index in range(1, len(lines)):
        previous, current = lines[index - 1], lines[index]
        if len(current) != 1 or not (_CJK_LINE.fullmatch(previous) and _CJK_LINE.fullmatch(current)):
            continue
        combined = previous + current
        if len(combined) <= 3:
            lines[index - 1], lines[index] = combined, ''
        else:
            split = len(combined) // 2
            lines[index - 1], lines[index] = combined[:split], combined[split:]
    return '\n'.join(line for line in lines if line)

def wrap_text(value, max_chars):
    if not isinstance(max_chars, int) or max_chars < 2:
        raise FigureError('invalid_wrap_width', '换行宽度必须是不小于2的整数', max_chars=max_chars)
    output = []
    for paragraph in str(value).split('\n'):
        if _CJK.search(paragraph) and not any(c.isspace() for c in paragraph):
            from .chinese_wrap import wrap_chinese
            output.append(wrap_chinese(paragraph, max_chars))
            continue
        words = paragraph.split()
        line = ''
        for word in words:
            parts = []
            if _CJK.search(word):
                tokens=re.findall(r'[A-Za-z0-9]+(?:[._:/-][A-Za-z0-9]+)*|[^A-Za-z0-9]',word)
                part=''
                for token in tokens:
                    if part and len(part)+len(token)>max_chars:parts.append(part);part=''
                    part+=token
                if part:parts.append(part)
            elif re.search(r'\d|[._:/-]',word) or re.fullmatch(r'[A-Z]{2,}',word):
                parts.append(word)
            else:
                while len(word) > max_chars:
                    parts.append(word[:max_chars - 1] + '-')
                    word = word[max_chars - 1:]
                parts.append(word)
            for part in parts:
                candidate = part if not line else line + ' ' + part
                if len(candidate) <= max_chars:
                    line = candidate
                else:
                    if line: output.append(line)
                    line = part
        output.append(line)
    return '\n'.join(output)

def normalize_chinese_punctuation(value):
    text = str(value)
    if not _CJK.search(text):
        return text
    text = re.sub(r'\?(?=\s*(?:$|\n))', '？', text)

    def fullwidth(match):
        inner = match.group(1)
        before = text[:match.start()].rstrip()
        technical_call = (
            not _CJK.search(inner)
            and re.search(r'[A-Za-z_][A-Za-z0-9_./-]*$', before)
        )
        return match.group(0) if technical_call else '（' + inner + '）'

    return _ASCII_PARENS.sub(fullwidth, text)

def display_content(content, role='label'):
    if role in _LITERAL_ROLES:
        return copy.deepcopy(content)
    mathematical = role in ('formula', 'math')
    if isinstance(content, str):
        content = normalize_mathematical_signs(content, mathematical=mathematical)
    elif isinstance(content, list):
        content = copy.deepcopy(content)
        normalized = normalize_mathematical_signs(''.join(p['text'] for p in content), mathematical=mathematical)
        offset = 0
        for part in content:
            length = len(part['text'])
            part['text'] = normalized[offset:offset + length]
            offset += length
    from .quantity_spacing import normalize_quantity_spacing
    if isinstance(content,(str,list)):
        content=normalize_quantity_spacing(content,role)
    if role == 'axis-title':
        from .axis_units import normalize_axis_title
        return normalize_numeric_range_connectors(normalize_axis_title(content))
    if isinstance(content, str):
        content = content.replace('⮕','→')
        if role in _RANGE_ROLES:
            ranged=normalize_numeric_range_connectors(content)
            if _NUMERIC_RANGE.search(content) and role in ('axis-tick','numeric-value','number'):
                return ranged
            content=ranged
        if role in ('axis-tick','numeric-value','number'):
            return group_number(content)
        if role in ('label','edge-label','legend-label','title'):
            content = group_label_numbers(content)
        if role == 'label' and any(_TECHNICAL_UNIT.fullmatch(match.group(1).strip()) for match in _ASCII_PARENS.finditer(content)):
            return normalize_manual_line_breaks(content)
        if role in ('label','edge-label','legend-label','title'):
            return normalize_manual_line_breaks(normalize_chinese_punctuation(content))
        return content
    if isinstance(content, list):
        parts = normalize_numeric_range_connectors(content) if role in _RANGE_ROLES else copy.deepcopy(content)
        for p in parts:
            if p.get('role') in ('number','numeric-value'):
                p['text'] = group_number(p['text'])
        return parts
    return content

def diamond_size(width, height, font_size=8):
    """Exact formal-runtime adapter: calibrated base + ink containment correction.
    The documentary 1.7/1.6 + 4 base alone may fail for some font/line proportions.
    No ordinary rectangle padding is applied to the diamond.
    """
    scale=font_size/8
    a=width*.85+2*scale; b=height*.8+2*scale
    containment=max(1.,width/(2*(a-scale))+height/(2*(b-scale)))
    return 2*a*containment,2*b*containment,{
        'base_width_pt':2*a,'base_height_pt':2*b,
        'containment_scale':containment,'source':RULESET['adapter']}


def bus_leg_arrow_scale(leg_pt, depth=None, stroke=None):
    """Scale an Arrow5 head so it stays inside a summary-bus leg.

    The tip stays clear of the box stroke and the tail stays clear of the bus
    stroke. The full-size head is used only when the leg is long enough.
    """
    depth = ARROW_DEPTH if depth is None else float(depth)
    stroke = STROKE if stroke is None else float(stroke)
    clearance = stroke / 2
    limit = float(leg_pt) - clearance
    if not math.isfinite(leg_pt) or limit <= 0 or depth <= 0:
        raise FigureError('bus_arrow_overlap', '汇总线间距容不下箭头', leg_pt=leg_pt)
    scale = min(1.0, (limit - 1e-3) / depth)
    if scale <= 0 or depth * scale + clearance >= float(leg_pt):
        raise FigureError('bus_arrow_overlap', '箭头会贴住框线或压住总线', leg_pt=leg_pt, scale=scale)
    return scale


def scale_scene(scene, factor):
    """Scale the WHOLE composed scene. Final path widths reset to r21's 0.5pt.
    Measurements are copied before editing, never mutating the shared font cache.
    """
    original_width=scene.width; original_size=scene.size
    if factor<=0 or factor>1+1e-9 or (not scene.is_raster_only and original_size*factor<6-1e-7):
        raise FigureError('layout_reflow_required','完整图件缩后低于6pt，必须重新布局',scale=factor)
    for n in scene.nodes:
        # width=None 是"只填充不描边"的语义，不是线宽，归一化时原样保留。
        n['rect']=[v*factor for v in n['rect']]
        n['width']=None if n.get('width') is None else STROKE
        if 'dash' in n:n['dash']=[v*factor for v in n['dash']]
        if 'padding_pt' in n:n['padding_pt']=[v*factor for v in n['padding_pt']]
    for p in scene.paths:
        p['points']=[[v*factor for v in q] for q in p['points']]
        p['dash']=[v*factor for v in p['dash']];p['width']=None if p.get('width') is None else STROKE
        if p.get('bus_arrow'):
            p['arrow_scale']=bus_leg_arrow_scale(math.dist(p['points'][-2], p['points'][-1]))
        else:
            p['arrow_scale']=p.get('arrow_scale',1)*factor if p.get('arrow_style')=='block-outline' else 1
    for a in scene.assets:a['rect']=[v*factor for v in a['rect']]
    for background in scene.legend_backgrounds:background['rect']=[v*factor for v in background['rect']]
    for check in scene.axis_label_gap_checks+scene.axis_tick_gap_checks:
        check['gap_pt']*=factor
    for group in scene.measurement_groups.values():
        if 'cell_width_pt' in group:group['cell_width_pt']*=factor
        if 'cell_height_pt' in group:group['cell_height_pt']*=factor
    for t in scene.texts:
        m=copy.deepcopy(t['measurement'])
        for key in ('width','height','size'):m[key]*=factor
        m['ink']=[v*factor for v in m['ink']]
        for g in m['glyphs']:
            for key in ('size','x','y','advance'):g[key]*=factor
            g['ink']=[v*factor for v in g['ink']]
        t['measurement']=m;t['position']=copy.deepcopy(t['position'])
        for key in ('bbox','offset'):t['position'][key]=[v*factor for v in t['position'][key]]
        t['x']*=factor;t['y']*=factor
    scene.width*=factor;scene.height*=factor;scene.size*=factor
    scene.layout_evidence.update({
        'ruleset':RULESET,'design_font_size_pt':original_size,'design_width_pt':original_width,
        'whole_artwork_scale':factor,'final_font_size_pt':scene.size,
        'final_stroke_width_pt':STROKE,'fit_method':'whole-artwork-proportional-then-final-stroke-normalization',
    })
    return scene


from functools import lru_cache
@lru_cache(maxsize=1)
def engine_signature():
    """Hash source modules once per process; font files are NOT scanned/read here."""
    from pathlib import Path
    from .common import digest_file,digest_json
    folder=Path(__file__).resolve().parent
    return digest_json({'rules':RULESET,'modules':{p.name:digest_file(p) for p in sorted(folder.glob('*.py'))}})
