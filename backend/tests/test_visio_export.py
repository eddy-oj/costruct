from __future__ import annotations
import copy
import importlib.util
import json
import math
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
import zipfile
from io import BytesIO

import pytest
from app.mcp_exports import build_scene, normalize_settings, render_export
from app.visio_scene import prepare_visio_drawing
from app.visio_routes import edge_path_points

ROOT = Path(__file__).resolve().parents[2]
SNAPSHOT = json.loads((ROOT / 'test-fixtures/visio/payroll.json').read_text())
EXPECTED = json.loads((ROOT / 'test-fixtures/visio/payroll-geometry.json').read_text())
V = '{http://schemas.microsoft.com/office/visio/2012/main}'


def equivalent(actual, expected):
    if isinstance(expected, dict):
        for key, value in expected.items():
            equivalent(actual[key], value)
    elif isinstance(expected, list):
        assert len(actual) == len(expected)
        for left, right in zip(actual, expected):
            equivalent(left, right)
    elif isinstance(expected, (float, int)) and not isinstance(expected, bool):
        assert actual == pytest.approx(expected, abs=1e-7)
    else:
        assert actual == expected


def test_payroll_geometry_matches_frontend_contract():
    snapshot = copy.deepcopy(SNAPSHOT)
    settings = normalize_settings(format='vsdx')
    drawing = prepare_visio_drawing(build_scene(snapshot, settings), settings)
    equivalent(drawing['nodes'][:48], EXPECTED['nodes'])
    equivalent(drawing['edges'], EXPECTED['edges'])
    assert snapshot == SNAPSHOT
    assert sum(e['dashed'] for e in drawing['edges']) == 25


def test_native_package_structure_is_valid_and_deterministic(tmp_path):
    settings = normalize_settings(format='vsdx')
    first = render_export(SNAPSHOT, settings)
    assert first.data == render_export(SNAPSHOT, settings).data
    file = tmp_path / 'payroll.vsdx'
    file.write_bytes(first.data)
    validator = load_validator()
    result = validator.validate_package(file)
    assert result['connections'] == 84
    with zipfile.ZipFile(BytesIO(first.data)) as archive:
        page = ET.fromstring(archive.read('visio/pages/page1.xml'))
        assert len(page.findall(f'.//{V}Shape[@Type="Group"]')) == 40
        assert len(page.findall(f'.//{V}Cell[@N="LinePattern"][@V="2"]')) == 25
        assert page.find(f'.//{V}Cell[@N="FillForegndTrans"][@V="0.74"]') is not None
        assert len(page.findall(f'.//{V}Cell[@N="Font"][@V="Archivo"]')) >= 48


def load_validator():
    spec = importlib.util.spec_from_file_location('visio_validator', ROOT / 'scripts/check-visio-import.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.skipif(shutil.which('libreoffice') is None, reason='Install LibreOffice to run import acceptance')
def test_payroll_opens_as_a_visible_editable_drawing(tmp_path):
    file = tmp_path / 'payroll.vsdx'
    file.write_bytes(render_export(SNAPSHOT, normalize_settings(format='vsdx')).data)
    assert load_validator().check_import(file, 48)['rendered_texts'] >= 48


@pytest.mark.parametrize('theme', ['light', 'dark'])
def test_scopes_visibility_shapes_and_empty_canvas(theme):
    snapshot = copy.deepcopy(SNAPSHOT)
    snapshot['nodes'][0]['payload']['nodeShape'] = 'circle'
    snapshot['nodes'][1]['payload']['nodeShape'] = 'diamond'
    snapshot['nodes'][2]['hidden'] = True
    settings = normalize_settings(format='vsdx', theme=theme)
    drawing = prepare_visio_drawing(build_scene(snapshot, settings), settings)
    assert next(n for n in drawing['nodes'] if n['id'] == snapshot['nodes'][0]['id'])['shape'] == 'circle'
    assert next(n for n in drawing['nodes'] if n['id'] == snapshot['nodes'][1]['id'])['shape'] == 'diamond'
    assert all(n['id'] != 'node-03' for n in drawing['nodes'])
    visible = normalize_settings(format='vsdx', include_hidden_layers=True)
    assert any(n['id'] == 'node-03' for n in prepare_visio_drawing(build_scene(snapshot, visible), visible)['nodes'])
    selected = normalize_settings(format='vsdx', scope='selection', selection_node_ids=['node-01'])
    assert len(build_scene(snapshot, selected).nodes) == 1
    empty = {**snapshot, 'nodes': [], 'edges': []}
    assert render_export(empty, settings).data.startswith(b'PK')


def test_vertical_manual_curved_and_degenerate_routes():
    for edge in [
        {'routing': 'smoothstep', 'source': {'port': 'bottom'}, 'target': {'port': 'top'}},
        {'routing': 'smoothstep', 'waypoints': [{'x': 40, 'y': 50}]},
        {'routing': 'curved'},
        {'routing': 'curved', 'waypoints': [{'x': 20, 'y': 10}, {'x': 70, 'y': 120}]},
    ]:
        points = edge_path_points(edge, (0, 0), (100, 80))
        assert points[0] == (0, 0) and points[-1] == (100, 80)
        assert all(math.isfinite(v) for p in points for v in p)
        assert len(points) > 4
    assert edge_path_points({'routing': 'smoothstep'}, (0, 0), (0, 0)) == [(0, 0)]


def test_current_view_keeps_offscreen_connector_endpoint_without_dangling_glue(tmp_path):
    from test_mcp_exports import sample_snapshot
    snapshot = sample_snapshot()
    snapshot['board']['camera'] = {'focusX': 90, 'focusY': 45, 'zoom': 1, 'viewportWidth': 320, 'viewportHeight': 240}
    settings = normalize_settings(format='vsdx', scope='current_view')
    scene = build_scene(snapshot, settings)
    assert [node['id'] for node in scene.nodes] == ['node-a']
    drawing = prepare_visio_drawing(scene, settings)
    assert drawing['edges'][0]['points'][-1] == {'x': 320, 'y': 220}
    file = tmp_path / 'viewport.vsdx'
    file.write_bytes(render_export(snapshot, settings).data)
    assert load_validator().validate_package(file)['connections'] == 1
