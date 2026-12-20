import { describe, expect, it } from 'vitest'

import type { CanvasNode } from '../types'
import { agentActivityBinding, agentActivityAccessibleDescription } from './bpmnAgentActivityBinding'

function nodeWithBinding(binding: unknown): CanvasNode {
  return { payload: { bpmn_agent_activity_binding: binding } } as CanvasNode
}

describe('classification-only BPMN activity metadata', () => {
  it('keeps the AI classification while discarding an older task implementation state', () => {
    const node = nodeWithBinding({
      schema_version: 3,
      agent_classification: 'non-deterministic',
      implementation_state: 'design-only',
    })

    expect(agentActivityBinding(node)).toEqual({
      schema_version: 3,
      agent_classification: 'non-deterministic',
    })
    expect(agentActivityAccessibleDescription(node)).toBe(
      'Execution classification: Non-deterministic AI.',
    )
  })

  it('rejects an unknown AI classification', () => {
    expect(agentActivityBinding(nodeWithBinding({
      schema_version: 3,
      agent_classification: 'partly-deterministic',
    }))).toBeNull()
  })
})
