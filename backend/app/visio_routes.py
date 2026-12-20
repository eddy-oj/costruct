"""Pixel routes matching canvas/engine/edgePath.ts; parity is covered by fixtures."""
from __future__ import annotations
import math


def _simplify(points):
    result = []
    for point in points:
        if result and point == result[-1]:
            continue
        if len(result) >= 2:
            before, current = result[-2:]
            ix, iy = current[0] - before[0], current[1] - before[1]
            ox, oy = point[0] - current[0], point[1] - current[1]
            if abs(ix * oy - iy * ox) < 1e-6 and ix * ox + iy * oy > 0:
                result[-1] = point
                continue
        result.append(point)
    return result


def edge_path_points(edge, start, end):
    waypoints = [(p['x'], p['y']) for p in edge.get('waypoints', [])]
    routing = edge.get('routing', 'straight')
    if routing == 'smoothstep':
        if not waypoints:
            pair = ((edge.get('source') or {}).get('port'), (edge.get('target') or {}).get('port'))
            if pair in [('bottom', 'top'), ('top', 'bottom')]:
                mid = (start[1] + end[1]) / 2
                route = [start, (start[0], mid), (end[0], mid), end]
            else:
                mid = (start[0] + end[0]) / 2
                route = [start, (mid, start[1]), (mid, end[1]), end]
        else:
            route = [start]
            for anchor in [*waypoints, end]:
                current = route[-1]
                if current[0] != anchor[0] and current[1] != anchor[1]:
                    route.append((anchor[0], current[1]))
                route.append(anchor)
        route = _simplify(route)
        rounded = [route[0]]
        for previous, corner, following in zip(route, route[1:], route[2:]):
            incoming_length = math.dist(corner, previous)
            outgoing_length = math.dist(following, corner)
            if not incoming_length or not outgoing_length:
                continue
            incoming = ((corner[0] - previous[0]) / incoming_length, (corner[1] - previous[1]) / incoming_length)
            outgoing = ((following[0] - corner[0]) / outgoing_length, (following[1] - corner[1]) / outgoing_length)
            cross = incoming[0] * outgoing[1] - incoming[1] * outgoing[0]
            if abs(cross) < 1e-6:
                rounded.append(corner)
                continue
            radius = min(18, incoming_length / 2, outgoing_length / 2)
            arc_start = (corner[0] - incoming[0] * radius, corner[1] - incoming[1] * radius)
            arc_end = (corner[0] + outgoing[0] * radius, corner[1] + outgoing[1] * radius)
            centre = (arc_start[0] + outgoing[0] * radius, arc_start[1] + outgoing[1] * radius)
            a = math.atan2(arc_start[1] - centre[1], arc_start[0] - centre[0])
            sweep = math.atan2(arc_end[1] - centre[1], arc_end[0] - centre[0]) - a
            if cross > 0 and sweep < 0:
                sweep += math.tau
            if cross < 0 and sweep > 0:
                sweep -= math.tau
            rounded.append(arc_start)
            for sample in range(1, 6):
                angle = a + sweep * sample / 5
                rounded.append(arc_end if sample == 5 else (centre[0] + math.cos(angle) * radius, centre[1] + math.sin(angle) * radius))
        rounded.append(route[-1])
        return _simplify(rounded)
    if routing == 'curved':
        if len(waypoints) > 1:
            anchors = [start, *waypoints, end]
            points = []
            for segment in range(len(anchors) - 1):
                p0, p1, p2, p3 = anchors[max(0, segment - 1)], anchors[segment], anchors[segment + 1], anchors[min(len(anchors) - 1, segment + 2)]
                for sample in range(0 if segment == 0 else 1, 13):
                    t = sample / 12
                    points.append(p2 if sample == 12 else tuple(.5 * (2 * p1[k] + (-p0[k] + p2[k]) * t + (2*p0[k] - 5*p1[k] + 4*p2[k] - p3[k]) * t*t + (-p0[k] + 3*p1[k] - 3*p2[k] + p3[k]) * t*t*t) for k in (0, 1)))
            return points
        bend = waypoints[0] if waypoints else ((start[0] + end[0]) / 2, min(start[1], end[1]) - 60)
        return [tuple((1-i/24)**2 * start[k] + 2*(1-i/24)*(i/24)*bend[k] + (i/24)**2 * end[k] for k in (0, 1)) for i in range(25)]
    return [start, *waypoints, end]
