"""Convert SVG with Cairo and check the glyphs selected at draw time."""
from __future__ import annotations

import os
from pathlib import Path

from .common import FigureError


def checked_svg_pdf(*, data: bytes | None = None, source: Path | None = None) -> bytes:
    try:
        from cairosvg.surface import PDFSurface
    except (ImportError, OSError) as error:
        raise FigureError(
            'svg_backend_unavailable',
            'SVG 转换已停止。请用生产 Python 检查 CairoSVG。'
            + ('请将包含完整同架构 Cairo DLL 的目录加入用户 Path，并在新进程重试。'
               if os.name == 'nt' else '请安装本机 Cairo 运行库（Ubuntu 为 libcairo2），并在新进程重试。'),
            detail=str(error),
        ) from error

    missing: set[str] = set()

    class CheckedSurface(PDFSurface):
        def draw(self, node):
            # Install hooks on this render's context only. PDF ToUnicode can
            # still report the intended character when Cairo paints .notdef.
            context = self.context
            if not getattr(context, '_journal_glyph_check', False):
                def guard(draw_text):
                    def checked(text: str) -> None:
                        font = context.get_scaled_font()
                        if text.strip() and any(
                            glyph_id == 0
                            for glyph_id, _, _ in font.text_to_glyphs(0, 0, text, False)
                        ):
                            missing.update(text)
                        draw_text(text)
                    return checked

                context.show_text = guard(context.show_text)
                context.text_path = guard(context.text_path)
                context._journal_glyph_check = True
            return super().draw(node)

    pdf = CheckedSurface.convert(bytestring=data, url=str(source) if source else None, unsafe=False)
    if missing:
        characters = [f'{char} (U+{ord(char):04X})' for char in sorted(missing)]
        raise FigureError(
            'svg_missing_glyphs',
            'SVG 转换已停止。请为以下字符指定有字形的字体，或按源图重建对应的可编辑文字，再重新转换。'
            + '、'.join(characters),
            characters=characters,
        )
    return pdf
