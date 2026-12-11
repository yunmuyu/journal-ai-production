import pymupdf as fitz

from journal_pdf.export_padding import normalize_pdf_padding


def test_export_saved_page_boxes_use_zero_origin(tmp_path):
    source = tmp_path / 'source.pdf'
    result = tmp_path / 'result.pdf'
    with fitz.open() as doc:
        page = doc.new_page(width=200, height=160)
        page.insert_text((58, 52), 'Editable text')
        page.draw_rect((55, 70, 145, 100))
        doc.save(source)

    normalize_pdf_padding(source, result)

    with fitz.open(result) as doc:
        page = doc[0]
        assert page.mediabox == page.cropbox == page.rect
        assert page.rect.tl == fitz.Point(0, 0)
        assert page.get_text().strip() == 'Editable text'


def test_export_removes_hidden_editable_text_outside_page(tmp_path):
    source = tmp_path / 'source.pdf'
    result = tmp_path / 'result.pdf'
    with fitz.open() as doc:
        page = doc.new_page(width=300, height=200)
        page.insert_text((70, 75), 'Visible')
        page.insert_text((225, 150), 'Outside')
        page.set_cropbox(fitz.Rect(50, 50, 180, 120))
        assert len(page.get_texttrace()) == 2
        doc.save(source)

    normalize_pdf_padding(source, result)

    with fitz.open(result) as doc:
        assert doc[0].get_text().strip() == 'Visible'
        assert len(doc[0].get_texttrace()) == 1

def test_partial_asset_does_not_import_the_rest_of_the_sheet():
    from journal_pdf.assets import Assets, Asset
    with fitz.open() as source, fitz.open() as output:
        p = source.new_page(width=400, height=200)
        p.insert_text((30, 50), "Visible")
        p.insert_text((270, 50), "Outside")
        p.draw_rect((280, 80, 310, 110))
        asset = Asset("sheet", "pdf", "", "", [20, 20, 120, 100], b"", doc=source)
        q = output.new_page(width=100, height=80)
        Assets().place(q, asset, [0, 0, 100, 80])
        assert len(q.get_texttrace()) == 1
        assert not q.get_drawings()
        assert len(q.get_xobjects()) == 1
        assert q.get_text().strip() == "Visible"
        assert "Outside" in p.get_text()

def test_nested_full_sheet_cannot_hide_behind_a_small_viewport():
    import pytest
    from journal_pdf.common import FigureError
    from journal_pdf.export_padding import check_editable_bounds
    with fitz.open() as source, fitz.open() as output:
        source.new_page().insert_text((30, 50), "Visible")
        page = output.new_page(width=80, height=80)
        page.show_pdf_page(page.rect, source, 0, clip=fitz.Rect(10, 10, 90, 90))
        with pytest.raises(FigureError) as error:
            check_editable_bounds(page)
        assert error.value.code == "export_oversized_clip"

def test_image_and_line_crossing_board_are_not_silently_clipped():
    import pytest
    from journal_pdf.common import FigureError
    from journal_pdf.export_padding import check_editable_bounds
    with fitz.open() as doc:
        page = doc.new_page(width=100, height=100)
        page.draw_line((-20, 30), (50, 30))
        with pytest.raises(FigureError) as error:
            check_editable_bounds(page)
        assert error.value.code == "export_crossing_path"
        page = doc.new_page(width=100, height=100)
        pix = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 10, 10), False)
        pix.clear_with(100)
        page.insert_image((-5, 10, 15, 30), pixmap=pix)
        with pytest.raises(FigureError) as error:
            check_editable_bounds(page)
        assert error.value.code == "export_crossing_image"
