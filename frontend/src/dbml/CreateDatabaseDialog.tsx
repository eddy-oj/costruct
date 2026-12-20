import { useState, type FormEvent } from 'react'
import { shouldAutoFocusModalInput } from '../modalInputFocus'
import { DBML_DIALECTS, parseDbml, starterDbml } from './domain'
import { DbmlImportDialog } from './DbmlImportDialog'

export interface CreateDatabaseValue {
  name: string
  dialect: string
  content: string
}

export function CreateDatabaseDialog({ onClose, onCreate }: { onClose: () => void; onCreate: (value: CreateDatabaseValue) => void }) {
  const [name, setName] = useState('')
  const [dialect, setDialect] = useState('postgres')
  const [includeExample, setIncludeExample] = useState(true)
  const [importedContent, setImportedContent] = useState('')
  const [importOpen, setImportOpen] = useState(false)
  const [error, setError] = useState('')

  const submit = async (event: FormEvent) => {
    event.preventDefault()
    const databaseName = name.trim()
    if (!databaseName) return setError('Name is required.')
    const content = importedContent || (includeExample ? starterDbml(databaseName) : `Project ${databaseName.replace(/\W/g, '_')} {\n}\n`)
    try {
      await parseDbml(content)
      onCreate({ name: databaseName, dialect, content })
    } catch (reason) { setError((reason as Error).message) }
  }

  const tableCount = (importedContent.match(/\bTable\s+/g) || []).length
  return <>
    <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
      <form className="database-create-dialog" role="dialog" aria-modal="true" aria-labelledby="database-create-title" onSubmit={(event) => void submit(event)} data-testid="create-database-modal">
        <header><div><span>Data model</span><h2 id="database-create-title">New database</h2><p>Creates a managed DBML container on this board.</p></div><button type="button" aria-label="Close new database" onClick={onClose}>×</button></header>
        <div className="database-create-dialog__body">
          <label>Name<input autoFocus={shouldAutoFocusModalInput()} value={name} onChange={(event) => { setName(event.target.value); setError('') }} placeholder="e.g. orders_db" data-testid="create-database-name-input" /></label>
          <label>Dialect<select value={dialect} onChange={(event) => setDialect(event.target.value)} data-testid="create-database-dialect-select">
            {DBML_DIALECTS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
          </select></label>
          <label className={`database-create-dialog__check ${importedContent ? 'disabled' : ''}`}><input type="checkbox" checked={includeExample && !importedContent} disabled={Boolean(importedContent)} onChange={(event) => setIncludeExample(event.target.checked)} /><span><strong>Start with an example table</strong><small>Adds a starter users table.</small></span></label>
          <section className="database-create-dialog__import">
            <div><strong>Import DDL</strong><span>{importedContent ? `${tableCount} imported table${tableCount === 1 ? '' : 's'} ready` : 'Create from pasted SQL instead of the starter schema.'}</span></div>
            {importedContent && <button type="button" onClick={() => setImportedContent('')}>Clear</button>}
            <button type="button" className="primary-button" onClick={() => setImportOpen(true)} data-testid="create-database-import-ddl">Import</button>
          </section>
          {error && <p className="dbml-message dbml-message--error" role="alert">{error}</p>}
        </div>
        <footer><button type="button" onClick={onClose}>Cancel</button><button className="primary-button" disabled={!name.trim()} data-testid="create-database-submit">Choose placement</button></footer>
      </form>
    </div>
    <DbmlImportDialog open={importOpen} appendEnabled={false} title="Import DDL for new database" initialDialect={dialect} onClose={() => setImportOpen(false)} onImport={(content, sourceDialect) => { setImportedContent(content); setDialect(sourceDialect); setIncludeExample(false) }} />
  </>
}
