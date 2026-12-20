import type { ModelObject } from '../types'

export function DatabaseStartDialog({ databases, onClose, onDesign, onConnect }: { databases: ModelObject[]; onClose: () => void; onDesign: () => void; onConnect: () => void }) {
  return <div className="dialog-backdrop" onMouseDown={(event) => event.target === event.currentTarget && onClose()}>
    <section className="database-start-dialog" role="dialog" aria-modal="true" aria-labelledby="database-start-title">
      <header><div><span>Database</span><h2 id="database-start-title">Add a database</h2><p>Design a model yourself, or generate one by inspecting a live database.</p></div><button type="button" aria-label="Close add database" onClick={onClose}>×</button></header>
      <div className="database-start-dialog__choices">
        <button type="button" onClick={onDesign}><span aria-hidden="true">▤</span><strong>Design a new database</strong><small>Create or import a DBML schema, then place its model on the canvas.</small></button>
        <button type="button" onClick={onConnect}><span aria-hidden="true">⇄</span><strong>Import from a live database</strong><small>{databases.length ? 'Generate a new model, or attach this connection to an existing model.' : 'Inspect the schema, review its DBML, place the model, and keep the live instance connected.'}</small></button>
      </div>
      <footer><button type="button" onClick={onClose}>Cancel</button></footer>
    </section>
  </div>
}
