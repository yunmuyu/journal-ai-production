import builtins

import pytest

from journal_pdf.common import FigureError
from journal_pdf.svg_backend import checked_svg_pdf


def test_missing_cairo_reports_a_recovery_path(monkeypatch: pytest.MonkeyPatch) -> None:
    import_module = builtins.__import__

    def without_cairo(name, *args, **kwargs):
        if name == 'cairosvg.surface':
            raise OSError('libcairo-2.dll: 0x7e')
        return import_module(name, *args, **kwargs)

    monkeypatch.setattr(builtins, '__import__', without_cairo)
    with pytest.raises(FigureError, match='用户 Path') as failure:
        checked_svg_pdf(data=b'')
    assert failure.value.code == 'svg_backend_unavailable'
    assert '0x7e' in failure.value.details['detail']


def test_svg_blocks_missing_glyphs_without_rejecting_literal_square() -> None:
    try:
        import cairosvg  # noqa: F401
    except (ImportError, OSError) as error:
        pytest.skip(f'Cairo unavailable: {error}')

    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="50"><text x="5" y="25">{}</text></svg>'
    assert checked_svg_pdf(data=svg.format('A □').encode()).startswith(b'%PDF-')
    with pytest.raises(FigureError, match=r'U\+10FFFF') as failure:
        checked_svg_pdf(data=svg.format(chr(0x10FFFF)).encode())
    assert failure.value.code == 'svg_missing_glyphs'
