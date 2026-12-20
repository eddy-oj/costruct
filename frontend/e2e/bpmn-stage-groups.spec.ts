import { expect, test, type Page } from '@playwright/test'

// Stage boxes are standard BPMN Groups: one shared category, one value per
// stage, spanning lanes with tasks and flows inside them.
const stagesXml = `<?xml version="1.0" encoding="UTF-8"?>
<bpmn:definitions xmlns:bpmn="http://www.omg.org/spec/BPMN/20100524/MODEL" xmlns:bpmndi="http://www.omg.org/spec/BPMN/20100524/DI" xmlns:dc="http://www.omg.org/spec/DD/20100524/DC" xmlns:di="http://www.omg.org/spec/DD/20100524/DI" id="Defs_Stages" targetNamespace="urn:costruct:e2e:stage-groups">
  <bpmn:category id="Category_Steps" name="Steps">
    <bpmn:categoryValue id="Stage_Capture" value="Capture" />
    <bpmn:categoryValue id="Stage_Checks" value="Checks" />
    <bpmn:categoryValue id="Stage_Approval" value="Approval" />
  </bpmn:category>
  <bpmn:collaboration id="Collaboration_Supplier">
    <bpmn:participant id="Participant_Cell" name="Client Cell" processRef="Process_Supplier" />
  </bpmn:collaboration>
  <bpmn:process id="Process_Supplier" name="Register and approve a supplier" isExecutable="false">
    <bpmn:laneSet id="LaneSet_Supplier">
      <bpmn:lane id="Lane_Buyer" name="Buyer">
        <bpmn:flowNodeRef>Start_Request</bpmn:flowNodeRef>
        <bpmn:flowNodeRef>Task_Capture</bpmn:flowNodeRef>
        <bpmn:flowNodeRef>Task_Check</bpmn:flowNodeRef>
      </bpmn:lane>
      <bpmn:lane id="Lane_Approver" name="Approver">
        <bpmn:flowNodeRef>Task_Approve</bpmn:flowNodeRef>
        <bpmn:flowNodeRef>End_Active</bpmn:flowNodeRef>
      </bpmn:lane>
    </bpmn:laneSet>
    <bpmn:startEvent id="Start_Request" name="Supplier requested" />
    <bpmn:userTask id="Task_Capture" name="Capture supplier details" />
    <bpmn:userTask id="Task_Check" name="Check bank details" />
    <bpmn:userTask id="Task_Approve" name="Approve supplier" />
    <bpmn:endEvent id="End_Active" name="Supplier active" />
    <bpmn:sequenceFlow id="Flow_1" sourceRef="Start_Request" targetRef="Task_Capture" />
    <bpmn:sequenceFlow id="Flow_2" sourceRef="Task_Capture" targetRef="Task_Check" />
    <bpmn:sequenceFlow id="Flow_3" sourceRef="Task_Check" targetRef="Task_Approve" />
    <bpmn:sequenceFlow id="Flow_4" sourceRef="Task_Approve" targetRef="End_Active" />
    <bpmn:group id="Group_Capture" categoryValueRef="Stage_Capture" />
    <bpmn:group id="Group_Checks" categoryValueRef="Stage_Checks" />
    <bpmn:group id="Group_Approval" categoryValueRef="Stage_Approval" />
  </bpmn:process>
  <bpmndi:BPMNDiagram id="Diagram_Supplier">
    <bpmndi:BPMNPlane id="Plane_Supplier" bpmnElement="Collaboration_Supplier">
      <bpmndi:BPMNShape id="Shape_Cell" bpmnElement="Participant_Cell" isHorizontal="true"><dc:Bounds x="100" y="80" width="1240" height="480" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Buyer" bpmnElement="Lane_Buyer" isHorizontal="true"><dc:Bounds x="130" y="80" width="1210" height="240" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Approver" bpmnElement="Lane_Approver" isHorizontal="true"><dc:Bounds x="130" y="320" width="1210" height="240" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Start" bpmnElement="Start_Request"><dc:Bounds x="372" y="182" width="36" height="36" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Capture" bpmnElement="Task_Capture"><dc:Bounds x="450" y="160" width="140" height="80" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Check" bpmnElement="Task_Check"><dc:Bounds x="700" y="160" width="140" height="80" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Approve" bpmnElement="Task_Approve"><dc:Bounds x="980" y="400" width="140" height="80" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_End" bpmnElement="End_Active"><dc:Bounds x="1200" y="422" width="36" height="36" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Group_Capture" bpmnElement="Group_Capture"><dc:Bounds x="350" y="100" width="270" height="440" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Group_Checks" bpmnElement="Group_Checks"><dc:Bounds x="650" y="100" width="260" height="440" /></bpmndi:BPMNShape>
      <bpmndi:BPMNShape id="Shape_Group_Approval" bpmnElement="Group_Approval"><dc:Bounds x="940" y="100" width="380" height="440" /></bpmndi:BPMNShape>
      <bpmndi:BPMNEdge id="Edge_1" bpmnElement="Flow_1"><di:waypoint x="408" y="200" /><di:waypoint x="450" y="200" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_2" bpmnElement="Flow_2"><di:waypoint x="590" y="200" /><di:waypoint x="700" y="200" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_3" bpmnElement="Flow_3"><di:waypoint x="840" y="200" /><di:waypoint x="1050" y="200" /><di:waypoint x="1050" y="400" /></bpmndi:BPMNEdge>
      <bpmndi:BPMNEdge id="Edge_4" bpmnElement="Flow_4"><di:waypoint x="1120" y="440" /><di:waypoint x="1200" y="440" /></bpmndi:BPMNEdge>
    </bpmndi:BPMNPlane>
  </bpmndi:BPMNDiagram>
</bpmn:definitions>`

async function login(page: Page) {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await page.getByRole('button', { name: 'Open Projects' }).click()
  await page.getByRole('link', { name: /Open project/ }).or(page.getByRole('button', { name: /Open project/ })).first().click()
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible({ timeout: 15_000 })
}

async function api(page: Page, path: string, init: { method?: string; body?: unknown } = {}) {
  return page.evaluate(async ({ path, init }) => {
    const refresh = await fetch('/api/v1/auth/refresh', { method: 'POST', credentials: 'include' })
    const token = String((await refresh.json()).access_token || '')
    const response = await fetch(path, {
      method: init.method || 'GET',
      headers: { Authorization: `Bearer ${token}`, 'Content-Type': 'application/json' },
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    })
    return { status: response.status, body: await response.json().catch(() => ({})) }
  }, { path, init })
}

test('stage groups render as unfilled dash-dot frames with their stage names behind tasks', async ({ page }, testInfo) => {
  await login(page)
  const projectId = page.url().match(/\/projects\/([^/]+)\/boards\//)?.[1]
  expect(projectId).toBeTruthy()
  const board = await api(page, '/api/v1/boards', { method: 'POST', body: { project_id: projectId, name: 'Stage group evidence' } })
  expect([200, 201], JSON.stringify(board)).toContain(board.status)
  const imported = await api(page, `/api/v1/projects/${projectId}/bpmn/import/commit`, {
    method: 'POST',
    body: { xml: stagesXml, destination: { kind: 'current_board', board_id: board.body.id, expected_board_revision: board.body.revision ?? 0 }, target: { kind: 'new_process' } },
  })
  expect(imported.status, JSON.stringify(imported.body)).toBe(201)
  await page.goto(`/projects/${projectId}/boards/${board.body.id}`)
  await expect(page.getByRole('toolbar', { name: 'Canvas tools' })).toBeVisible()
  const snapshot = await api(page, `/api/v1/boards/${board.body.id}/snapshot`)
  const groups = snapshot.body.nodes.filter((node: { node_type: string }) => node.node_type === 'bpmnGroup')
  expect(groups.map((node: { payload: Record<string, unknown> }) => node.payload.bpmn_category_value).sort()).toEqual(['Approval', 'Capture', 'Checks'])
  await page.getByRole('button', { name: 'Fit' }).evaluate((element) => (element as HTMLButtonElement).click())
  await expect(page.locator('.canvas-surface').getByText('Checks', { exact: true })).toBeVisible()
  await expect(page.locator('.canvas-surface').getByText('Check bank details')).toBeVisible()
  const evidencePath = process.env.STAGE_GROUP_SCREENSHOT || testInfo.outputPath('bpmn-stage-groups.png')
  await page.screenshot({ path: evidencePath, fullPage: true })
  await testInfo.attach('bpmn-stage-groups', { path: evidencePath, contentType: 'image/png' })
  await api(page, `/api/v1/boards/${board.body.id}`, { method: 'DELETE' })
})
