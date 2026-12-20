import { useEffect, useMemo, useState } from 'react'
import { assertSafeDdlText, readSafeDdl } from '../fileSafety'
import { DBML_IMPORT_DIALECTS, importDdl, parseDbml } from './domain'

interface Props {
  open: boolean
  currentContent?: string
  appendEnabled?: boolean
  title?: string
  initialDialect?: string
  onClose: () => void
  onImport: (content: string, dialect: string) => void
}

export function DbmlImportDialog({ open, currentContent = '', appendEnabled = true, title = 'Import database DDL', initialDialect = 'postgres', onClose, onImport }: Props) {
  const supportedInitialDialect = DBML_IMPORT_DIALECTS.some((candidate) => candidate.value === initialDialect) ? initialDialect : 'postgres'
  const [dialect, setDialect] = useState(supportedInitialDialect)
  const [ddl, setDdl] = useState('')
  const [converted, setConverted] = useState('')
  const [mode, setMode] = useState<'replace' | 'append'>('replace')
  const [converting, setConverting] = useState(false)
  const [error, setError] = useState('')
  const [fileName, setFileName] = useState('')

  useEffect(() => {
    if (!open) return
    setDialect(supportedInitialDialect)
    setDdl('')
    setConverted('')
    setMode('replace')
    setConverting(false)
    setError('')
    setFileName('')
  }, [open, supportedInitialDialect])

  const merged = useMemo(() => {
    if (mode === 'replace') return converted
    return [currentContent.trim(), converted.trim()].filter(Boolean).join('\n\n') + (converted ? '\n' : '')
  }, [converted, currentContent, mode])

  if (!open) return null

  const convert = async () => {
    setConverting(true)
    setError('')
    try { assertSafeDdlText(ddl); setConverted(await importDdl(ddl, dialect)) }
    catch (reason) { setError((reason as Error).message) }
    finally { setConverting(false) }
  }

  const useImport = async () => {
    setError('')
    try {
      await parseDbml(merged)
      onImport(merged, dialect)
      onClose()
    } catch (reason) {
      setError((reason as Error).message)
    }
  }

  return <div className="dialog-backdrop dbml-import-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <section className="dbml-import-dialog" role="dialog" aria-modal="true" aria-labelledby="dbml-import-title" data-testid="dbml-ddl-import-modal">
      <header><div><span>Database import</span><h2 id="dbml-import-title">{title}</h2></div><button type="button" aria-label="Close DDL import" onClick={onClose}>×</button></header>
      <div className="dbml-import-dialog__body">
        <section className="dbml-import-dialog__source">
          <div className="dbml-import-dialog__source-row">
            <label>Source system<select value={dialect} onChange={(event) => { setDialect(event.target.value); setConverted(''); setError('') }} data-testid="dbml-ddl-import-dialect">
              {DBML_IMPORT_DIALECTS.map((item) => <option key={item.value} value={item.value}>{item.label}</option>)}
            </select></label>
            <label className="dbml-file-picker">SQL file<span>{fileName || 'Choose .sql or .ddl'}<input type="file" accept=".sql,.ddl,text/plain,application/sql" onChange={async (event) => {
              const file = event.target.files?.[0]
              if (!file) return
              setFileName(file.name)
              setConverted('')
              setError('')
              try { setDdl(await readSafeDdl(file)) }
              catch (reason) { setDdl(''); setError((reason as Error).message) }
              event.target.value = ''
            }} /></span></label>
          </div>
          <label>DDL<textarea value={ddl} onChange={(event) => { setDdl(event.target.value); setConverted(''); setError('') }} placeholder="CREATE TABLE users (...)" spellCheck={false} data-testid="dbml-ddl-import-input" /></label>
          <div className="dbml-import-dialog__actions">
            {appendEnabled && <div className="dbml-segmented" aria-label="Import mode">
              <button type="button" className={mode === 'replace' ? 'active' : ''} onClick={() => setMode('replace')}>Replace</button>
              <button type="button" className={mode === 'append' ? 'active' : ''} onClick={() => setMode('append')}>Append</button>
            </div>}
            <button type="button" className="primary-button" disabled={converting || !ddl.trim()} onClick={() => void convert()} data-testid="dbml-ddl-import-convert">{converting ? 'Converting…' : 'Convert'}</button>
          </div>
        </section>
        <section className="dbml-import-dialog__preview">
          <label>DBML preview<textarea value={merged} readOnly spellCheck={false} data-testid="dbml-ddl-import-preview" /></label>
          {error && <pre className="dbml-message dbml-message--error" role="alert">{error}</pre>}
        </section>
      </div>
      <footer><button type="button" onClick={onClose}>Cancel</button><button type="button" className="primary-button" disabled={!converted.trim()} onClick={() => void useImport()} data-testid="dbml-ddl-import-use">Use in editor</button></footer>
    </section>
  </div>
}
