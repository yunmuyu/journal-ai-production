import hashlib
from pathlib import Path

import pymupdf as fitz

from journal_pdf.assets import Assets
from journal_pdf.ingest_native import pdf_pages
from journal_pdf.render import render_one


def test_skeleton_replaces_frames_and_keeps_source_ports(reg, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3] / "scripts"))
    from figure_physical_gate import audit
    from native_flow_binding import compact_flow_spec, flow_spec

    root=tmp_path/"source"
    root.mkdir()
    source=root/"diagram.pdf"
    with fitz.open() as document:
        page=document.new_page(width=200,height=75)
        page.draw_rect((10,10,70,50),radius=.12,width=1.2,fill=(1,1,1))
        page.draw_rect((120,10,180,50),width=1.2,fill=(1,1,1))
        page.draw_line((70,30),(114,30),width=1.4)
        page.draw_polyline([(113,27),(120,30),(113,33),(113,27)],color=None,fill=(0,0,0))
        page.insert_text((22,32),"Input",fontsize=8)
        page.insert_text((132,32),"Output",fontsize=8)
        document.save(source)
    spec=flow_spec(pdf_pages(source,None,write_preview=False)[0],preserve_skeleton=True)
    spec["native_skeleton"].update(path=source.name,page=0)
    spec.update(id="diagram",author="fixture",version=1,
                sources=[{"path":source.name,"sha256":hashlib.sha256(source.read_bytes()).hexdigest()}],
                policy={"column":"auto","targetWidthMm":80,"maxWidthMm":160,"strict_route":"flowchart-80mm-8pt"})
    assets=Assets()
    try:
        out=tmp_path/"output"
        report=render_one(spec,reg,assets,root,out,write_preview=False)
        proof=report["layout"]["layout_evidence"]["native_skeleton"]
        assert [item["type"] for item in proof["redrawnFrames"]]==["roundrect","rectangle"]
        assert len(proof["edges"])==1
        result=audit(out/report["output_pdf"],report,80)
        assert result["ok"]
        assert result["skeletonStrokeAudit"]["strokesChecked"]==3
        compact=compact_flow_spec(pdf_pages(source,None,write_preview=False)[0])
        compact.update(id="compact",author="fixture",version=1,sources=spec["sources"],
                       policy={**compact["policy"],**spec["policy"]})
        compact_report=render_one(compact,reg,assets,root,out,write_preview=False)
        output=out/compact_report["output_pdf"]
        audit_result=audit(output,compact_report,80)
        assert audit_result["ok"],audit_result["issues"]
        assert audit_result["compactFlowAudit"]["horizontalEdges"]==1
        assert audit_result["compactFlowAudit"]["strokesChecked"]==3
        compact_report["layout"]["paths"][0]["endpoint_nodes"].reverse()
        rejected=audit(output,compact_report,80)
        assert any("compact-flow-topology-endpoint" in row.get("detail","") for row in rejected["issues"])
    finally:
        assets.close()
