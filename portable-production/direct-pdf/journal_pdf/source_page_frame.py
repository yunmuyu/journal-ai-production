"""Exclude verified exporter page decoration without touching diagram paths."""
from __future__ import annotations

import re

import pymupdf as fitz

from .common import FigureError


_EXPORTER_FRAME = re.compile(
    rb'\s*/P\s*<<\s*/MCID\s+0\s*>>\s*BDC\s+q\s+[\d.\s+-]+\s+re\s+W\*\s+n\s+'
    rb'[\d.]+\s+w\s*/GS\d+\s+gs\s+0\s+G\s+1\s+J\s+1\s+j\s+'
    rb'[\d.\s+-]+\s+re\s+S\s+Q\s+EMC\s*')


def strip_exporter_frame(doc: fitz.Document) -> bool:
    """Remove a single explicit page-edge rectangle from an isolated source page."""
    page = doc[0]
    drawings = page.get_drawings()
    if not drawings:
        return False
    state = drawings[0]
    if (state['type'] != 's' or len(state['items']) != 1 or state['items'][0][0] != 're'
            or any(abs(a-b) > .35 for a,b in zip(state['rect'], page.rect))):
        return False
    matches = []
    for xref in page.get_contents():
        stream = doc.xref_stream(xref)
        match = _EXPORTER_FRAME.match(stream)
        if match:
            matches.append((xref, stream[match.end():]))
    if len(matches) != 1:
        raise FigureError('pdf_page_frame_unverified',
            '源 PDF 首条轮廓紧贴整个页边，疑似导出外框。请从矢量源分离外框，确认内部电路及真实容器均保留后再导入')
    xref, rest = matches[0]
    doc.update_stream(xref, rest)
    if len(doc[0].get_drawings()) != len(drawings)-1:
        raise FigureError('pdf_page_frame_unverified','移除外框后内部路径数变化，拒绝导入')
    return True
