"""Native VSDX shapes and glue; pixel contract matches frontend/canvas/vsdxWriter.ts.

The server owns export authorization/scope. This module only serializes the
immutable drawing it is given. It never reads or changes application state.
"""
from __future__ import annotations

import io
import math
import re
import zipfile
from html import escape
from typing import Any

NS = 'http://schemas.microsoft.com/office/visio/2012/main'
REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'


def xml(value: Any) -> str:
    return escape(re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(value)), quote=True)


def num(value: float) -> str:
    if not math.isfinite(value):
        raise ValueError('Cannot export non-finite Visio geometry')
    return f'{value:.9f}'.rstrip('0').rstrip('.') if value else '0'


def cell(name: str, value: Any, formula: str | None = None) -> str:
    v = num(value) if isinstance(value, (int, float)) else xml(value)
    f = f' F="{xml(formula)}"' if formula else ''
    return f'<Cell N="{name}" V="{v}"{f}/>'


def cells(values: dict[str, Any]) -> str:
    return ''.join(cell(k, v) for k, v in values.items())


def row(index: int, body: str, kind: str | None = None) -> str:
    t = f' T="{kind}"' if kind else ''
    return f'<Row IX="{index}"{t}>{body}</Row>'


def section(name: str, body: str) -> str:
    return f'<Section N="{name}">{body}</Section>'


def point_row(index: int, x: float, y: float, fx: str | None = None, fy: str | None = None) -> str:
    return row(index, cell('X', x, fx) + cell('Y', y, fy), 'MoveTo' if index == 1 else 'LineTo')


def geometry(body: str, no_fill: bool = False) -> str:
    return f'<Section N="Geometry" IX="0">{cell("NoFill", int(no_fill))}{cell("NoLine", 0)}{body}</Section>'


def node_geometry(node: dict) -> str:
    w, h = node['width'] / 96, node['height'] / 96
    if node['shape'] == 'circle':
        return geometry(row(1, cell('X', w / 2, 'Width*0.5') + cell('Y', h / 2, 'Height*0.5') + cell('A', w, 'Width') + cell('B', h / 2, 'Height*0.5') + cell('C', w / 2, 'Width*0.5') + cell('D', h, 'Height'), 'Ellipse'))
    if node['shape'] == 'rect' and node['radius'] > 0:
        r = min(node['radius'] / 96, w / 2, h / 2)
        corners = [(w - r, r, -math.pi / 2), (w - r, h - r, 0), (r, h - r, math.pi / 2), (r, r, math.pi)]
        points = [(cx + r * math.cos(start + i * math.pi / 10), cy + r * math.sin(start + i * math.pi / 10)) for cx, cy, start in corners for i in range(6)]
        points.append(points[0])
        return geometry(''.join(point_row(i + 1, x, y, f'Width*{num(x / w)}', f'Height*{num(y / h)}') for i, (x, y) in enumerate(points)))
    points = [(0.5, 0), (1, 0.5), (0.5, 1), (0, 0.5), (0.5, 0)] if node['shape'] == 'diamond' else [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]
    return geometry(''.join(point_row(i + 1, x * w, y * h, f'Width*{num(x)}', f'Height*{num(y)}') for i, (x, y) in enumerate(points)))


def text_sections(node: dict) -> str:
    return section('Character', row(0, cells({'Font': node['font'], 'Size': node['fontSize'] / 96, 'Color': node['textColor'], 'Style': int(node.get('bold', False)), 'ColorTrans': 1 - node['textOpacity']}))) + section('Paragraph', row(0, cells({'HorzAlign': ['left', 'center', 'right'].index(node['align']), 'SpLine': -1, 'SpBefore': 0, 'SpAfter': 0})))


def write_visio_drawing(drawing: dict) -> bytes:
    bounds = drawing['bounds']
    page_width, page_height = max(1, bounds['width'] / 96), max(1, bounds['height'] / 96)
    ids = {n['id']: i + 1 for i, n in enumerate(drawing['nodes'])}
    nodes = {n['id']: n for n in drawing['nodes']}
    connections: dict[str, list[tuple[float, float]]] = {}
    connects: list[str] = []
    fragments: dict[str, str] = {}

    def page_point(p: dict) -> tuple[float, float]:
        return (p['x'] - bounds['x']) / 96, page_height - (p['y'] - bounds['y']) / 96

    for index, edge in enumerate(drawing['edges']):
        if not edge['points']:
            continue
        shape_id = len(nodes) + index + 1
        start, end = page_point(edge['points'][0]), page_point(edge['points'][-1])
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy)
        angle = math.atan2(dy, dx) if length else 0

        def endpoint(which: str, node_id: str | None, p: tuple[float, float], world: dict) -> str:
            node = nodes.get(node_id)
            formula = None
            if node:
                local = ((world['x'] - node['x']) / node['width'], 1 - (world['y'] - node['y']) / node['height'])
                points = connections.setdefault(node_id, [])
                ix = next((i for i, (x, y) in enumerate(points) if abs(x - local[0]) < 1e-8 and abs(y - local[1]) < 1e-8), len(points))
                if ix == len(points):
                    points.append(local)
                formula = f'PAR(PNT(Sheet.{ids[node_id]}!Connections.X{ix + 1},Sheet.{ids[node_id]}!Connections.Y{ix + 1}))'
                connects.append(f'<Connect FromSheet="{shape_id}" FromCell="{which}X" FromPart="{9 if which == "Begin" else 12}" ToSheet="{ids[node_id]}" ToCell="Connections.X{ix + 1}" ToPart="{100 + ix}"/>')
            return cell(which + 'X', p[0], formula) + cell(which + 'Y', p[1], formula) + (cell('BegTrigger' if which == 'Begin' else 'EndTrigger', 0, f'_XFTRIGGER(Sheet.{ids[node_id]}!EventXFMod)') if node else '')

        local = []
        for point in edge['points']:
            px, py = page_point(point)
            x, y = px - start[0], py - start[1]
            local.append((x * math.cos(angle) + y * math.sin(angle), -x * math.sin(angle) + y * math.cos(angle)))
        tw = max(1, min(3, length))
        fragments[edge['id']] = (
            f'<Shape ID="{shape_id}" NameU="Dynamic connector.{index + 1}" Type="Shape">'
            + cell('ObjType', 2) + cell('PinX', (start[0] + end[0]) / 2, '(BeginX+EndX)*0.5') + cell('PinY', (start[1] + end[1]) / 2, '(BeginY+EndY)*0.5')
            + cell('Width', length, 'SQRT((EndX-BeginX)^2+(EndY-BeginY)^2)') + cell('Height', 0) + cell('LocPinX', length / 2, 'Width*0.5') + cell('LocPinY', 0) + cell('Angle', angle, 'ATAN2(EndY-BeginY,EndX-BeginX)')
            + endpoint('Begin', edge.get('source'), start, edge['points'][0]) + endpoint('End', edge.get('target'), end, edge['points'][-1])
            + cells({'LineColor': edge['stroke'], 'LineWeight': edge['width'] / 96, 'LinePattern': 3 if edge.get('dotted') else 2 if edge['dashed'] else 1, 'EndArrow': 4 if edge['directed'] else 0, 'EndArrowSize': 2, 'FillPattern': 0})
            + cell('TxtPinX', length / 2, 'Width*0.5') + cells({'TxtPinY': 0, 'TxtWidth': tw, 'TxtHeight': .3}) + cell('TxtLocPinX', tw / 2, 'TxtWidth*0.5') + cell('TxtLocPinY', .15, 'TxtHeight*0.5') + cell('TxtAngle', -angle, '-Angle')
            + section('Character', row(0, cells({'Font': 'Arial', 'Size': 12 / 96, 'Color': edge['textColor']}))) + section('Paragraph', row(0, cell('HorzAlign', 1)))
            + geometry(''.join(point_row(i + 1, x, y, f'Width*{num(x / length)}' if length else None) for i, (x, y) in enumerate(local)), True)
            + f'<Text>{xml(edge["text"])}</Text></Shape>'
        )
    child_id = len(nodes) + len(drawing['edges']) + 2
    for node in drawing['nodes']:
        shape_id = ids[node['id']]
        px, py = page_point(node)
        w, h = node['width'] / 96, node['height'] / 96
        tx = node.get('textX', node['width'] / 2) / 96
        ty = (node['height'] - node.get('textY', node['height'] / 2)) / 96
        tw, th = node.get('textWidth', node['width']) / 96, node.get('textHeight', node['height']) / 96
        icon_shape = ''
        if node.get('icon'):
            rotation = -node.get('textAngle', 0)
            ox, oy = (-tw / 2 + 23 / 96, 0) if node.get('horizontalIcon') else (0, th / 2 - 15 / 96)
            ix, iy = tx + ox * math.cos(rotation) - oy * math.sin(rotation), ty + ox * math.sin(rotation) + oy * math.cos(rotation)
            icon_shape = f'<Shapes><Shape ID="{child_id}" NameU="Icon.{shape_id}" Type="Shape">' + cell('PinX', ix, f'Sheet.{shape_id}!Width*{num(ix / w)}') + cell('PinY', iy, f'Sheet.{shape_id}!Height*{num(iy / h)}') + cells({'Width': 38 / 96, 'Height': 38 / 96, 'LocPinX': 19 / 96, 'LocPinY': 19 / 96, 'Angle': rotation, 'FillPattern': 0, 'LinePattern': 0, 'VerticalAlign': 1, 'LeftMargin': 0, 'RightMargin': 0, 'TopMargin': 0, 'BottomMargin': 0}) + text_sections({**node, 'font': 'Arial', 'fontSize': 30, 'bold': True, 'align': 'center'}) + f'<Text>{xml(node["icon"])}</Text></Shape></Shapes>'
            child_id += 1
            sx, sy = (22 / 96, 0) if node.get('horizontalIcon') else (0, -17 / 96)
            tx += sx * math.cos(rotation) - sy * math.sin(rotation)
            ty += sx * math.sin(rotation) + sy * math.cos(rotation)
            if node.get('horizontalIcon'):
                tw = max(28 / 96, tw - 44 / 96)
            else:
                th = max(node['fontSize'] * 1.2 / 96, th - 34 / 96)
        connection_rows = ''.join(row(i, cell('X', x * w, f'Width*{num(x)}') + cell('Y', y * h, f'Height*{num(y)}') + cells({'DirX': 0, 'DirY': 0, 'Type': 0})) for i, (x, y) in enumerate(connections.get(node['id'], [])))
        fragments[node['id']] = (
            f'<Shape ID="{shape_id}" NameU="Shape.{shape_id}" Type="{"Group" if node.get("icon") else "Shape"}">'
            + cells({'PinX': px + w / 2, 'PinY': py - h / 2, 'Width': w, 'Height': h}) + cell('LocPinX', w / 2, 'Width*0.5') + cell('LocPinY', h / 2, 'Height*0.5') + cell('Angle', 0)
            + cells({'FillForegnd': node['fill'], 'FillPattern': int(node['fillOpacity'] > 0), 'FillForegndTrans': 1 - node['fillOpacity'], 'LineColor': node['stroke'], 'LinePattern': int(node['strokeOpacity'] > 0), 'LineColorTrans': 1 - node['strokeOpacity'], 'LineWeight': node['strokeWidth'] / 96, 'Rounding': node['radius'] / 96, 'VerticalAlign': ['top', 'middle', 'bottom'].index(node['verticalAlign']), 'LeftMargin': 8 / 96, 'RightMargin': 8 / 96, 'TopMargin': 4 / 96, 'BottomMargin': 4 / 96})
            + cell('TxtPinX', tx, f'Width*{num(tx / w)}') + cell('TxtPinY', ty, f'Height*{num(ty / h)}') + cell('TxtWidth', tw, f'Width*{num(tw / w)}') + cell('TxtHeight', th, f'Height*{num(th / h)}') + cell('TxtLocPinX', tw / 2, 'TxtWidth*0.5') + cell('TxtLocPinY', th / 2, 'TxtHeight*0.5') + cell('TxtAngle', -node.get('textAngle', 0))
            + text_sections(node) + (section('Connection', connection_rows) if connection_rows else '') + node_geometry(node) + f'<Text>{xml(node["text"])}</Text>{icon_shape}</Shape>'
        )
    background = ''
    if drawing.get('background'):
        background = f'<Shape ID="{len(nodes) + len(drawing["edges"]) + 1}" NameU="Page background" Type="Shape">' + cells({'PinX': page_width / 2, 'PinY': page_height / 2, 'Width': page_width, 'Height': page_height, 'LocPinX': page_width / 2, 'LocPinY': page_height / 2, 'FillForegnd': drawing['background'], 'FillPattern': 1, 'LinePattern': 0, 'LockSelect': 1}) + geometry(''.join(point_row(i + 1, x, y) for i, (x, y) in enumerate([(0, 0), (page_width, 0), (page_width, page_height), (0, page_height), (0, 0)]))) + '</Shape>'
    header = '<?xml version="1.0" encoding="UTF-8"?>'

    def rels(body: str) -> str:
        return header + '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">' + body + '</Relationships>'

    def relation(kind: str, target: str) -> str:
        return f'<Relationship Id="rId1" Type="http://schemas.microsoft.com/visio/2010/relationships/{kind}" Target="{target}"/>'

    fonts = list(dict.fromkeys(['Arial', *(n['font'] for n in drawing['nodes'])]))
    files = {
        '[Content_Types].xml': header + '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/visio/document.xml" ContentType="application/vnd.ms-visio.drawing.main+xml"/><Override PartName="/visio/pages/pages.xml" ContentType="application/vnd.ms-visio.pages+xml"/><Override PartName="/visio/pages/page1.xml" ContentType="application/vnd.ms-visio.page+xml"/><Override PartName="/docProps/core.xml" ContentType="application/vnd.openxmlformats-package.core-properties+xml"/></Types>',
        '_rels/.rels': rels(relation('document', 'visio/document.xml') + '<Relationship Id="rId2" Type="http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties" Target="docProps/core.xml"/>'),
        'docProps/core.xml': header + f'<cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties" xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{xml(drawing["title"])}</dc:title><dc:creator>{xml(drawing["author"])}</dc:creator></cp:coreProperties>',
        'visio/document.xml': header + f'<VisioDocument xmlns="{NS}" xmlns:r="{REL}" xml:space="preserve"><DocumentSettings/><FaceNames>' + ''.join(f'<FaceName NameU="{xml(font)}"/>' for font in fonts) + '</FaceNames></VisioDocument>',
        'visio/_rels/document.xml.rels': rels(relation('pages', 'pages/pages.xml')),
        'visio/pages/pages.xml': header + f'<Pages xmlns="{NS}" xmlns:r="{REL}"><Page ID="0" Name="{xml(drawing["title"] or "Page-1")}" NameU="Page-1"><PageSheet>' + cells({'PageWidth': page_width, 'PageHeight': page_height, 'PageScale': 1, 'DrawingScale': 1}) + '</PageSheet><Rel r:id="rId1"/></Page></Pages>',
        'visio/pages/_rels/pages.xml.rels': rels(relation('page', 'page1.xml')),
        'visio/pages/page1.xml': header + f'<PageContents xmlns="{NS}" xmlns:r="{REL}" xml:space="preserve"><Shapes>{background}' + ''.join(fragments.get(i, '') for i in drawing['order']) + '</Shapes>' + ('<Connects>' + ''.join(connects) + '</Connects>' if connects else '') + '</PageContents>',
    }
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for name, value in sorted(files.items()):
            info = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, value.encode('utf-8'))
    return output.getvalue()
