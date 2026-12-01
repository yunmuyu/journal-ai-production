"""Turn source files into a PDF copy without editing the originals."""
from __future__ import annotations

import re
import shutil
import zipfile
from pathlib import Path

_SOURCE = {
    '.png', '.jpg', '.jpeg', '.pdf', '.svg', '.docx', '.xlsx', '.xls', '.emf', '.wmf',
    '.vsd', '.vsdx', '.vsdm', '.ppt', '.pptx', '.pptm',
}
_VISIO = {'.vsd', '.vsdx', '.vsdm'}
_POWERPOINT = {'.ppt', '.pptx', '.pptm'}
_NUMBER = re.compile(r'图([1-9]\d*(?:\.[1-9]\d*)?)')


def refusal_for_unconverted(suffix: str) -> str:
    """Why this extension is not turned into a PDF here."""
    if suffix in {'.emf', '.wmf'}:
        return f'尚未接入的来源转换：{suffix}。EMF/WMF 需要本机 Inkscape 或 LibreOffice，本环境不假装已经转成。'
    if suffix in _VISIO:
        return f'发现了 Visio 文件（{suffix}），没有转成图，也没有丢掉。无头生产不会调用 Visio。请先在本机另存成 PDF。'
    if suffix in _POWERPOINT:
        return f'发现了 PPT 文件（{suffix}），没有转成图，也没有丢掉。无头生产不会调用 PowerPoint。请先在本机另存成 PDF。'
    return f'尚未接入的来源转换：{suffix}。没有假装已经转成。'


def discover(root: Path, job: dict) -> list[dict]:
    declared = job.get('figures') or {}
    found = []
    for path in sorted(root.rglob('*')):
        if not path.is_file() or path.suffix.lower() not in _SOURCE:
            continue
        if '.headless-work' in path.parts or path.name == 'produce-report.json':
            continue
        author = path.parent.name if path.parent.resolve() != root.resolve() else (job.get('author') or '未署名')
        match = _NUMBER.search(path.stem)
        number = match.group(1) if match else '1'
        ident = f'{author}-图{number}'
        override = declared.get(ident) or declared.get(path.name) or {}
        if override.get('number'):
            number = str(override['number'])
        if override.get('author'):
            author = override['author']
        found.append({
            'id': f'{author}-图{number}',
            'author': author,
            'number': str(number),
            'path': str(path.resolve()),
        })
    return found


def convert_to_pdf(source: Path, folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    destination = folder / 'source.pdf'
    if destination.exists():
        raise FileExistsError(destination)
    suffix = source.suffix.lower()
    if suffix == '.pdf':
        shutil.copyfile(source, destination)
        return destination
    if suffix in {'.png', '.jpg', '.jpeg'}:
        _image_pdf(source, destination)
        return destination
    if suffix == '.svg':
        _svg_pdf(source, destination, folder)
        return destination
    if suffix == '.docx':
        _office_image_pdf(source, destination, folder, 'word/media/')
        return destination
    if suffix in {'.xlsx', '.xls'}:
        _office_image_pdf(source, destination, folder, 'xl/media/')
        return destination
    raise RuntimeError(refusal_for_unconverted(suffix))


def _image_pdf(source: Path, destination: Path) -> None:
    import pymupdf as fitz
    from PIL import Image
    with Image.open(source) as image:
        gray = image.convert('L')
        buffer = folder_bytes(gray)
        width, height = gray.size
    document = fitz.open()
    page = document.new_page(width=width, height=height)
    page.insert_image(page.rect, stream=buffer)
    document.save(destination)
    document.close()


def folder_bytes(image) -> bytes:
    import io
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return buffer.getvalue()


def _svg_pdf(source: Path, destination: Path, folder: Path) -> None:
    import base64
    import re
    text = source.read_text(encoding='utf-8')
    images = []
    for index, match in enumerate(re.finditer(r'data:image/(png|jpeg);base64,([A-Za-z0-9+/=\s]+)', text)):
        raw = base64.b64decode(re.sub(r'\s+', '', match.group(2)))
        image_path = folder / f'embedded-{index}.png'
        image_path.write_bytes(raw)
        images.append(image_path)
    try:
        import cairosvg
        cairosvg.svg2pdf(url=str(source), write_to=str(destination), unsafe=False)
    except Exception as error:
        if not images:
            raise RuntimeError('SVG 转 PDF 需要 CairoSVG；没有内嵌图可单独抽出。' + str(error)) from error
        _image_pdf(images[0], destination)
        (folder / 'svg-convert.txt').write_text('cairo-unavailable; extracted embedded image only\n', encoding='utf-8')


def office_media_names(source: Path) -> list[str] | None:
    """Embedded picture names, or None when this file is not a readable office package."""
    suffix = source.suffix.lower()
    if suffix == '.docx':
        prefix = 'word/media/'
    elif suffix in {'.xlsx', '.xls'}:
        prefix = 'xl/media/'
    else:
        return None
    try:
        with zipfile.ZipFile(source) as package:
            return sorted(
                name for name in package.namelist()
                if name.startswith(prefix) and not name.endswith('/')
            )
    except zipfile.BadZipFile:
        return None


def expand_office_figures(figures: list[dict]) -> list[dict]:
    """One office file with several pictures becomes 图N.1, 图N.2. Nothing is dropped."""
    from production_rules.names import figure_stem
    expanded = []
    for figure in figures:
        names = office_media_names(Path(figure['path']))
        if not names or len(names) < 2:
            expanded.append(figure)
            continue
        parent = str(figure['number'])
        if '.' in parent:
            expanded.append({
                **figure,
                'office_blocked': (
                    f'文档里有 {len(names)} 张图片，文件名已经是子图号「图{parent}」。'
                    '不能再编成 1.A 这种字母号，也不能再加一层。一张都没有做。'
                ),
            })
            continue
        for index, name in enumerate(names, 1):
            number = f'{parent}.{index}'
            expanded.append({
                **figure,
                'id': figure_stem(figure['author'], number),
                'number': number,
                'office_member': name,
                'office_count': len(names),
            })
    return expanded


def single_office_image(source: Path, prefix: str) -> str:
    """Return the one embedded picture. Several pictures must not collapse to the first."""
    try:
        with zipfile.ZipFile(source) as package:
            names = [name for name in package.namelist() if name.startswith(prefix) and not name.endswith('/')]
    except zipfile.BadZipFile as error:
        raise RuntimeError(f'{source.name} 不是可直接抽出图片的文档。没有假装转成。') from error
    if len(names) == 1:
        return names[0]
    if not names:
        raise RuntimeError('文档里没有可抽出的图片')
    raise RuntimeError(f'文档里有 {len(names)} 张图片，不能只抽出第一张就当成这一张图。请拆开后再做。')


def _office_image_pdf(source: Path, destination: Path, folder: Path, prefix: str) -> None:
    name = single_office_image(source, prefix)
    with zipfile.ZipFile(source) as package:
        blob = package.read(name)
    image = folder / 'office-image.bin'
    image.write_bytes(blob)
    _image_pdf(image, destination)
