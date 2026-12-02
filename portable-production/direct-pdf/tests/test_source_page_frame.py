from pathlib import Path

import pymupdf as fitz
import pytest

from journal_pdf.assets import Assets
from journal_pdf.common import FigureError


@pytest.mark.parametrize('exporter', [True, False])
def test_pdf_import_removes_only_verified_page_decoration(tmp_path: Path, exporter: bool) -> None:
    source=tmp_path/'diagram.pdf'
    with fitz.open() as doc:
        page=doc.new_page(width=100,height=80)
        page.draw_rect(fitz.Rect(0,0,100,80),width=.5)
        if exporter:
            xref=page.get_contents()[0]
            doc.update_stream(xref,b' /P <</MCID 0>> BDC q\r\n0 0 100 80 re W* n .72 w\r\n/GS5 gs 0 G 1 J 1 j 0 0 100 80 re S Q EMC ')
        page.draw_rect(fitz.Rect(12,16,88,64),width=.5)
        page.insert_text((24,36),'Label',fontsize=8)
        doc.save(source)
    assets=Assets()
    try:
        if not exporter:
            with pytest.raises(FigureError,match='疑似导出外框'):
                assets.pdf(source,0,[0,0,100,80])
            return
        asset=assets.pdf(source,0,[0,0,100,80])
        assert asset.audit['exporter_page_frame_removed']
        assert [d['rect'] for d in asset.doc[0].get_drawings()]==[fitz.Rect(12,16,88,64)]
        assert asset.doc[0].get_text().strip()=='Label'
        with fitz.open(source) as original:
            assert len(original[0].get_drawings())==2
    finally:
        assets.close()
