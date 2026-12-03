"""Read-only preflight for embedded PDF figures before editable Adobe import."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import pymupdf
from pypdf import PdfReader
from pypdf.generic import ContentStream

POSTSCRIPT_ALIASES = {
    'SimSun Regular': 'SimSun',
    'Times New Roman Regular': 'TimesNewRomanPSMT',
    'Times New Roman Italic': 'TimesNewRomanPS-ItalicMT',
    'HYZHongSongJ regular': 'HYa3gj',
    'Cambria Regular': 'Cambria',
}

COLOR_OPERATORS = {b'rg': 'RGB', b'RG': 'RGB', b'k': 'CMYK', b'K': 'CMYK'}
DEVICE_SPACES = {'/DeviceRGB': 'RGB', '/DeviceCMYK': 'CMYK'}


def inspect(path: Path) -> list[dict[str, Any]]:
    """Report known import hazards without altering the PDF or its fonts."""
    alerts: list[dict[str, Any]] = []
    reader = PdfReader(path, strict=True)
    with pymupdf.open(path) as document:
        for page_index, page in enumerate(document, 1):
            seen_fonts: set[str] = set()
            for resource in page.get_fonts():
                font = reader.get_object(resource[0])
                descendants = font.get('/DescendantFonts', [])
                children = [f.get_object() for f in descendants] or [font]
                names = [resource[3]]
                for child in children:
                    names.append(str(child.get('/BaseFont', '')))
                    descriptor = child.get('/FontDescriptor')
                    if descriptor is not None:
                        names.append(str(descriptor.get_object().get('/FontName', '')))
                for value in names:
                    name = value.lstrip('/').replace('#20', ' ').split('+')[-1]
                    expected = POSTSCRIPT_ALIASES.get(name)
                    if expected and name not in seen_fonts:
                        alerts.append({
                            'code': 'illustrator_font_alias', 'page': page_index,
                            'actual': name, 'expected': expected,
                            'message': '使用嵌入字体的 PostScript 名称重导，再核对 Illustrator 的实际字体。'
                        })
                    seen_fonts.add(name)
            spaces: set[str] = set()
            streams = set(page.get_contents()) | {entry[0] for entry in page.get_xobjects()}
            for ref in streams:
                stream = ContentStream(reader.get_object(ref), reader)
                for args, operator in stream.operations:
                    if operator in COLOR_OPERATORS:
                        spaces.add(COLOR_OPERATORS[operator])
                    elif operator in (b'cs', b'CS') and args:
                        color_space = DEVICE_SPACES.get(str(args[0]))
                        if color_space:
                            spaces.add(color_space)
            if spaces == {'RGB', 'CMYK'}:
                alerts.append({
                    'code': 'illustrator_mixed_rgb_cmyk', 'page': page_index,
                    'message': '同页矢量对象使用 RGB 和 CMYK。先按确认的灰度或同一色域重导，保留矢量和文字。'
                })
    return alerts


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('pdf', type=Path, nargs='+')
    args = parser.parse_args()
    failed = False
    for path in args.pdf:
        try:
            alerts = inspect(path)
        except (ValueError, RuntimeError, OSError) as exc:
            alerts = [{'code': 'illustrator_preflight_unreadable', 'message': str(exc)}]
        print(json.dumps({'file': str(path), 'alerts': alerts}, ensure_ascii=False))
        failed |= bool(alerts)
    return int(failed)


if __name__ == '__main__':
    raise SystemExit(main())

