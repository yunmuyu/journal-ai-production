import json,os,shutil
from pathlib import Path
import pytest
from journal_pdf.fonts import FontRegistry,position_text
from journal_pdf.common import FigureError


def test_warm_cache_has_zero_scan_and_zero_rehash(profile,tmp_path,monkeypatch):
    def banned(*a,**k):raise AssertionError("字体目录不应被遍历")
    monkeypatch.setattr(os,"walk",banned)
    monkeypatch.setattr(Path,"rglob",banned)
    cache=tmp_path/'cache'
    a=FontRegistry(profile,cache);a.measure("训练集 Loss");cold=dict(a.stats);a.close()
    b=FontRegistry(profile,cache);b.measure("训练集 Loss")
    assert b.stats['directory_scans']==0 and b.stats['hash_reads']==0
    assert b.stats['face_inspections']==0 and b.stats['measure_disk_hits']==1
    assert cold['hash_reads']>0
    b.close()


def test_changed_configured_file_invalidates_only_that_face(profile,tmp_path):
    d=json.loads(profile.read_text(encoding="utf-8"));paths={}
    for s in d['faces'].values():
        old=s['path']
        if old not in paths:
            dest=tmp_path/Path(old).name;shutil.copy2(old,dest);paths[old]=dest
        s['path']=str(paths[old])
    p=tmp_path/'profile.json';p.write_text(json.dumps(d));cache=tmp_path/'cache'
    a=FontRegistry(p,cache);a.close()
    changed=Path(d['faces']['latin']['path']);st=changed.stat();os.utime(changed,ns=(st.st_atime_ns,st.st_mtime_ns+1000000000))
    b=FontRegistry(p,cache)
    assert b.stats['hash_reads']==1 and b.stats['face_inspections']==1 and b.stats['directory_scans']==0
    b.close()


def test_missing_font_never_falls_back(profile,tmp_path):
    d=json.loads(profile.read_text(encoding="utf-8"));d['faces']['cn']['path']=str(tmp_path/'missing.ttf')
    p=tmp_path/'profile.json';p.write_text(json.dumps(d))
    with pytest.raises(FigureError,match="不存在"):FontRegistry(p,tmp_path/'cache')


def test_character_roles_and_italics(reg):
    assert reg.choose('汉')=='cn'
    assert reg.choose('（')=='punct'
    for c in 'A1=':assert reg.choose(c)=='latin'
    assert reg.choose('K','italic')=='latin_italic'
    with pytest.raises(FigureError):reg.choose('K','bold')


def test_missing_glyph_is_blocked(reg):
    with pytest.raises(FigureError) as e:reg.measure('\U0010ffff')
    assert e.value.code=='missing_glyph'


@pytest.mark.parametrize('size',[5.9,8.1,float('nan'),float('inf'),True])
def test_bad_font_sizes(reg,size):
    with pytest.raises(FigureError):reg.measure('A',size)


def test_real_glyph_ink_is_not_font_global_bbox(reg):
    a=reg.measure('i');b=reg.measure('W')
    assert a['width']<b['width']/2
    assert reg.measure('汉')['width']<9


def test_each_multiline_line_is_centered(reg):
    m=reg.measure('训练集\nLoss');centers=[]
    for line in {g['line'] for g in m['glyphs']}:
        bounds=[g['ink'] for g in m['glyphs'] if g['line']==line and not g['ch'].isspace()]
        centers.append((min(b[0] for b in bounds)+max(b[2] for b in bounds))/2)
    assert abs(centers[0]-centers[1])<1e-6


def test_rotation_uses_actual_ink(reg):
    m=reg.measure('Accuracy');p=position_text(m,20,50,rotation=90)
    b=p['bbox'];assert abs((b[0]+b[2])/2-20)<1e-6
    assert abs((b[1]+b[3])/2-50)<1e-6
    assert abs((b[3]-b[1])-m['width'])<1e-6


def test_partial_runs_keep_styles(reg):
    m=reg.measure([{'text':'K','style':'italic'},{'text':'=50'}])
    assert m['glyphs'][0]['face']=='latin_italic'
    assert all(g['face']=='latin' for g in m['glyphs'][1:])
@pytest.mark.parametrize('content',['数据清洗\n与归一化','染色归一化\nMacenko'])
def test_default_multiline_labels_use_visible_ink_spacing(reg,content):
    measured=reg.measure(content,8)
    first=[g for g in measured['glyphs'] if g['line']==0 and not g['ch'].isspace()]
    second=[g for g in measured['glyphs'] if g['line']==1 and not g['ch'].isspace()]
    assert min(g['ink'][1] for g in second)-max(g['ink'][3] for g in first)==pytest.approx(3.)


def test_explicit_line_leading_is_preserved(reg):
    measured=reg.measure('数据清洗\n与归一化',8,leading=12.)
    first=next(g for g in measured['glyphs'] if g['line']==0)
    second=next(g for g in measured['glyphs'] if g['line']==1)
    assert second['y']-first['y']==pytest.approx(12.)


@pytest.mark.parametrize('role', ['label', 'literal', 'edge-label', 'axis-title', 'legend-label'])
def test_production_typography_uses_same_ink_gap_for_all_multiline_roles(reg, role):
    from journal_pdf.scene import Scene

    scene = Scene(reg, 6.4)
    measured = scene.text('two-lines', '第一行\nSecond', 40, 35, role=role)['measurement']
    above = [g['ink'][3] for g in measured['glyphs'] if g['line'] == 0]
    below = [g['ink'][1] for g in measured['glyphs'] if g['line'] == 1]
    assert min(below) - max(above) == pytest.approx(2.4)


def test_production_rejects_local_size_and_retains_actual_math_script(reg):
    from journal_pdf.scene import Scene
    from journal_pdf.scientific_text import power_of_ten

    scene = Scene(reg)
    with pytest.raises(FigureError, match='同图'):
        scene.text('small', '普通说明', 30, 25, size=7)
    with pytest.raises(FigureError, match='局部'):
        scene.text('small-run', [{'text': '说明', 'scale': .8}], 30, 35)
    with pytest.raises(FigureError, match='局部'):
        scene.text('fake-script', [{'text': '说明', 'scale': .8, 'baseline_shift_pt': -2}], 30, 45)
    glyphs = scene.text('real-script', power_of_ten(-3), 30, 55, role='axis-tick')['measurement']['glyphs']
    assert [g['size'] for g in glyphs] == pytest.approx([8, 8, 5.6, 5.6])


def test_explicit_rows_in_vertical_label_use_the_same_ink_gap(reg):
    from journal_pdf.font_review import audit_multiline_spacing

    measured = reg.measure_vertical('采集\n变送器', 8)
    audit_multiline_spacing('vertical', measured)
    upper = [g['ink'][3] for g in measured['glyphs'] if g['line'] == 0]
    lower = [g['ink'][1] for g in measured['glyphs'] if g['line'] == 1]
    assert min(lower) - max(upper) == pytest.approx(3.)


def test_scene_audit_rejects_bypassed_geometry_and_manual_leading(reg):
    from journal_pdf.scene import Scene, audit_scene

    scene = Scene(reg)
    scene.width = scene.height = 100
    label = scene.text('two-lines', '第一行\n第二行', 50, 50)
    label['measurement'] = reg.measure('第一行\n第二行', 8, leading=8.)
    with pytest.raises(FigureError) as error:
        audit_scene(scene)
    assert error.value.code == 'multiline_ink_gap_mismatch'

def test_scene_font_has_cap_height_before_drawing_or_saving(reg):
    import pymupdf
    from journal_pdf.fonts import register_document_font

    reg.prepare_document_fonts([{"measurement": reg.measure("中文 H")}])
    with pymupdf.open() as document:
        page = document.new_page()
        for face in reg.document_fonts:
            register_document_font(page, reg, face)
        assert not page.get_contents()
        for xref, *_ in page.get_fonts():
            descendant = int(document.xref_get_key(xref, "DescendantFonts")[1].lstrip("[").split()[0])
            descriptor = int(document.xref_get_key(descendant, "FontDescriptor")[1].split()[0])
            kind, value = document.xref_get_key(descriptor, "CapHeight")
            assert kind in {"int", "float"} and float(value) > 0
