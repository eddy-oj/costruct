import { gzipSync } from 'node:zlib'
import { readdir, readFile } from 'node:fs/promises'
import path from 'node:path'

const distDirectory = path.resolve('dist')
const assetsDirectory = path.join(distDirectory, 'assets')
const files = await readdir(assetsDirectory)
const html = await readFile(path.join(distDirectory, 'index.html'), 'utf8')
const manifest = JSON.parse(await readFile(path.join(distDirectory, '.vite', 'manifest.json'), 'utf8'))

const fail = (message) => {
  console.error(`Bundle budget failed: ${message}`)
  process.exitCode = 1
}

const one = (pattern, label) => {
  const matches = files.filter((file) => pattern.test(file))
  if (matches.length !== 1) {
    fail(`expected one ${label} asset, found ${matches.length}`)
    return matches[0]
  }
  return matches[0]
}

const optionalOne = (pattern, label) => {
  const matches = files.filter((file) => pattern.test(file))
  if (matches.length > 1) fail(`expected at most one ${label} asset, found ${matches.length}`)
  return matches[0]
}

const entry = html.match(/<script[^>]+src="\/assets\/([^"]+\.js)"/)?.[1]
const globalStyle = html.match(/<link[^>]+href="\/assets\/([^"]+\.css)"/)?.[1]
const workspace = one(/^Workspace-[^.]+\.js$/, 'workspace')
const workspaceStyle = optionalOne(/^Workspace-[^.]+\.css$/, 'workspace stylesheet')
const dbmlEditorPanel = one(/^DbmlEditorPanel-[^.]+\.js$/, 'DBML editor panel')
const dbmlMonacoEditor = one(/^DbmlMonacoEditor-[^.]+\.js$/, 'DBML Monaco editor')
const dbmlParser = one(/^dbml-parse-[^.]+\.js$/, 'DBML parser')
const bpmnPdf = one(/^bpmnPdfExport-[^.]+\.js$/, 'BPMN PDF adapter')
const databricksDdl = one(/^databricksDdl-[^.]+\.js$/, 'Databricks DDL adapter')

if (!entry) fail('could not resolve the HTML entry script')
if (!globalStyle) fail('could not resolve the global stylesheet')

const sourceCache = new Map()
const source = async (file) => {
  if (!sourceCache.has(file)) sourceCache.set(file, await readFile(path.join(assetsDirectory, file)))
  return sourceCache.get(file)
}

const staticDependencies = async (roots) => {
  const visited = new Set()
  const queue = [...roots]
  while (queue.length) {
    const file = queue.shift()
    if (!file || visited.has(file)) continue
    visited.add(file)
    if (!file.endsWith('.js')) continue
    const text = (await source(file)).toString('utf8')
    for (const match of text.matchAll(/(?:from\s*|import\s*)["']\.\/([^"']+\.js)["']/g)) queue.push(match[1])
  }
  return visited
}

const compressedBytes = async (assetNames) => {
  let bytes = 0
  for (const file of assetNames) bytes += gzipSync(await source(file)).byteLength
  return bytes
}

const manifestEntry = Object.entries(manifest).find(([, record]) => record.isEntry)
const demoEntry = Object.entries(manifest).find(([, record]) => record.src === 'src/PublicProductDemo.tsx')
const manifestStaticKeys = (rootKey) => {
  const visited = new Set()
  const queue = [rootKey]
  while (queue.length) {
    const key = queue.shift()
    if (!key || visited.has(key)) continue
    visited.add(key)
    for (const imported of manifest[key]?.imports || []) queue.push(imported)
  }
  return visited
}
const manifestAssets = (keys) => {
  const assets = new Set()
  for (const key of keys) {
    const record = manifest[key]
    if (!record) continue
    if (record.file) assets.add(record.file)
    for (const css of record.css || []) assets.add(css)
  }
  return assets
}
const manifestDynamicImports = (staticKeys) => {
  const imports = new Set()
  for (const key of staticKeys) {
    for (const dynamicImport of manifest[key]?.dynamicImports || []) imports.add(dynamicImport)
  }
  return imports
}
const compressedDistBytes = async (assetNames) => {
  let bytes = 0
  for (const file of assetNames) bytes += gzipSync(await readFile(path.join(distDirectory, file))).byteLength
  return bytes
}

const coreCandidates = []
for (const file of files.filter((candidate) => candidate.endsWith('.js'))) {
  if ((await source(file)).byteLength > 5_000_000) coreCandidates.push(file)
}
if (coreCandidates.length !== 1) fail(`expected one deferred multi-dialect runtime, found ${coreCandidates.length}`)
const conversionRuntime = coreCandidates[0]

const publicGraph = await staticDependencies([entry])
if (globalStyle) publicGraph.add(globalStyle)
const workspaceGraph = await staticDependencies([entry, workspace])
if (globalStyle) workspaceGraph.add(globalStyle)
if (workspaceStyle) workspaceGraph.add(workspaceStyle)

const publicGzip = await compressedBytes(publicGraph)
const workspaceGzip = await compressedBytes(workspaceGraph)
const parserGzip = dbmlParser ? gzipSync(await source(dbmlParser)).byteLength : Number.POSITIVE_INFINITY
const bpmnPdfGzip = bpmnPdf ? gzipSync(await source(bpmnPdf)).byteLength : Number.POSITIVE_INFINITY
const databricksDdlGzip = databricksDdl ? gzipSync(await source(databricksDdl)).byteLength : Number.POSITIVE_INFINITY
const workspaceSource = workspace ? (await source(workspace)).toString('utf8') : ''
const dbmlEditorPanelSource = dbmlEditorPanel ? (await source(dbmlEditorPanel)).toString('utf8') : ''
const dbmlMonacoGzip = dbmlMonacoEditor ? gzipSync(await source(dbmlMonacoEditor)).byteLength : Number.POSITIVE_INFINITY
const publicManifestKeys = manifestEntry ? manifestStaticKeys(manifestEntry[0]) : new Set()
const publicManifestAssets = manifestAssets(publicManifestKeys)
const publicDynamicImports = manifestDynamicImports(publicManifestKeys)
const demoManifestKeys = demoEntry ? manifestStaticKeys(demoEntry[0]) : new Set()
const demoManifestAssets = manifestAssets(demoManifestKeys)
const incrementalDemoAssets = new Set([...demoManifestAssets].filter((asset) => !publicManifestAssets.has(asset)))
const demoGzip = demoEntry ? await compressedDistBytes(incrementalDemoAssets) : Number.POSITIVE_INFINITY

// The governed DBML catalogue adds one deferred editor surface and a small
// canvas metadata reader. Keep explicit ceilings close to the observed build.
// Allow 1 KiB for the model Explorer search controls shared with the app shell.
// Allow 1 KiB for the nested-lane organiser's lightweight global styling.
// Allow 1 KiB for board-aware browser history and back-navigation state.
// Allow 1 KiB for the public source-code link and its GitHub mark.
const PUBLIC_INITIAL_GZIP_MAX = 150 * 1024
// DBML layouts and BPMN header clearance stay local; the spacing review UI is deferred.
// The shared clearance planner adds approximately 2 KiB gzip to the workspace.
// Allow 1 KiB for connected-edge highlighting and its appearance control.
// Allow 3 KiB for DBML notes tooltips and conceptual inspection controls.
// Allow 2 KiB for atomic multi-object parent drops and their shared resolver.
// Allow 8 KiB for DBML relationship focus, grouped menus, and deterministic
// schema layout previews. These features live on the workspace route.
// Allow 1 KiB for ordinary timeline personal/shared display controls.
// Allow 1 KiB for typed BPMN lane actor metadata.
// Allow 1 KiB for adaptive BPMN lane headers shared by canvas and export surfaces.
const WORKSPACE_ROUTE_GZIP_MAX = 495 * 1024
const DBML_PARSER_GZIP_MAX = 100 * 1024
const BPMN_PDF_GZIP_MAX = 12 * 1024
const DATABRICKS_DDL_GZIP_MAX = 8 * 1024
const DBML_MONACO_GZIP_MAX = 800 * 1024
const PUBLIC_DEMO_GZIP_MAX = 35 * 1024

if (publicGzip > PUBLIC_INITIAL_GZIP_MAX) fail(`public route is ${(publicGzip / 1024).toFixed(1)} KiB gzip; budget is ${PUBLIC_INITIAL_GZIP_MAX / 1024} KiB`)
if (workspaceGzip > WORKSPACE_ROUTE_GZIP_MAX) fail(`workspace static graph is ${(workspaceGzip / 1024).toFixed(1)} KiB gzip; budget is ${WORKSPACE_ROUTE_GZIP_MAX / 1024} KiB`)
if (parserGzip > DBML_PARSER_GZIP_MAX) fail(`DBML parser is ${(parserGzip / 1024).toFixed(1)} KiB gzip; budget is ${DBML_PARSER_GZIP_MAX / 1024} KiB`)
if (bpmnPdfGzip > BPMN_PDF_GZIP_MAX) fail(`BPMN PDF adapter is ${(bpmnPdfGzip / 1024).toFixed(1)} KiB gzip; budget is ${BPMN_PDF_GZIP_MAX / 1024} KiB`)
if (databricksDdlGzip > DATABRICKS_DDL_GZIP_MAX) fail(`Databricks DDL adapter is ${(databricksDdlGzip / 1024).toFixed(1)} KiB gzip; budget is ${DATABRICKS_DDL_GZIP_MAX / 1024} KiB`)
if (dbmlMonacoGzip > DBML_MONACO_GZIP_MAX) fail(`DBML Monaco editor is ${(dbmlMonacoGzip / 1024).toFixed(1)} KiB gzip; budget is ${DBML_MONACO_GZIP_MAX / 1024} KiB`)
if (!manifestEntry) fail('could not resolve the manifest entry')
if (!demoEntry) fail('could not resolve the deferred public demo entry')
if (demoEntry && !demoEntry[1].isDynamicEntry) fail('public demo is not marked as a dynamic entry')
if (demoEntry && publicManifestKeys.has(demoEntry[0])) fail('public demo is in the public manifest static graph')
if (demoEntry && !publicDynamicImports.has(demoEntry[0])) fail('public demo is not directly deferred from the public static graph')
if (demoEntry && ![...demoManifestAssets].some((asset) => asset.endsWith('.css'))) fail('public demo does not own a deferred stylesheet')
if (demoGzip > PUBLIC_DEMO_GZIP_MAX) fail(`deferred public demo is ${(demoGzip / 1024).toFixed(1)} KiB gzip; budget is ${PUBLIC_DEMO_GZIP_MAX / 1024} KiB`)
if (workspace && publicGraph.has(workspace)) fail('workspace is in the public static graph')
if (dbmlParser && publicGraph.has(dbmlParser)) fail('DBML parser is in the public static graph')
if (dbmlParser && workspaceGraph.has(dbmlParser)) fail('DBML parser is in the workspace static graph')
if (bpmnPdf && publicGraph.has(bpmnPdf)) fail('BPMN PDF adapter is in the public static graph')
if (bpmnPdf && workspaceGraph.has(bpmnPdf)) fail('BPMN PDF adapter is in the workspace static graph')
if (databricksDdl && publicGraph.has(databricksDdl)) fail('Databricks DDL adapter is in the public static graph')
if (databricksDdl && workspaceGraph.has(databricksDdl)) fail('Databricks DDL adapter is in the workspace static graph')
if (dbmlMonacoEditor && publicGraph.has(dbmlMonacoEditor)) fail('DBML Monaco editor is in the public static graph')
if (dbmlMonacoEditor && workspaceGraph.has(dbmlMonacoEditor)) fail('DBML Monaco editor is in the workspace static graph')
if (conversionRuntime && publicGraph.has(conversionRuntime)) fail('multi-dialect conversion runtime is in the public static graph')
if (conversionRuntime && workspaceGraph.has(conversionRuntime)) fail('multi-dialect conversion runtime is in the workspace static graph')
if (conversionRuntime && !workspaceSource.includes(`import("./${conversionRuntime}")`)) fail('multi-dialect conversion runtime is not behind a dynamic import')
if (dbmlParser && !workspaceSource.includes(`import("./${dbmlParser}")`)) fail('DBML parser is not behind a dynamic import')
if (bpmnPdf && !workspaceSource.includes(`import("./${bpmnPdf}")`)) fail('BPMN PDF adapter is not behind a dynamic import')
if (databricksDdl && !workspaceSource.includes(`import("./${databricksDdl}")`)) fail('Databricks DDL adapter is not behind a dynamic import')
if (dbmlMonacoEditor && !dbmlEditorPanelSource.includes(`import("./${dbmlMonacoEditor}")`)) fail('DBML Monaco editor is not behind a dynamic import')

if (!process.exitCode) {
  const conversionGzip = conversionRuntime ? gzipSync(await source(conversionRuntime)).byteLength : 0
  console.log('Bundle budgets passed')
  console.log(`  Public initial graph: ${(publicGzip / 1024).toFixed(1)} KiB gzip`)
  console.log(`  Workspace static graph: ${(workspaceGzip / 1024).toFixed(1)} KiB gzip`)
  console.log(`  On-demand DBML parser: ${(parserGzip / 1024).toFixed(1)} KiB gzip`)
  console.log(`  On-demand BPMN PDF adapter: ${(bpmnPdfGzip / 1024).toFixed(1)} KiB gzip`)
  console.log(`  On-demand Databricks DDL adapter: ${(databricksDdlGzip / 1024).toFixed(1)} KiB gzip`)
  console.log(`  On-demand DBML Monaco editor: ${(dbmlMonacoGzip / 1024).toFixed(1)} KiB gzip`)
  console.log(`  Deferred public demo: ${(demoGzip / 1024).toFixed(1)} KiB gzip`)
  console.log(`  Explicit DDL conversion runtime (deferred): ${(conversionGzip / 1024).toFixed(1)} KiB gzip`)
}
