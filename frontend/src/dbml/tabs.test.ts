import { describe, expect, it } from 'vitest'
import { appendDbmlTab, dbmlTabForSourceOffset, deleteDbmlTab, diagnosticsByDbmlTab, moveDbmlTab, parseDbmlTabs, renameDbmlTab, serializeDbmlTabs, splitDbmlTabBySelection, updateDbmlTabContent } from './tabs'

const TABBED = `// @costruct-dbml-tab {"id":"tab-auth","name":"Auth"}\nTable users {\n  id int [pk]\n}\n\n// @costruct-dbml-tab {"id":"tab-sales","name":"Sales"}\nTable orders {\n  id int [pk]\n}\n`

describe('DBML source tabs', () => {
  it('keeps legacy unmarked source as one byte-identical implicit Main tab', () => {
    const source = 'Table users {\n  id int [pk]\n}\n'
    const parsed = parseDbmlTabs(source)
    expect(parsed.hasExplicitTabs).toBe(false)
    expect(parsed.tabs[0]).toMatchObject({ id: 'main', name: 'Main', explicit: false, content: source })
    expect(serializeDbmlTabs(parsed.tabs)).toBe(source)
    expect(serializeDbmlTabs(updateDbmlTabContent(parsed.tabs, 'main', `${source}// note`))).toBe(`${source}// note`)
  })

  it('round trips costruct1 marker comments and maps source offsets to tabs', () => {
    const parsed = parseDbmlTabs(TABBED)
    expect(parsed.tabs.map(({ id, name }) => [id, name])).toEqual([['tab-auth', 'Auth'], ['tab-sales', 'Sales']])
    expect(serializeDbmlTabs(parsed.tabs)).toBe(TABBED)
    expect(dbmlTabForSourceOffset(parsed.tabs, TABBED.indexOf('Table orders'))?.id).toBe('tab-sales')
  })

  it('creates, renames, reorders, and closes tabs without silent content deletion', () => {
    const parsed = parseDbmlTabs(TABBED).tabs
    const added = appendDbmlTab(parsed, 'Shared', 'Enum status { active }', () => 'tab-shared')!
    expect(appendDbmlTab(added, ' shared ')).toBeNull()
    const renamed = renameDbmlTab(added, 'tab-shared', 'Common')!
    expect(renameDbmlTab(renamed, 'tab-shared', 'Sales')).toBeNull()
    const moved = moveDbmlTab(renamed, 'tab-shared', -1)
    expect(moved.map((tab) => tab.name)).toEqual(['Auth', 'Common', 'Sales'])
    const merged = deleteDbmlTab(moved, 'tab-shared', { mode: 'merge', targetTabId: 'tab-auth' })
    expect(serializeDbmlTabs(merged)).toContain('Enum status')
    expect(deleteDbmlTab(parsed, 'tab-auth', { mode: 'delete' }).map((tab) => tab.name)).toEqual(['Sales'])
  })

  it('moves a Monaco selection into a new tab and localises diagnostics', () => {
    const tabs = parseDbmlTabs('Table users {\n  id int\n}\n\nTable orders {\n  id int\n}\n').tabs
    const split = splitDbmlTabBySelection(tabs, 'main', {
      startLineNumber: 5, startColumn: 1, endLineNumber: 8, endColumn: 1,
    }, 'Sales', () => 'tab-sales')!
    const reparsed = parseDbmlTabs(serializeDbmlTabs(split)).tabs
    const sales = reparsed.find((tab) => tab.id === 'tab-sales')!
    const diagnostics = diagnosticsByDbmlTab(reparsed, [{ startLineNumber: sales.contentStartLine + 1, startColumn: 3, message: 'Broken type' }])
    expect(diagnostics.get('tab-sales')).toEqual([expect.objectContaining({ startLineNumber: 2, startColumn: 3 })])
    expect(reparsed[0].content).not.toContain('Table orders')
  })
})
