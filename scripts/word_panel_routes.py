"""Derive Word-only tasks when ordered independent media match explicit subcaptions."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from zipfile import ZipFile
from xml.etree import ElementTree

from figure_source_routes import plan_routes

_numbering = spec_from_file_location(
    "word_subfigure_candidates", Path(__file__).resolve().parents[1] / "workbench/word-subfigure-candidates.py",
)
_module = module_from_spec(_numbering)
_numbering.loader.exec_module(_module)


def panel_figures(figure: dict, numbers: set[str], word: Path | None = None) -> list[dict]:
    members=figure["members"]
    if len(members)<2 or any(m.get("cropOccurrenceCount") not in (0,1) for m in members):
        return []
    if len({m["sha256"] for m in members})!=len(members):
        return []
    positions=[m["object_paragraph_index"] for m in members]
    if positions!=sorted(positions) or len(set(positions))!=1 or positions[-1]>=figure["paragraph"]:
        return []
    titles=_module.numbered_titles(figure["number"],figure["caption"],allow_prefix=True)
    if not titles and word is not None:
        candidates=_module.discover(word,figure["number"])["candidates"]
        if len(candidates)==1 and candidates[0]["paragraph"]==figure["paragraph"] and positions[-1]+1==candidates[0]["labelsParagraph"]:
            titles=candidates[0]["outputs"]
    if len(titles)!=len(members) or any(t["number"] in numbers for t in titles):
        return []
    if any(m["cropOccurrenceCount"]==0 for m in members):
        if word is None or not confirm_vml(word,positions[0],members):
            return []
    return [{"number":t["number"],"caption":t["title"],"paragraph":figure["paragraph"],
             "members":[m],"status":"ready","parentFigure":figure["number"],"marker":t["marker"]}
            for t,m in zip(titles,members)]


def confirm_vml(word: Path, index: int, members: list[dict]) -> bool:
    """VML has no DrawingML crop count; require exact XML order and no VML clipping."""
    from legacy_caption import OOXML_NS, REL_NS

    with ZipFile(word) as package:
        document=ElementTree.fromstring(package.read("word/document.xml"))
        relationships=ElementTree.fromstring(package.read("word/_rels/document.xml.rels"))
    rels={r.get("Id"):r.get("Target","") for r in relationships.findall("rel:Relationship",REL_NS)
          if r.get("TargetMode")!="External"}
    para=document.findall(".//w:body//w:p",OOXML_NS)[index]
    images=para.findall(".//{urn:schemas-microsoft-com:vml}imagedata")
    if any(any(k.startswith("crop") for k in img.attrib) for img in images):
        return False
    rid="{"+OOXML_NS["r"]+"}id"
    return ["word/"+rels.get(img.get(rid),"") for img in images]==[m["member"] for m in members]


def child_routes(folder: Path, figures: list[dict], parent_numbers: set[str], cache: Path | None = None,
                 *, word: Path | None = None):
    numbers={f["number"] for f in figures}
    children=[child for figure in figures if figure["number"] in parent_numbers
              for child in panel_figures(figure,numbers,word)]
    return children,plan_routes(folder,children,[],cache,word_only=True)
