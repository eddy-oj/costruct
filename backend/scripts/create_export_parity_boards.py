"""Create dedicated local parity boards through the actual MCP transport.

No credentials are written to disk. The project-scoped, one-hour test token is
revoked before this script exits. Test boards remain available for browser QA.
"""
import argparse
import asyncio
import json
from pathlib import Path
from uuid import uuid4

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

XML = '''<?xml version="1.0"?><definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="Definitions" targetNamespace="urn:export-parity"><process id="ParityProcess" name="MCP process parity"><startEvent id="Start" name="Request received"/><userTask id="Review" name="Review request"/><exclusiveGateway id="Decision" name="Approved?"/><endEvent id="End" name="Complete"/><sequenceFlow id="Flow1" sourceRef="Start" targetRef="Review"/><sequenceFlow id="Flow2" sourceRef="Review" targetRef="Decision"/><sequenceFlow id="Flow3" sourceRef="Decision" targetRef="End"/></process><bpmndi:BPMNDiagram id="Diagram"><bpmndi:BPMNPlane id="Plane" bpmnElement="ParityProcess"><bpmndi:BPMNShape id="StartShape" bpmnElement="Start"><dc:Bounds x="60" y="100" width="40" height="40"/></bpmndi:BPMNShape><bpmndi:BPMNShape id="ReviewShape" bpmnElement="Review"><dc:Bounds x="180" y="80" width="160" height="80"/></bpmndi:BPMNShape><bpmndi:BPMNShape id="DecisionShape" bpmnElement="Decision"><dc:Bounds x="430" y="90" width="60" height="60"/></bpmndi:BPMNShape><bpmndi:BPMNShape id="EndShape" bpmnElement="End"><dc:Bounds x="600" y="100" width="40" height="40"/></bpmndi:BPMNShape><bpmndi:BPMNEdge id="Flow1Edge" bpmnElement="Flow1"><di:waypoint x="100" y="120"/><di:waypoint x="180" y="120"/></bpmndi:BPMNEdge><bpmndi:BPMNEdge id="Flow2Edge" bpmnElement="Flow2"><di:waypoint x="340" y="120"/><di:waypoint x="430" y="120"/></bpmndi:BPMNEdge><bpmndi:BPMNEdge id="Flow3Edge" bpmnElement="Flow3"><di:waypoint x="490" y="120"/><di:waypoint x="600" y="120"/></bpmndi:BPMNEdge></bpmndi:BPMNPlane></bpmndi:BPMNDiagram></definitions>'''


def entity(value):
    if isinstance(value, dict):
        if 'id' in value:
            return value
        for candidate in value.values():
            if isinstance(candidate, dict) and 'id' in candidate:
                return candidate
    raise ValueError(f'No entity identifier in result keys: {list(value)}')


async def run(origin, output, fresh=False):
    output.mkdir(parents=True, exist_ok=True)
    async with httpx.AsyncClient(base_url=origin, timeout=120) as api:
        response = await api.post('/api/v1/auth/demo', json={})
        if response.status_code == 404:
            response = await api.post('/api/v1/auth/login', json={'email':'demo@example.com','password':'demo-password'})
        response.raise_for_status()
        api.headers['Authorization'] = 'Bearer ' + response.json()['access_token']
        saved = json.loads((output/'mcp-fixtures.json').read_text()) if (output/'mcp-fixtures.json').exists() and not fresh else {}
        if saved.get('mixedBoardId'):
            project={'id':saved['projectId']}
        else:
            response = await api.post('/api/v1/projects', json={'name': 'Export parity QA ' + str(uuid4())[:8], 'description': 'Dedicated local test boards: MCP creation followed by browser editing and visual export checks.'})
            response.raise_for_status()
            project = response.json()
        response = await api.post(f"/api/v1/projects/{project['id']}/mcp-tokens", json={
            'name': 'Temporary export parity fixture builder', 'access_level': 'write', 'expires_in_hours': 1,
            'capabilities': ['project.read', 'boards.read', 'boards.write', 'canvas.write', 'objects.read', 'objects.write', 'bpmn.read', 'bpmn.write', 'dbml.read', 'dbml.write'],
        })
        response.raise_for_status()
        token = response.json()
        transcript = json.loads((output/'mcp-transcript.json').read_text()) if saved.get('mixedBoardId') else []
        fixtures = {**saved,'projectId': project['id'], 'origin': origin}
        try:
            async with httpx.AsyncClient(headers={'Authorization': 'Bearer ' + token['raw_token']}, timeout=120) as transport_client:
                async with streamable_http_client(f"{origin}/mcp/{project['id']}/mcp", http_client=transport_client) as transport:
                    async with ClientSession(transport[0], transport[1]) as session:
                        await session.initialize()
                        async def call(tool_name, **args):
                            result = await session.call_tool(tool_name, args)
                            value = result.structuredContent
                            if value is None:
                                texts = [block.text for block in result.content if getattr(block, 'type', None) == 'text']
                                try: value = json.loads(texts[0]) if texts else {}
                                except json.JSONDecodeError: value = {'message': '\n'.join(texts)}
                            if result.isError:
                                raise RuntimeError(f'{tool_name}: {value}')
                            transcript.append({'tool': tool_name, 'result': value})
                            print(tool_name, 'OK', flush=True)
                            return value
                        if not fixtures.get('mixedBoardId'):
                            board = entity(await call('create_board', name='MCP and browser mixed shapes', idempotency_key=str(uuid4())))
                            fixtures['mixedBoardId'] = board['id']
                            fixtures['nodeIds'] = {}
                            for label, kind, x, y in [('MCP rectangle', 'rect', -320, -170), ('MCP circle', 'circle', -50, -170), ('MCP annotation', 'text', -240, 60), ('Offscreen MCP rectangle', 'rect', -120, -1200)]:
                                result = await call('create_canvas_annotation', board_id=board['id'], node_type=kind, label=label, x=x, y=y, width=180 if kind != 'circle' else 110, height=110,
                                    style={'fill': '#10283e', 'stroke': '#64748b', 'textColor': '#e2e8f0'}, idempotency_key=str(uuid4()))
                                fixtures['nodeIds'][label] = entity(result)['id']
                            item = entity(await call('create_model_object', name='MCP reusable item', object_type='item', idempotency_key=str(uuid4())))
                            placement = entity(await call('place_model_object', board_id=board['id'], model_object_id=item['id'], x=220, y=-170, width=180, height=110, style={'fill': '#10283e', 'stroke': '#67e8f9', 'textColor': '#f8fafc'}, idempotency_key=str(uuid4())))
                            fixtures['nodeIds']['MCP reusable item'] = placement['id']
                        if not fixtures.get('bpmnResult'):
                            preview = await call('preview_canonical_bpmn_import', xml=XML, process_xml_id='ParityProcess')
                            imported = await call('import_canonical_bpmn', external_key='parity-' + str(uuid4()), board_name='MCP canonical process export parity', process_xml_id='ParityProcess', diagram_xml_id=preview['selectedView']['diagramXmlId'], view_token=preview['selectedView']['viewToken'], xml=XML, idempotency_key=str(uuid4()))
                            fixtures['bpmnResult'] = imported
                        if not fixtures.get('databaseResult'):
                            database_board = entity(await call('create_board', name='MCP canonical database export parity', idempotency_key=str(uuid4())))
                            fixtures['databaseBoardId'] = database_board['id']
                            database = await call('create_canonical_dbml_database', board_id=database_board['id'], expected_board_revision=0, idempotency_key=str(uuid4()), schema={
                                'name': 'Parity customer database', 'dialect': 'postgres', 'tables': [
                                    {'schema_name': 'public', 'name': 'customers', 'columns': [{'name': 'id', 'data_type': 'uuid', 'primary_key': True, 'not_null': True}, {'name': 'display_name', 'data_type': 'varchar(80)'}]},
                                    {'schema_name': 'public', 'name': 'orders', 'columns': [{'name': 'id', 'data_type': 'uuid', 'primary_key': True}, {'name': 'customer_id', 'data_type': 'uuid'}]},
                                ], 'relationships': [{'key': 'customer-orders', 'from_table': 'public.orders', 'from_columns': ['customer_id'], 'to_table': 'public.customers', 'to_columns': ['id'], 'cardinality': 'many_to_one'}],
                            })
                            fixtures['databaseResult'] = database
                        if not fixtures.get('timelineBoardId'):
                            timeline_board = entity(await call('create_board', name='MCP board and timeline export parity', idempotency_key=str(uuid4())))
                            fixtures['timelineBoardId'] = timeline_board['id']
                            response = await api.post(f"/api/v1/boards/{timeline_board['id']}/timeline-placements", json={'name':'Browser timeline table parity', 'x':-400, 'y':-180, 'width':900, 'height':420, 'range_start':'2026-11-01','range_end':'2026-11-20','include_demo_items':True})
                            response.raise_for_status()
                            fixtures['timelineNodeId'] = response.json()['node']['id']
                            print('Timeline placement created through the application API', flush=True)
        finally:
            revoked = await api.delete(f"/api/v1/projects/{project['id']}/mcp-tokens/{token['id']}")
            revoked.raise_for_status()
            fixtures['mcpTokenRevoked'] = True
            (output / 'mcp-transcript.json').write_text(json.dumps(transcript, indent=2))
            (output / 'mcp-fixtures.json').write_text(json.dumps(fixtures, indent=2))
            print('Test token revoked; fixture board IDs saved.', flush=True)


if __name__ == '__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--origin', required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--fresh', action='store_true', help='Create new dedicated test boards instead of resuming the previous fixture build.')
    args=parser.parse_args()
    asyncio.run(run(args.origin, args.output, args.fresh))
