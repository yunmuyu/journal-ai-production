"""Bind original Matplotlib SVG line series to the existing chart adapter."""
from pathlib import Path


def matplotlib_spec(path: Path, binding: dict) -> dict | None:
    from journal_pdf.assets import svg_root
    from journal_pdf.ingest_native import NS, svg_pages
    from journal_pdf.agent_spec import _svg
    from native_flow_binding import unique

    root = svg_root(path)
    if not root.findall('.//s:g[@id="matplotlib.axis_1"]',NS):
        return None
    page = unique(svg_pages(path,None,write_preview=False),"svg-page-ambiguous")
    chart = unique(page["chart_candidates"],"svg-chart-ambiguous")
    source = {"snapshot": binding["path"],"sha256":binding["sha256"]}
    base = {"ingest_provenance":{"source_id":binding["path"],"page_id":page["id"],
                                 "binding":"matplotlib-svg-native"}}

    def style(group_id):
        group = unique(root.xpath('//*[@id=$id]',id=group_id),f"svg-group-ambiguous:{group_id}")
        line = unique(group.findall("./s:path",NS),f"svg-line-shape-unsupported:{group_id}")
        if group.get("transform") or line.get("transform"):
            raise ValueError(f"svg-line-transform-unsupported:{group_id}")
        css = dict(token.strip().split(":",1) for token in line.get("style","").split(";") if token.strip())
        keys = ("stroke","stroke-dasharray","stroke-dashoffset","stroke-opacity","stroke-width")
        values = tuple(css.get(key,line.get(key,default)).replace(" ","")
                       for key,default in zip(keys,("","none","0","1","1")))
        if not values[0] or values[0]=="none":
            raise ValueError(f"svg-line-stroke-missing:{group_id}")
        markers=tuple(sorted({node.get("{http://www.w3.org/1999/xlink}href",node.get("href",""))
                              for node in group.findall(".//s:use",NS)}))
        return values,markers

    pairs = []
    if chart["legend_id"] is not None:
        if not chart["legend_rows"]:
            raise ValueError("svg-legend-present-but-unbound")
        signatures = {ident:style(ident) for ident in chart["series_groups"]}
        for row in chart["legend_rows"]:
            swatch = style(row["swatch_group"])
            series = unique([ident for ident,value in signatures.items() if value==swatch],
                            f"svg-legend-series-ambiguous:{row['id']}")
            pairs.append({"row_ref":row["id"],"source_group":series})
    bound={pair["source_group"] for pair in pairs}
    unlabeled=[group for group in chart["series_groups"] if group not in bound] if pairs else []
    reply = {"chart_ref":chart["id"],"series_pairs":pairs,"accept_source_text_hints":True,
             "source_unlabeled_series":unlabeled,
             "review":{"no_legend_reason":"原始 SVG 轴组未含图例，保留全部原数据及基准线"}}
    spec = _svg(reply,source,page,base)
    if pairs:
        spec["legend_frame"] = True
    return spec
