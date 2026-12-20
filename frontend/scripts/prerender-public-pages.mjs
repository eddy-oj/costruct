// Renders the public marketing pages to static HTML after `vite build`, so
// search engines and AI crawlers that do not run JavaScript can read them.
// Writes dist/_public/<path>/index.html (served by nginx for those exact
// routes), dist/sitemap.xml and dist/llms.txt. The SPA shell in
// dist/index.html is left untouched for every other route.
import { mkdir, readFile, rm, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { Writable } from 'node:stream'
import { pathToFileURL } from 'node:url'
import { build } from 'vite'

const distDirectory = path.resolve('dist')
const ssrDirectory = path.resolve('dist-prerender')
const publicDirectory = path.join(distDirectory, '_public')

await build({
  logLevel: 'warn',
  build: {
    ssr: 'src/prerender/entry.tsx',
    outDir: ssrDirectory,
    emptyOutDir: true,
    manifest: false,
    rollupOptions: { output: { format: 'es', entryFileNames: '[name].mjs', chunkFileNames: '[name]-[hash].mjs' } },
  },
})

const entry = await import(pathToFileURL(path.join(ssrDirectory, 'entry.mjs')).href)
const { renderToPipeableStream } = await import('react-dom/server')
const { PUBLIC_ORIGIN, PUBLIC_PAGES, PRERENDER_DATA_ELEMENT_ID, prerenderPublicPage, specRows } = entry

const template = await readFile(path.join(distDirectory, 'index.html'), 'utf8')
const manifest = JSON.parse(await readFile(path.join(distDirectory, '.vite', 'manifest.json'), 'utf8'))
const catalogue = await fetchCatalogue()
const renderedAt = Date.now()

// public/og-image.png: the shared 1200x630 preview for every public page.
const OG_IMAGE_ALT = 'co:struct — Let agents move. Govern the work. The ontology layer for people, systems, data and AI agents.'
const escapeHtml = (value) => String(value).replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;')
// JSON inside <script> must not be able to close the element.
const scriptJson = (value) => JSON.stringify(value).replace(/</g, '\\u003c')

if (!template.includes('<title>Costruct</title>') || !template.includes('<div id="root"></div>')) {
  throw new Error('dist/index.html no longer has the <title> and empty #root this script replaces')
}

for (const page of PUBLIC_PAGES) {
  const rendered = prerenderPublicPage(page.path, catalogue)
  const markup = await renderToHtml(rendered.element)
  if (markup.includes('<script')) throw new Error(`${page.path} rendered streaming scripts; a Suspense boundary did not resolve`)
  const html = template
    .replace('<title>Costruct</title>', headFor(page) + assetLinksFor(rendered.modules))
    .replace('<div id="root"></div>', `<div id="root" data-prerendered="">${markup}</div>${dataScriptFor(rendered.queries)}`)
  const outputDirectory = path.join(publicDirectory, page.path)
  await mkdir(outputDirectory, { recursive: true })
  await writeFile(path.join(outputDirectory, 'index.html'), html)
}

await writeFile(path.join(distDirectory, 'sitemap.xml'), sitemap())
await writeFile(path.join(distDirectory, 'llms.txt'), llmsText())
await rm(ssrDirectory, { recursive: true, force: true })
console.log(`Pre-rendered ${PUBLIC_PAGES.length} public pages${catalogue.plans ? '' : ' (pricing without live plans)'}`)

async function fetchCatalogue() {
  // Live plans make the static pricing page useful. If the catalogue cannot be
  // reached at build time, pricing falls back to its loading state.
  const origin = process.env.PRERENDER_CATALOGUE_ORIGIN || PUBLIC_ORIGIN
  const get = async (route) => {
    const response = await fetch(`${origin}/api/v1${route}`, { headers: { accept: 'application/json' }, signal: AbortSignal.timeout(10_000) })
    if (!response.ok) throw new Error(`${route} returned ${response.status}`)
    return response.json()
  }
  try {
    const [plans, creditPacks] = await Promise.all([get('/public/plans'), get('/public/credit-packs')])
    // An API that predates deployment pricing must not seed stale prices.
    if (!Array.isArray(plans) || !plans.every((plan) => plan.deployments)) {
      console.warn(`Prerender: ${origin} serves a catalogue without deployment pricing; pricing renders its loading state`)
      return { creditPacks }
    }
    return { plans, creditPacks }
  } catch (error) {
    console.warn(`Prerender: could not load the public catalogue from ${origin} (${error.message})`)
    return {}
  }
}

function renderToHtml(element) {
  return new Promise((resolve, reject) => {
    let html = ''
    const sink = new Writable({
      write(chunk, _encoding, callback) { html += chunk.toString(); callback() },
      final(callback) { resolve(html); callback() },
    })
    const stream = renderToPipeableStream(element, {
      // Wait for lazy sections so the static page carries their content.
      onAllReady() { stream.pipe(sink) },
      onShellError: reject,
      onError: reject,
    })
  })
}

function headFor(page) {
  const url = `${PUBLIC_ORIGIN}${page.path}`
  const tags = [
    `<title>${escapeHtml(page.title)}</title>`,
    `<meta name="description" content="${escapeHtml(page.description)}" />`,
    `<link rel="canonical" href="${url}" />`,
    '<meta property="og:type" content="website" />',
    '<meta property="og:site_name" content="co:struct" />',
    `<meta property="og:title" content="${escapeHtml(page.title)}" />`,
    `<meta property="og:description" content="${escapeHtml(page.description)}" />`,
    `<meta property="og:url" content="${url}" />`,
    `<meta property="og:image" content="${PUBLIC_ORIGIN}/og-image.png" />`,
    '<meta property="og:image:width" content="1200" />',
    '<meta property="og:image:height" content="630" />',
    `<meta property="og:image:alt" content="${escapeHtml(OG_IMAGE_ALT)}" />`,
    '<meta name="twitter:card" content="summary_large_image" />',
    `<meta name="twitter:title" content="${escapeHtml(page.title)}" />`,
    `<meta name="twitter:description" content="${escapeHtml(page.description)}" />`,
    `<meta name="twitter:image" content="${PUBLIC_ORIGIN}/og-image.png" />`,
    `<meta name="twitter:image:alt" content="${escapeHtml(OG_IMAGE_ALT)}" />`,
  ]
  if (page.path === '/') tags.push(`<script type="application/ld+json">${scriptJson(structuredData(page))}</script>`)
  return tags.join('\n    ')
}

function structuredData(page) {
  const organization = { '@type': 'Organization', '@id': `${PUBLIC_ORIGIN}/#organization`, name: 'co:struct', alternateName: ['Costruct', 'co-struct'], url: `${PUBLIC_ORIGIN}/` }
  return {
    '@context': 'https://schema.org',
    '@graph': [
      organization,
      { '@type': 'WebSite', '@id': `${PUBLIC_ORIGIN}/#website`, name: 'co:struct', alternateName: 'Costruct', url: `${PUBLIC_ORIGIN}/`, publisher: { '@id': organization['@id'] } },
      {
        '@type': 'SoftwareApplication',
        name: 'co:struct',
        alternateName: 'Costruct',
        url: `${PUBLIC_ORIGIN}/`,
        description: page.description,
        applicationCategory: 'BusinessApplication',
        operatingSystem: 'Web',
        publisher: { '@id': organization['@id'] },
      },
    ],
  }
}

// Lazy page chunks carry their own CSS. Link it up front so the static page
// is styled before any JavaScript runs, and hint the chunks it will load.
function assetLinksFor(modules) {
  const alreadyLoaded = new Set(collectAssets('index.html').files)
  const css = new Set()
  const scripts = new Set()
  for (const module of modules) {
    if (!manifest[module]) throw new Error(`${module} is not in the Vite manifest`)
    const assets = collectAssets(module)
    assets.css.forEach((file) => css.add(file))
    assets.files.filter((file) => !alreadyLoaded.has(file)).forEach((file) => scripts.add(file))
  }
  const links = [
    ...[...css].map((file) => `<link rel="stylesheet" crossorigin href="/${file}">`),
    ...[...scripts].map((file) => `<link rel="modulepreload" crossorigin href="/${file}">`),
  ]
  return links.length ? `\n    ${links.join('\n    ')}` : ''
}

function collectAssets(key, seen = new Set(), assets = { css: [], files: [] }) {
  if (seen.has(key)) return assets
  seen.add(key)
  const chunk = manifest[key]
  if (!chunk) return assets
  assets.files.push(chunk.file)
  assets.css.push(...(chunk.css ?? []))
  for (const imported of chunk.imports ?? []) collectAssets(imported, seen, assets)
  return assets
}

function dataScriptFor(queries) {
  if (!queries.length) return ''
  return `<script type="application/json" id="${PRERENDER_DATA_ELEMENT_ID}">${scriptJson({ renderedAt, queries })}</script>`
}

function sitemap() {
  const lastmod = new Date(renderedAt).toISOString().slice(0, 10)
  const urls = PUBLIC_PAGES.map((page) => `  <url><loc>${PUBLIC_ORIGIN}${page.path}</loc><lastmod>${lastmod}</lastmod><priority>${page.priority.toFixed(1)}</priority></url>`)
  return `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls.join('\n')}\n</urlset>\n`
}

// https://llmstxt.org — a plain summary for AI assistants, built from the
// same copy and catalogue as the pages so it cannot drift from them.
function llmsText() {
  const pageLink = (page, label) => `- [${label}](${PUBLIC_ORIGIN}${page.path}): ${page.description}`
  const byPath = Object.fromEntries(PUBLIC_PAGES.map((page) => [page.path, page]))
  const areas = [...new Set(specRows.map((row) => row.area))]
  const money = (value) => `$${Number.isInteger(value) ? value : value.toFixed(2)}`
  // Mirrors formatPrice in PricingPage.tsx: Enterprise adds agreed extras and
  // Evaluation is non-production only.
  const planOrder = { free: 0, pro: 1, team: 2, enterprise: 3 }
  const deploymentPrice = (option, plan) => {
    if (!option) return 'unavailable'
    if (option.kind === 'contact') return 'same per-editor pricing plus extras agreed with you; contact us'
    if (option.kind === 'trial') return 'free trial, evaluation only'
    if (option.kind === 'free') return plan.production_use ? `free, including production, for up to ${option.free_up_to_editors} editors` : 'free for non-production use'
    const unit = option.monthly.pricing_unit === 'editor' ? 'per editor' : 'per workspace'
    const from = option.monthly.minimum_seats > 1 ? ` from ${option.monthly.minimum_seats} editors` : ''
    return `${money(option.monthly.amount_usd)} ${unit}/month or ${money(option.yearly.amount_usd)} ${unit}/year${from}`
  }
  const planLine = (plan) => {
    const hosted = deploymentPrice(plan.deployments?.hosted, plan)
    const selfHosted = deploymentPrice(plan.deployments?.self_hosted, plan)
    return `- **${plan.name}** (Costruct-hosted: ${hosted}; self-hosted: ${selfHosted}): ${plan.description}`
  }
  return [
    '# co:struct',
    '',
    `> ${byPath['/'].description}`,
    '',
    'co:struct (also written Costruct) is a web application at https://co-struct.ai. AI agents such as Codex and Claude connect to a project through its MCP (Model Context Protocol) server; their changes arrive as proposals that people review, sign off and version.',
    '',
    '## Pages',
    '',
    pageLink(byPath['/'], 'Home'),
    pageLink(byPath['/technical'], 'Technical spec'),
    pageLink(byPath['/pricing'], 'Pricing'),
    '',
    '## Capabilities',
    ...areas.flatMap((area) => [
      '',
      `### ${area}`,
      '',
      ...specRows.filter((row) => row.area === area).map((row) => `- **${row.capability}**${row.standard ? ` (${row.standard})` : ''}: ${row.detail}`),
    ]),
    ...(catalogue.plans?.length
      ? ['', '## Plans', '', 'Prices in USD per editor; viewers are free and unlimited. Self-hosted is free, including production, for up to 3 editors; from 4 editors every editor is $5 a month. Costruct-hosted is $6 per editor a month. Team has no editor cap; there are no project, diagram, model, process or MCP request charges. AI usage is separate and optional. The source is available under the Business Source License 1.1, free for development, testing, security review and evaluation; larger production use needs a paid plan, and each release becomes AGPL-3.0-or-later four years after first publication.', '', ...[...catalogue.plans].sort((a, b) => (planOrder[a.key] ?? 9) - (planOrder[b.key] ?? 9)).map(planLine)]
      : []),
    '',
    '## Optional',
    '',
    pageLink(byPath['/legal/terms'], 'Terms of service'),
    pageLink(byPath['/legal/privacy'], 'Privacy notice'),
    pageLink(byPath['/legal/cookies'], 'Cookies and storage'),
    '',
  ].join('\n')
}
