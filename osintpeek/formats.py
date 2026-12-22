"""Further file formats for reports, written without extra packages (except PDF)."""

from __future__ import annotations

import io
import json
import re
import zipfile
from collections.abc import Iterable
from xml.sax.saxutils import escape, quoteattr

from .graph import Graph

# Characters that XML cannot contain at all, not even escaped.
_ILLEGAL = re.compile("[^\t\n\r\u0020-\ud7ff\ue000-\ufffd\U00010000-\U0010ffff]")
_MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_PACKAGE = "http://schemas.openxmlformats.org/package/2006"


def _xml(text: object) -> str:
    return escape(_ILLEGAL.sub("", str(text)))


def _column(number: int) -> str:
    name = ""
    while number:
        number, rest = divmod(number - 1, 26)
        name = chr(65 + rest) + name
    return name


def xlsx(header: list[str], rows: list[list]) -> bytes:
    """One sheet with a filter and a fixed first line. Text is stored as text, so
    a page title such as "=HYPERLINK(...)" is never run as a formula."""
    def cell(ref: str, value: object, style: str = "") -> str:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return f'<c r="{ref}"><v>{value}</v></c>'
        text = "" if value is None else str(value)[:32_000]  # Excel's limit is 32,767
        return f'<c r="{ref}" t="inlineStr"{style}><is><t xml:space="preserve">{_xml(text)}</t></is></c>'

    lines = [header, *rows]
    body = "".join(
        f'<row r="{y}">' + "".join(cell(f"{_column(x)}{y}", v, ' s="1"' if y == 1 else "")
                                   for x, v in enumerate(line, 1)) + "</row>"
        for y, line in enumerate(lines, 1))
    head = '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
    files = {
        "[Content_Types].xml": f'{head}<Types xmlns="{_PACKAGE}/content-types">'
        '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>' + "".join(
            f'<Override PartName="/xl/{part}.xml" ContentType="application/vnd.openxmlformats-officedocument.'
            f'spreadsheetml.{kind}+xml"/>' for part, kind in (
                ("workbook", "sheet.main"), ("worksheets/sheet1", "worksheet"), ("styles", "styles")))
        + "</Types>",
        "_rels/.rels": f'{head}<Relationships xmlns="{_PACKAGE}/relationships"><Relationship Id="rId1" '
        f'Type="{_REL}/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'{head}<workbook xmlns="{_MAIN}" xmlns:r="{_REL}"><sheets>'
        '<sheet name="OsintPeek" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": f'{head}<Relationships xmlns="{_PACKAGE}/relationships">'
        f'<Relationship Id="rId1" Type="{_REL}/worksheet" Target="worksheets/sheet1.xml"/>'
        f'<Relationship Id="rId2" Type="{_REL}/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": f'{head}<styleSheet xmlns="{_MAIN}"><fonts count="2"><font/><font><b/></font></fonts>'
        '<fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill '
        'patternType="gray125"/></fill></fills><borders count="1"><border/></borders>'
        '<cellStyleXfs count="1"><xf/></cellStyleXfs><cellXfs count="2"><xf/>'
        '<xf fontId="1" applyFont="1"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f'{head}<worksheet xmlns="{_MAIN}"><sheetViews><sheetView '
        'workbookViewId="0"><pane ySplit="1" topLeftCell="A2" activePane="bottomLeft" state="frozen"/>'
        f'</sheetView></sheetViews><cols><col min="1" max="{len(header)}" width="22" customWidth="1"/></cols>'
        f'<sheetData>{body}</sheetData><autoFilter ref="A1:{_column(len(header))}{len(lines)}"/></worksheet>',
    }
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return out.getvalue()


def ndjson(items: Iterable[dict]) -> str:
    return "".join(json.dumps(i, ensure_ascii=False) + "\n" for i in items)


def md(text: object) -> str:
    """Text from strangers, as text: no links, pictures, tables or HTML of its own."""
    return re.sub(r"([\\`*_{}\[\]()<>#|!~])", r"\\\1", " ".join(str(text).split()))


def md_link(text: object, url: str) -> str:
    if not re.fullmatch(r"https?://[^\s<>]+", url):
        return md(text)
    return f"[{md(text)}](<{url}>)"


def cypher(graph: Graph) -> str:
    """A Neo4j script. MERGE makes it safe to run twice."""
    def value(v: object) -> str:
        return json.dumps(v, ensure_ascii=True)  # its escapes are valid in Cypher, too

    lines = ["CREATE CONSTRAINT osintpeek_id IF NOT EXISTS FOR (n:Entity) REQUIRE n.id IS UNIQUE;"]
    for n in graph.nodes.values():
        rest = ", ".join(f"n.{k} = {value(v)}" for k, v in n.items() if k not in ("id", "type") and v is not None)
        lines.append(f"MERGE (n:Entity {{id: {value(n['id'])}}}) SET n:{n['type'].title()}, {rest};")
    for e in graph.edges.values():
        lines.append(f"MATCH (a:Entity {{id: {value(e['source'])}}}), (b:Entity {{id: {value(e['target'])}}}) "
                     f"MERGE (a)-[r:{e['type'].upper()}]->(b) SET r.weight = {e['weight']};")
    return "\n".join(lines) + "\n"


def graphml(graph: Graph) -> str:
    """For Gephi, yEd, Cytoscape and NetworkX."""
    keys = {"label": "string", "type": "string", "url": "string", "state": "string", "score": "int"}
    out = ['<?xml version="1.0" encoding="UTF-8"?>', '<graphml xmlns="http://graphml.graphdrawing.org/xmlns">']
    out += [f'<key id="{k}" for="node" attr.name="{k}" attr.type="{kind}"/>' for k, kind in keys.items()]
    out += ['<key id="relation" for="edge" attr.name="relation" attr.type="string"/>',
            '<key id="weight" for="edge" attr.name="weight" attr.type="double"/>',
            '<graph id="osintpeek" edgedefault="directed">']
    for n in graph.nodes.values():
        data = "".join(f'<data key="{k}">{_xml(n[k])}</data>' for k in keys if n.get(k) is not None)
        out.append(f"<node id={quoteattr(_ILLEGAL.sub('', n['id']))}>{data}</node>")
    for e in graph.edges.values():
        ends = [quoteattr(_ILLEGAL.sub("", e[k])) for k in ("source", "target")]
        out.append(f'<edge source={ends[0]} target={ends[1]}><data key="relation">{_xml(e["type"])}</data>'
                   f'<data key="weight">{e["weight"]}</data></edge>')
    return "\n".join([*out, "</graph>", "</graphml>"]) + "\n"


async def pdf(html: str) -> bytes:
    """Printed by the optional headless browser, which shapes Arabic text correctly."""
    from .browser import BrowserFetcher

    async with BrowserFetcher() as browser:
        context = await browser._browser.new_context(offline=True)
        try:
            page = await context.new_page()
            # Nothing can be unfolded on paper.
            await page.set_content(html.replace("<details>", "<details open>"), wait_until="load")
            return await page.pdf(format="A4", landscape=True, print_background=True,
                                  margin=dict.fromkeys(("top", "right", "bottom", "left"), "12mm"))
        finally:
            await context.close()
