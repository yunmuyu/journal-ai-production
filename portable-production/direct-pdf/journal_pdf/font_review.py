"""Review explicit reductions while preserving legitimate mathematical scripts."""
from __future__ import annotations

from contextvars import ContextVar
import math
import re

from .common import FigureError
from .journal_rules import load_rules


ABSOLUTE_INK_GAP = ContextVar("absolute_ink_gap", default=False)
FIT_TO_WIDTH_MICRO_SHORTFALL_PT = 0.01


def multiline_ink_gap(size: float) -> float:
    rules = load_rules()['normative']
    return rules['multiline_ink_gap_pt'] if ABSOLUTE_INK_GAP.get() else size * rules['multiline_ink_gap_pt'] / rules['body_pt']


def require_scene_size(ident: str, base: float, requested: float | None) -> None:
    if requested is None:
        return
    if (isinstance(requested, bool) or not isinstance(requested, (int, float))
            or not math.isclose(requested, base, abs_tol=1e-7)):
        raise FigureError('figure_body_font_mismatch',
                          '同图普通文字只用一个字号；删除局部字号，必要时整图等比适配或调整框高。',
                          id=ident, expected_pt=base, requested_pt=requested)


def require_semantic_scripts(ident: str, content: str | list[dict]) -> None:
    """Accept anchored mathematical scripts, never style-based local scaling."""
    if not isinstance(content, list):
        return
    attached = False
    for part in content:
        text = part['text'].replace('\r\n', '\n').replace('\r', '\n')
        factor, shift = float(part.get('scale', 1)), float(part.get('baseline_shift_pt', 0))
        script = part.get('script')
        if math.isclose(factor, 1, abs_tol=1e-7) and script is None:
            if text:
                attached = not text[-1].isspace()
            continue
        legacy = script is None and re.fullmatch(r'[+\-−]?[0-9]+|[A-Za-zα-ωΑ-Ω]', text)
        declared = (script == 'superscript' and shift < 0 or script == 'subscript' and shift > 0)
        if (not attached or not text or any(c.isspace() for c in text)
                or not (0 < factor < 1 and math.isfinite(shift) and shift != 0)
                or not (legacy or declared)):
            raise FigureError('local_font_scale_forbidden',
                              '禁止局部缩放普通文字；仅真实、紧接正文基字符的科学上下标可缩小。'
                              '请删除局部字号；复杂上下标请显式声明 script 并设置正确的基线偏移。',
                              id=ident, text=text, scale=factor)


def audit_multiline_spacing(ident: str, measurement: dict) -> None:
    if '\n' not in measurement['text'] and '\r' not in measurement['text']:
        return
    lines = {}
    for glyph in measurement['glyphs']:
        if not glyph['ch'].isspace():
            lines.setdefault(glyph['line'], []).append(glyph['ink'])
    expected = multiline_ink_gap(measurement['size'])
    for row, inks in lines.items():
        following = lines.get(row+1)
        if following:
            gap = min(ink[1] for ink in following) - max(ink[3] for ink in inks)
            if not math.isclose(gap, expected, abs_tol=.01):
                raise FigureError('multiline_ink_gap_mismatch',
                                  '多行文字必须按默认字形净距排；请恢复默认行距，空间不足可换行或拉高框。',
                                  id=ident, first_line=row+1, actual_pt=gap, expected_pt=expected)


def font_size_notices(scene):
    notices=[]
    evidence = scene.layout_evidence
    if (evidence.get('initial_design_font_size_pt') == 8
            and evidence.get('font_reduced_for_single_column') is True
            and 8 - FIT_TO_WIDTH_MICRO_SHORTFALL_PT <= scene.size < 8):
        notices.append({
            'code': 'base_font_fit_to_width_micro_shortfall',
            'actual_base_font_size_pt': scene.size,
            'shortfall_pt': 8 - scene.size,
            'message': '基础字号仅因整图适配 80 mm 单栏略低于 8 pt，缺口在允许范围内。',
        })
    elif scene.size < 8-1e-6:
        notices.append({'code':'base_font_below_8_requires_review','actual_base_font_size_pt':scene.size,
                        'message':'最终基础字号低于8 pt，须核对是否有该图的明确例外；数学上下标单独处理。'})
    return notices
