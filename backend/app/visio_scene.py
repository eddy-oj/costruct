"""Adapt the server's scoped snapshot to the native Visio drawing contract."""
from __future__ import annotations
import math
from .visio_routes import edge_path_points


def prepare_visio_drawing(scene, settings):
    from .mcp_exports import _colour, _number, _palette, _node_rect, _node_label, _edge_points, expand_document_text, document_detail_line
    palette = _palette(settings)
    opacity = lambda value, fallback=1: min(1, max(0, _number(value, fallback)))
    nodes = []
    for source in scene.nodes:
        style, label, payload = source.get('style') or {}, source.get('label') or {}, source.get('payload') or {}
        rect = _node_rect(source)
        kind = source.get('node_type')
        catalogue = kind == 'icon' and any(payload.get(k) for k in ['canvasStockItem', 'modelObjectReference', 'projectUserReference', 'boardReference'])
        shape = 'circle' if kind == 'circle' or payload.get('nodeShape') == 'circle' else 'diamond' if payload.get('nodeShape') == 'diamond' else 'rect'
        radius_default = 0 if payload.get('nodeShape') == 'rectangle' else 14 if kind == 'container' else 2 if kind == 'text' else 9
        radius = style.get('cornerRadius', 'pill' if payload.get('nodeShape') == 'pill' else radius_default)
        radius = min(rect.width, rect.height) / 2 if radius == 'pill' else min(min(rect.width, rect.height) / 2, max(0, _number(radius, radius_default)))
        text = _node_label(source)
        if kind == 'dbmlTable':
            text = '\n'.join([text, *(f'{"◆" if c.get("primaryKey") else "◇" if c.get("unique") else "·"} {c.get("name", "")}\t{c.get("dataType", c.get("data_type", ""))}' for c in payload.get('dbmlColumns', []) if isinstance(c, dict))])
        font = label.get('fontFamily') if label.get('fontFamily') in ['Archivo', 'Arial', 'Georgia', 'Times New Roman', 'Courier New'] else 'Archivo'
        font_size = min(400, max(8, _number(label.get('fontSize'), 14 if catalogue else 16)))
        node = {
            'id': str(source['id']), 'x': rect.x, 'y': rect.y, 'width': rect.width, 'height': rect.height,
            'shape': shape, 'radius': radius if shape == 'rect' else 0,
            'fill': _colour(style.get('fill'), palette['surface']), 'fillOpacity': opacity(style.get('fillOpacity'), .22 if kind == 'container' else 1),
            'stroke': _colour(style.get('stroke'), palette['border']), 'strokeOpacity': opacity(style.get('strokeOpacity'), .9), 'strokeWidth': max(0, _number(style.get('strokeWidth'), 1.5)),
            'text': text, 'textColor': _colour(style.get('textColor'), palette['text']), 'textOpacity': opacity(style.get('textOpacity')),
            'font': font, 'fontSize': font_size, 'bold': catalogue, 'horizontalIcon': False,
            'align': label.get('textAlign') if label.get('textAlign') in ['left', 'right'] else 'center',
            'verticalAlign': label.get('verticalAlign') if label.get('verticalAlign') in ['top', 'bottom'] else 'middle',
        }
        if catalogue:
            anchor = label.get('anchor', 'center')
            horizontal = anchor in ['top', 'top-left', 'top-right', 'bottom', 'left', 'right']
            available = rect.height if horizontal and anchor in ['left', 'right'] else rect.width
            tw = min(available, max(70, *(len(line) * font_size * .56 + 54 for line in text.split('\n')))) if horizontal else available
            lines = sum(max(1, math.ceil(len(line) * font_size * .56 / max(28, tw - (54 if horizontal else 16)))) for line in text.split('\n'))
            th = max(font_size * 1.2 * lines + 8, 38) + (0 if horizontal else 34)
            x, y, rotation = rect.width / 2, rect.height / 2, 0
            if anchor == 'free':
                x += _number(label.get('offsetX'), 0)
                y += _number(label.get('offsetY'), 0)
                rotation = _number(label.get('rotation'), 0)
            elif anchor in ['top', 'top-left', 'top-right']:
                y = min(y, 9 + th / 2)
                if anchor == 'top-left':
                    x = min(x, 9 + (tw - 16) / 2)
                elif anchor == 'top-right':
                    x = max(x, rect.width - 9 - (tw - 16) / 2)
            elif anchor == 'bottom':
                y = max(y, rect.height - 9 - th / 2)
            elif anchor == 'left':
                x, rotation = min(x, 9 + th / 2), -math.pi / 2
            elif anchor == 'right':
                x, rotation = max(x, rect.width - 9 - th / 2), math.pi / 2
            node.update(icon=str(payload.get('icon') or '★'), horizontalIcon=horizontal, textX=x, textY=y, textWidth=tw, textHeight=th, textAngle=rotation)
        nodes.append(node)
    by_id = {str(n['id']): n for n in (scene.endpoint_nodes or scene.nodes)}
    edges = []
    for source in scene.edges:
        style = source.get('style') or {}
        endpoints = _edge_points(source, by_id)
        # Invalid waypoint values receive the same finite fallbacks as the scope builder.
        route_source = {**source, 'waypoints': [{'x': x, 'y': y} for x, y in endpoints[1:-1]]}
        route = edge_path_points(route_source, endpoints[0], endpoints[-1])
        edges.append({'id': str(source['id']), 'source': source.get('source_node_id'), 'target': source.get('target_node_id'), 'points': [{'x': x, 'y': y} for x, y in route], 'stroke': _colour(style.get('stroke'), palette['edge']), 'width': max(1, _number(style.get('strokeWidth'), 2)), 'dashed': style.get('lineStyle') == 'dashed', 'dotted': style.get('lineStyle') == 'dotted', 'directed': bool(source.get('directed')), 'text': str(source.get('label') or ''), 'textColor': _colour(style.get('labelTextColor'), palette['text'])})
    points = [(p['x'], p['y']) for e in edges for p in e['points']]
    for node in nodes:
        angle = node.get('textAngle', 0)
        w, h = node.get('textWidth', node['width']), node.get('textHeight', node['height'])
        hw, hh = (abs(math.cos(angle)) * w + abs(math.sin(angle)) * h) / 2, (abs(math.sin(angle)) * w + abs(math.cos(angle)) * h) / 2
        x, y = node['x'] + node.get('textX', node['width'] / 2), node['y'] + node.get('textY', node['height'] / 2)
        points.extend([(x - hw, y - hh), (x + hw, y + hh)])
    bounds = scene.bounds
    x1 = min(bounds.x, *(x - 32 for x, _ in points)) if points else bounds.x
    y1 = min(bounds.y, *(y - 32 for _, y in points)) if points else bounds.y
    x2 = max(bounds.right, *(x + 32 for x, _ in points)) if points else bounds.right
    y2 = max(bounds.bottom, *(y + 32 for _, y in points)) if points else bounds.bottom
    document = settings.get('document') or {}
    decorations = []

    def add_text(text, align, x, y, width):
        if not text:
            return
        decorations.append({'id': f'export-document-{len(decorations)}', 'x': x, 'y': y, 'width': width, 'height': 20, 'shape': 'rect', 'radius': 0, 'fill': palette['background'], 'fillOpacity': 0, 'stroke': palette['border'], 'strokeOpacity': 0, 'strokeWidth': 0, 'text': expand_document_text(text, scene, settings), 'textColor': palette['text'], 'textOpacity': 1, 'font': 'Arial', 'fontSize': 10, 'align': align, 'verticalAlign': 'middle'})

    details = ' | '.join(filter(None, [document.get('title') or scene.board.get('name', ''), document_detail_line(scene, settings)]))
    width = x2 - x1
    add_text(details, 'left', x1 + 8, y1 - 28, width - 16)
    slots = [(document.get(prefix + suffix, ''), align, vertical) for prefix, vertical in [('header', 'top'), ('footer', 'bottom')] for suffix, align in [('Left', 'left'), ('Centre', 'center'), ('Right', 'right')]]
    for text, align, vertical in slots:
        add_text(text, align, x1 + (width / 3 if align == 'center' else width * 2 / 3 if align == 'right' else 0), y1 - 50 if vertical == 'top' else y2 + 4, width / 3)
    top = y1 - 56 if details or any(text and side == 'top' for text, _, side in slots) else y1
    bottom = y2 + 28 if any(text and side == 'bottom' for text, _, side in slots) else y2
    return {'nodes': nodes + decorations, 'edges': edges, 'order': [e['id'] for e in edges] + [n['id'] for n in nodes + decorations], 'bounds': {'x': x1, 'y': top, 'width': width, 'height': bottom - top}, 'background': None if settings['transparentBackground'] else _colour(settings.get('backgroundColor'), palette['background']), 'title': document.get('title') or scene.board.get('name', ''), 'author': document.get('author', '')}
