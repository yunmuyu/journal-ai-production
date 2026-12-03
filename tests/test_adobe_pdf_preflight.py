"""Preflight must detect PDF import hazards without modifying the file."""
from pathlib import Path
import subprocess
import sys

import pymupdf as fitz
import pytest

ENTRY = Path(__file__).resolve().parents[1] / 'scripts' / 'preflight_illustrator_pdf.py'


@pytest.mark.parametrize(('operators', 'expected'), [
    (b'0 0 0 rg 0 0 0 1 K', 'illustrator_mixed_rgb_cmyk'),
    (b'0 g .7 G', None),
])
def test_color_space_preflight_preserves_source(tmp_path, operators, expected):
    path = tmp_path / 'figure.pdf'
    with fitz.open() as document:
        page = document.new_page()
        page.draw_line((5, 5), (10, 10))
        ref, = page.get_contents()
        document.update_stream(ref, operators + b'\n' + document.xref_stream(ref))
        document.save(path)
    before = path.read_bytes()
    result = subprocess.run([sys.executable, str(ENTRY), str(path)], capture_output=True, check=False)
    assert result.returncode == int(expected is not None)
    if expected:
        assert expected.encode() in result.stdout
    assert path.read_bytes() == before


def test_space_separated_basefont_is_an_import_error(tmp_path):
    path = tmp_path / 'figure.pdf'
    with fitz.open() as document:
        page = document.new_page()
        page.insert_text((20, 20), 'data')
        ref = page.get_fonts()[0][0]
        document.xref_set_key(ref, 'BaseFont', '/Times#20New#20Roman#20Regular')
        document.save(path)
    result = subprocess.run([sys.executable, str(ENTRY), str(path)], capture_output=True, check=False)
    assert result.returncode == 1
    assert b'illustrator_font_alias' in result.stdout and b'TimesNewRomanPSMT' in result.stdout

