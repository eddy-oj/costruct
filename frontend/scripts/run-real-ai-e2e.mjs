import { spawn, spawnSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { createWriteStream, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from 'node:fs'
import { createServer } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repositoryRoot = resolve(frontendRoot, '..')
const backendRoot = resolve(repositoryRoot, 'backend')
const virtualenvPython = resolve(repositoryRoot, '.venv/bin/python')
const virtualenvUvicorn = resolve(repositoryRoot, '.venv/bin/uvicorn')
const playwright = resolve(frontendRoot, 'node_modules/.bin/playwright')
const vite = resolve(frontendRoot, 'node_modules/.bin/vite')
const platformDefaultModel = 'gpt-5.6-terra'
const platformDefaultDepth = 'medium'
const acceptanceModel = 'gpt-5.6-luna'
const acceptanceDepth = 'low'
const childEnvironmentAllowlist = new Set([
  'PATH', 'LANG', 'LC_ALL', 'LC_CTYPE', 'TZ', 'TMPDIR', 'TEMP', 'TMP',
  'HOME', 'XDG_CACHE_HOME', 'CI', 'PLAYWRIGHT_BROWSERS_PATH',
  'SSL_CERT_FILE', 'SSL_CERT_DIR', 'NODE_EXTRA_CA_CERTS', 'REQUESTS_CA_BUNDLE',
])
const rawArgs = process.argv.slice(2)
const checkOnly = rawArgs.includes('--check') || rawArgs.includes('--list')
const manualBrowser = rawArgs.includes('--manual-browser')
if (checkOnly && manualBrowser) throw new Error('--manual-browser cannot be combined with --check or --list.')
const playwrightArgs = rawArgs.filter((value) => value !== '--check' && value !== '--manual-browser')
if (checkOnly && !playwrightArgs.includes('--list')) playwrightArgs.push('--list')

const ordinaryCap = boundedInteger('REAL_AI_MAX_ORDINARY_CREDITS', 8, 1, 8)
const goalCap = boundedInteger('REAL_AI_GOAL_CREDIT_CAP', 10, 10, 10)
const goalHardCap = 10
const suiteCap = boundedInteger('REAL_AI_MAX_SUITE_CREDITS', 96, 1, 96)
const providerCallCap = boundedInteger('REAL_AI_MAX_PROVIDER_CALLS', 24, 1, 24)
const providerTokenCountCallCap = boundedInteger(
  'REAL_AI_MAX_PROVIDER_TOKEN_COUNT_CALLS', 24, 1, 24,
)
const costCap = boundedNumber('REAL_AI_MAX_ACTUAL_COST_USD', 0.25, 0.01, 0.25)

for (const executable of [virtualenvPython, virtualenvUvicorn, playwright, vite]) {
  if (!existsSync(executable)) throw new Error(`Required test dependency is unavailable: ${executable}`)
}

if (checkOnly) {
  const checkRoot = mkdtempSync(resolve(tmpdir(), 'costruct-real-ai-check-'))
  let result
  try {
    assertSecretBoundaryHelpers()
    assertArtifactPolicy()
    const checkedSource = sourceMetadata()
    if (typeof checkedSource.dirty !== 'boolean' || !Number.isInteger(checkedSource.dirty_entry_count)) {
      throw new Error('Source metadata self-check failed.')
    }
    runChecked(
      virtualenvPython,
      ['-m', 'py_compile', 'scripts/prepare_real_ai_e2e.py'],
      backendRoot,
      allowlistedChildEnvironment(process.env),
    )
    result = spawnSync(playwright, ['test', '-c', 'playwright.real-ai.config.ts', ...playwrightArgs], {
      cwd: frontendRoot,
      env: {
        ...allowlistedChildEnvironment(process.env),
        RUN_REAL_AI_E2E: '0',
        REAL_AI_PROJECT_URL: '/projects/check-project/boards/check-board',
        REAL_AI_EMAIL: 'check@example.invalid',
        REAL_AI_PASSWORD: 'not-used',
        REAL_AI_EXPECTED_MODEL: acceptanceModel,
        REAL_AI_EXPECTED_DEPTH: acceptanceDepth,
        REAL_AI_EXPECTED_PLATFORM_MODEL: platformDefaultModel,
        REAL_AI_EXPECTED_PLATFORM_DEPTH: platformDefaultDepth,
        REAL_AI_SOURCE_COMMIT_SHA: '0000000000000000000000000000000000000000',
        REAL_AI_SOURCE_DIRTY: 'false',
        REAL_AI_SOURCE_DIRTY_ENTRY_COUNT: '0',
        REAL_AI_PLAYWRIGHT_OUTPUT_DIR: resolve(checkRoot, 'test-results'),
        REAL_AI_PLAYWRIGHT_REPORT_DIR: resolve(checkRoot, 'report'),
      },
      encoding: 'utf8',
      maxBuffer: 16 * 1024 * 1024,
    })
  } finally {
    rmSync(checkRoot, { recursive: true, force: true })
  }
  const checkOutput = sanitize(`${result.stdout || ''}${result.stderr || ''}`, [])
  if (checkOutput) process.stdout.write(checkOutput)
  if (result.error) throw result.error
  process.exitCode = result.status ?? 1
} else {
  await runBillableSuite()
}

async function runBillableSuite() {
  if (process.env.RUN_REAL_AI_E2E !== '1' || process.env.REAL_AI_E2E_CONFIRM !== 'use-cheap-real-ai') {
    throw new Error('Real-AI browser tests are opt-in. Set RUN_REAL_AI_E2E=1 and REAL_AI_E2E_CONFIRM=use-cheap-real-ai.')
  }
  assertSecretBoundaryHelpers()
  assertArtifactPolicy()
  const credentialFile = resolveRequiredFile('REAL_AI_OPENAI_ENV_FILE')
  const runId = `${new Date().toISOString().replaceAll(/[:.]/g, '-')}-${randomBytes(5).toString('hex')}`
  const artifactRoot = resolve(process.env.REAL_AI_ARTIFACT_ROOT || resolve(repositoryRoot, 'artifacts/real-ai'), runId)
  mkdirSync(artifactRoot, { recursive: true, mode: 0o700 })
  runChecked(
    virtualenvPython,
    ['scripts/prepare_real_ai_e2e.py', '--check-provider'],
    backendRoot,
    {
      ...allowlistedChildEnvironment(process.env),
      REAL_AI_OPENAI_ENV_FILE: credentialFile,
    },
    artifactRoot,
    [credentialFile],
    'provider-preflight',
  )
  const apiPort = await choosePort('REAL_AI_API_PORT')
  const frontendPort = await choosePort('REAL_AI_FRONTEND_PORT', new Set([apiPort]))
  const apiOrigin = `http://127.0.0.1:${apiPort}`
  const frontendOrigin = `http://127.0.0.1:${frontendPort}`
  const disposableRoot = mkdtempSync(resolve(tmpdir(), 'costruct-real-ai-'))
  const databasePath = resolve(disposableRoot, `real-ai-${runId}.sqlite`)
  const databaseUrl = `sqlite+aiosqlite:///${databasePath}`
  const bootstrapOutput = resolve(disposableRoot, 'bootstrap.json')
  const source = sourceMetadata()
  const secrets = {
    jwt: randomSecret(),
    database: randomSecret(),
    provider: randomSecret(),
    worker: randomSecret(),
  }
  const scrubValues = [...Object.values(secrets), credentialFile, disposableRoot]
  const services = []
  const manifest = {
    run_id: runId,
    started_at: new Date().toISOString(),
    source,
    platform_default_model: platformDefaultModel,
    platform_default_depth: platformDefaultDepth,
    model: acceptanceModel,
    depth: acceptanceDepth,
    feature_flags: {
      specialist_orchestration: true,
      canonical_bpmn: true,
    },
    limits: {
      provider_generation_calls: providerCallCap,
      provider_token_count_control_calls: providerTokenCountCallCap,
      ordinary_credits_per_run: ordinaryCap,
      goal_credits_total: goalCap,
      suite_credits_total: suiteCap,
      actual_cost_usd: costCap,
    },
    reuse_existing_server: false,
    lifecycle: 'fresh-migrate-seed-bootstrap-api-vite-worker-cleanup',
    disposable_database_removed: false,
    result: 'running',
  }

  const sharedEnvironment = {
    ...allowlistedChildEnvironment(process.env),
    ENVIRONMENT: 'development',
    DATABASE_URL: databaseUrl,
    JWT_SECRET: secrets.jwt,
    DATABASE_CONNECTION_SECRET: secrets.database,
    AI_PROVIDER_CREDENTIAL_SECRET: secrets.provider,
    AGENT_WORKER_SECRET: secrets.worker,
    FRONTEND_ORIGIN: frontendOrigin,
    API_PUBLIC_ORIGIN: apiOrigin,
    ALLOWED_HOSTS: 'localhost,127.0.0.1',
    SECURE_COOKIES: 'false',
    REALTIME_BACKEND: 'local',
    MCP_RATE_LIMIT_BACKEND: 'local',
    AI_SPECIALIST_ORCHESTRATION_ENABLED: 'true',
    AI_CANONICAL_BPMN_ENABLED: 'true',
    OPENAI_API_KEY: '',
    OPENAI_API_KEY_ENCRYPTED: '',
    ANTHROPIC_API_KEY: '',
    ANTHROPIC_API_KEY_ENCRYPTED: '',
    OPENAI_MODEL: platformDefaultModel,
    OPENAI_ALLOWED_MODELS: `${platformDefaultModel},${acceptanceModel}`,
    OPENAI_REASONING_EFFORT: platformDefaultDepth,
    REAL_AI_MAX_ORDINARY_CREDITS: String(ordinaryCap),
    REAL_AI_GOAL_CREDIT_CAP: String(goalCap),
  }

  let stopping = false
  const stopEverything = async () => {
    if (stopping) return
    stopping = true
    await Promise.all([...services].reverse().map((service) => stopService(service)))
  }
  const onSignal = async (signal) => {
    manifest.result = `interrupted:${signal}`
    await stopEverything()
    rmSync(disposableRoot, { recursive: true, force: true })
    manifest.disposable_database_removed = true
    manifest.finished_at = new Date().toISOString()
    writeManifest(artifactRoot, manifest)
    process.exit(130)
  }
  process.once('SIGINT', onSignal)
  process.once('SIGTERM', onSignal)

  let exitCode = 1
  try {
    runChecked(virtualenvPython, ['-m', 'alembic', 'upgrade', 'head'], backendRoot, sharedEnvironment, artifactRoot, scrubValues, 'migration')
    runChecked(virtualenvPython, ['-m', 'app.seed'], backendRoot, sharedEnvironment, artifactRoot, scrubValues, 'seed')
    runChecked(
      virtualenvPython,
      ['scripts/prepare_real_ai_e2e.py'],
      backendRoot,
      {
        ...sharedEnvironment,
        REAL_AI_DATABASE_CONFIRM: 'disposable-real-ai-database',
        REAL_AI_BOOTSTRAP_OUTPUT: bootstrapOutput,
        REAL_AI_OPENAI_ENV_FILE: credentialFile,
      },
      artifactRoot,
      scrubValues,
      'bootstrap',
    )
    const bootstrap = JSON.parse(readFileSync(bootstrapOutput, 'utf8'))
    if (
      bootstrap.platform_default_model !== platformDefaultModel
      || bootstrap.platform_default_depth !== platformDefaultDepth
      || bootstrap.model !== acceptanceModel
      || bootstrap.depth !== acceptanceDepth
      || bootstrap.administrative_credit_cap !== goalCap
    ) {
      throw new Error('Disposable bootstrap did not preserve Terra/medium while admitting the required Luna/low acceptance boundary.')
    }
    scrubValues.push(String(bootstrap.email || ''), String(bootstrap.password || ''))
    const releaseGateEnvironment = {
      ...sharedEnvironment,
      REAL_AI_RELEASE_GATE_CONFIRM: 'disposable-real-ai-release-gate',
      REAL_AI_RELEASE_GATE_PROJECT_ID: String(bootstrap.project_id),
      REAL_AI_RELEASE_MAX_PROVIDER_CALLS: String(providerCallCap),
      REAL_AI_RELEASE_MAX_PROVIDER_TOKEN_COUNT_CALLS: String(providerTokenCountCallCap),
      REAL_AI_RELEASE_MAX_ORDINARY_CREDITS: String(ordinaryCap),
      REAL_AI_RELEASE_MAX_SUITE_CREDITS: String(suiteCap),
      REAL_AI_RELEASE_MAX_GOAL_CREDITS: String(goalHardCap),
      REAL_AI_RELEASE_MAX_COST_USD: String(costCap),
    }

    services.push(startService(
      'api',
      virtualenvUvicorn,
      ['app.main:app', '--host', '127.0.0.1', '--port', String(apiPort)],
      backendRoot,
      { ...releaseGateEnvironment, SERVICE_ROLE: 'api' },
      artifactRoot,
      scrubValues,
    ))
    await waitForHttp(`${apiOrigin}/api/v1/health/ready`, services.at(-1), 'API readiness')

    services.push(startService(
      'frontend',
      vite,
      ['--host', '127.0.0.1', '--port', String(frontendPort), '--strictPort'],
      frontendRoot,
      { ...allowlistedChildEnvironment(process.env), VITE_API_PROXY: apiOrigin },
      artifactRoot,
      scrubValues,
    ))
    await waitForHttp(frontendOrigin, services.at(-1), 'Vite readiness')

    services.push(startService(
      'worker',
      virtualenvPython,
      ['-m', 'app.agent_worker'],
      backendRoot,
      {
        ...releaseGateEnvironment,
        SERVICE_ROLE: 'agent_worker',
        AGENT_PROVIDER: 'auto',
        AGENT_WORKER_API_URL: apiOrigin,
        AGENT_WORKER_CONCURRENCY: '1',
        AGENT_WORKER_POLL_SECONDS: '0.25',
        AGENT_WORKER_HEARTBEAT_SECONDS: '10',
        AGENT_WORKER_LEASE_SECONDS: '120',
      },
      artifactRoot,
      scrubValues,
    ))
    await waitForWorker(apiOrigin, bootstrap, services.at(-1))

    if (manualBrowser) {
      const holdSeconds = boundedInteger('REAL_AI_MANUAL_HOLD_SECONDS', 900, 30, 1800)
      const sentinelPath = resolve(artifactRoot, 'manual-browser.release')
      const initialBalance = await disposableBalance(apiOrigin, bootstrap)
      const connectionPath = resolve(artifactRoot, 'manual-browser-connection.json')
      const expiresAt = new Date(Date.now() + holdSeconds * 1_000).toISOString()
      writeFileSync(connectionPath, `${JSON.stringify({
        origin: frontendOrigin,
        project_url: `${frontendOrigin}${bootstrap.project_url}`,
        login: { email: bootstrap.email, password: bootstrap.password },
        platform_default_model: platformDefaultModel,
        platform_default_depth: platformDefaultDepth,
        model: acceptanceModel,
        depth: acceptanceDepth,
        limits: manifest.limits,
        release_sentinel: sentinelPath,
        release_value: 'release',
        expires_at: expiresAt,
      }, null, 2)}\n`, { mode: 0o600 })
      manifest.manual_browser = { connection_manifest: connectionPath, expires_at: expiresAt }
      writeManifest(artifactRoot, manifest)
      process.stdout.write(`Manual browser environment ready. Private connection manifest: ${connectionPath}\n`)
      process.stdout.write(`Write "release" to ${sentinelPath} when browser acceptance is complete.\n`)
      await waitForManualRelease(sentinelPath, holdSeconds, services)
      await auditManualRelease(apiOrigin, bootstrap, initialBalance, artifactRoot, source)
      exitCode = 0
      manifest.result = 'manual-browser-passed'
    } else {
      // Keep the parent event loop alive while Playwright runs. The API,
      // frontend and worker log pipes are drained by startService callbacks;
      // a synchronous child wait stops those callbacks, eventually fills the
      // API pipe and deadlocks the browser journey.
      const playwrightService = startService(
        'playwright',
        playwright,
        ['test', '-c', 'playwright.real-ai.config.ts', ...playwrightArgs],
        frontendRoot,
        {
          ...allowlistedChildEnvironment(process.env),
          RUN_REAL_AI_E2E: '1',
          REAL_AI_BASE_URL: frontendOrigin,
          REAL_AI_PROJECT_URL: bootstrap.project_url,
          REAL_AI_EMAIL: bootstrap.email,
          REAL_AI_PASSWORD: bootstrap.password,
          REAL_AI_ARTIFACT_DIR: artifactRoot,
          REAL_AI_PLAYWRIGHT_OUTPUT_DIR: resolve(artifactRoot, 'test-results'),
          REAL_AI_PLAYWRIGHT_REPORT_DIR: resolve(artifactRoot, 'report'),
          REAL_AI_EXPECTED_MODEL: acceptanceModel,
          REAL_AI_EXPECTED_DEPTH: acceptanceDepth,
          REAL_AI_EXPECTED_PLATFORM_MODEL: platformDefaultModel,
          REAL_AI_EXPECTED_PLATFORM_DEPTH: platformDefaultDepth,
          REAL_AI_SOURCE_COMMIT_SHA: source.commit_sha,
          REAL_AI_SOURCE_DIRTY: String(source.dirty),
          REAL_AI_SOURCE_DIRTY_ENTRY_COUNT: String(source.dirty_entry_count),
          REAL_AI_EXPECT_SPECIALIST_ORCHESTRATION: 'true',
          REAL_AI_EXPECT_CANONICAL_BPMN: 'true',
          REAL_AI_MAX_ORDINARY_CREDITS: String(ordinaryCap),
          REAL_AI_GOAL_CREDIT_CAP: String(goalCap),
          REAL_AI_MAX_SUITE_CREDITS: String(suiteCap),
          REAL_AI_MAX_PROVIDER_CALLS: String(providerCallCap),
          REAL_AI_MAX_PROVIDER_TOKEN_COUNT_CALLS: String(providerTokenCountCallCap),
          REAL_AI_MAX_ACTUAL_COST_USD: String(costCap),
        },
        artifactRoot,
        scrubValues,
      )
      services.push(playwrightService)
      const result = await waitForServiceExit(playwrightService)
      services.splice(services.indexOf(playwrightService), 1)
      await stopService(playwrightService)
      const playwrightOutput = readFileSync(resolve(artifactRoot, 'playwright.log'), 'utf8')
      if (playwrightOutput) process.stdout.write(playwrightOutput)
      exitCode = result.code ?? 1
      manifest.result = exitCode === 0 ? 'passed' : `failed:${exitCode}`
    }
  } catch (error) {
    manifest.result = 'harness-error'
    writeFileSync(resolve(artifactRoot, 'harness-error.log'), `${sanitize(String(error?.stack || error), scrubValues)}\n`, { mode: 0o600 })
    throw error
  } finally {
    process.removeListener('SIGINT', onSignal)
    process.removeListener('SIGTERM', onSignal)
    await stopEverything()
    rmSync(disposableRoot, { recursive: true, force: true })
    // Retain only deliberate acceptance evidence. Playwright's HTML report and
    // output directory can contain raw page/error context and are never part of
    // the releasable evidence bundle.
    rmSync(resolve(artifactRoot, 'report'), { recursive: true, force: true })
    rmSync(resolve(artifactRoot, 'test-results'), { recursive: true, force: true })
    manifest.disposable_database_removed = true
    manifest.finished_at = new Date().toISOString()
    writeManifest(artifactRoot, manifest)
  }
  process.exitCode = exitCode
}

function boundedInteger(name, fallback, minimum, maximum) {
  const value = Number(process.env[name] || fallback)
  if (!Number.isInteger(value) || value < minimum || value > maximum) {
    throw new Error(`${name} must be an integer from ${minimum} to ${maximum}.`)
  }
  return value
}

function boundedNumber(name, fallback, minimum, maximum) {
  const value = Number(process.env[name] || fallback)
  if (!Number.isFinite(value) || value < minimum || value > maximum) {
    throw new Error(`${name} must be from ${minimum} to ${maximum}.`)
  }
  return value
}

function randomSecret() {
  return randomBytes(48).toString('base64url')
}

function resolveRequiredFile(name) {
  const value = process.env[name]
  if (!value) throw new Error(`${name} must point to a manually selected environment file.`)
  const path = resolve(value)
  if (!existsSync(path) || !statSync(path).isFile()) throw new Error(`${name} must identify a readable file.`)
  return path
}

function allowlistedChildEnvironment(environment) {
  const result = {}
  for (const [key, value] of Object.entries(environment)) {
    if (childEnvironmentAllowlist.has(key) && typeof value === 'string') result[key] = value
  }
  return result
}

function assertSecretBoundaryHelpers() {
  const providerMarker = ['sk', 'proj', 'static-boundary-check-1234567890'].join('-')
  const serviceMarker = 'static-service-boundary-check'
  const source = {
    OPENAI_API_KEY: providerMarker,
    COSTRUCT_OPENAI_API_KEY: providerMarker,
    ANTHROPIC_CREDENTIAL: providerMarker,
    REAL_AI_OPENAI_ENV_FILE: '/static/provider.env',
    COSTRUCT_JWT_SECRET: serviceMarker,
    DATABASE_URL: serviceMarker,
    COSTRUCT_AGENT_WORKER_SECRET: serviceMarker,
    AWS_SECRET_ACCESS_KEY: 'static-cloud-boundary-check',
    PRIVATE_BUILD_MARKER: 'static-private-build-boundary-check',
    PATH: '/static/safe-bin',
    LANG: 'C.UTF-8',
  }
  const childSafe = allowlistedChildEnvironment(source)
  if (Object.keys(childSafe).some((key) => !childEnvironmentAllowlist.has(key))) {
    throw new Error('Child environment allowlist admitted an unknown key.')
  }
  if (Object.values(childSafe).some((value) => String(value).includes('boundary-check'))) {
    throw new Error('Child environment allowlist admitted a sensitive marker.')
  }
  if (childSafe.PATH !== '/static/safe-bin' || childSafe.LANG !== 'C.UTF-8') {
    throw new Error('Child environment allowlist stripped required runtime metadata.')
  }
  const unsafeOutput = [
    providerMarker,
    'Authorization: Bearer secret-bearer-token',
    'x-api-key: secret-header-key',
    'OPENAI_API_KEY=unstructured-provider-secret',
    '{"password":"disposable-password","access_token":"session-token"}',
  ].join('\n')
  const safeOutput = sanitize(unsafeOutput, [])
  for (const marker of [providerMarker, 'secret-bearer-token', 'secret-header-key', 'unstructured-provider-secret', 'disposable-password', 'session-token']) {
    if (safeOutput.includes(marker)) throw new Error('Artifact redaction self-check failed.')
  }
}

function assertArtifactPolicy() {
  const config = readFileSync(resolve(frontendRoot, 'playwright.real-ai.config.ts'), 'utf8')
  if (!/trace:\s*'off'/.test(config) || !/video:\s*'off'/.test(config)) {
    throw new Error('The billable Playwright configuration must disable raw traces and videos.')
  }
  const ignored = readFileSync(resolve(repositoryRoot, '.gitignore'), 'utf8')
  for (const required of ['artifacts/real-ai/', 'frontend/test-results-real-ai/', 'frontend/playwright-report-real-ai/']) {
    if (!ignored.split(/\r?\n/).includes(required)) throw new Error(`Real-AI artifact ignore policy is missing ${required}.`)
  }
  const bootstrap = readFileSync(resolve(backendRoot, 'scripts/prepare_real_ai_e2e.py'), 'utf8')
  if (
    !bootstrap.includes(`PLATFORM_DEFAULT_MODEL = "${platformDefaultModel}"`)
    || !bootstrap.includes(`PLATFORM_DEFAULT_DEPTH = "${platformDefaultDepth}"`)
    || !bootstrap.includes(`ACCEPTANCE_MODEL = "${acceptanceModel}"`)
    || !bootstrap.includes(`ACCEPTANCE_DEPTH = "${acceptanceDepth}"`)
  ) {
    throw new Error('The disposable bootstrap model/depth policy drifted from the guarded browser journey.')
  }
  if (!bootstrap.includes('REAL_AI_GOAL_CREDIT_CAP", "10"')) {
    throw new Error('The disposable administrative policy must admit the exact ten-credit Goal cap.')
  }
  if (!bootstrap.includes('--check-provider') || !bootstrap.includes('/v1/models/')) {
    throw new Error('The real-provider suite must fail safely before setup when its local credential or model is unavailable.')
  }
  const runner = readFileSync(fileURLToPath(import.meta.url), 'utf8')
  for (const required of [
    'REAL_AI_RELEASE_GATE_PROJECT_ID',
    'REAL_AI_RELEASE_MAX_PROVIDER_CALLS',
    'REAL_AI_RELEASE_MAX_PROVIDER_TOKEN_COUNT_CALLS',
    'REAL_AI_RELEASE_MAX_ORDINARY_CREDITS',
    'REAL_AI_RELEASE_MAX_SUITE_CREDITS',
    'REAL_AI_RELEASE_MAX_GOAL_CREDITS',
    'REAL_AI_RELEASE_MAX_COST_USD',
  ]) {
    if (!runner.includes(required)) throw new Error(`Release admission wiring is missing ${required}.`)
  }
  const journey = readFileSync(resolve(frontendRoot, 'e2e-real/ai-modes.spec.ts'), 'utf8')
  for (const required of [
    'provider_request_count', 'positive_cost_record_count', 'recorded_provider_cost_usd',
    'provider_call_admissions', 'input_token_limit', 'output_token_limit', 'pricing_rates',
  ]) {
    if (!journey.includes(required)) throw new Error(`Sanitized provider evidence is missing ${required}.`)
  }
  const providerWorker = readFileSync(resolve(backendRoot, 'app/agent_worker.py'), 'utf8')
  const releaseApi = readFileSync(resolve(backendRoot, 'app/routers/agent_runs.py'), 'utf8')
  for (const required of ['/responses/input_tokens', '_openai_prepared_request']) {
    if (!providerWorker.includes(required)) throw new Error(`Authoritative provider request counting is missing ${required}.`)
  }
  for (const required of [
    'real_ai_release_preparation_stale', 'real_ai_release_usage_exceeds_admission',
    'provider_call_preparations', 'provider_call_admissions', 'pricing_rates',
  ]) {
    if (!releaseApi.includes(required)) throw new Error(`Bounded release admission is missing ${required}.`)
  }
}

function sourceMetadata() {
  const environment = allowlistedChildEnvironment(process.env)
  const commit = spawnSync('git', ['rev-parse', '--verify', 'HEAD'], {
    cwd: repositoryRoot,
    env: environment,
    encoding: 'utf8',
    maxBuffer: 1024 * 1024,
  })
  if (commit.error) throw commit.error
  const commitSha = String(commit.stdout || '').trim().toLowerCase()
  if (commit.status !== 0 || !/^[0-9a-f]{40,64}$/.test(commitSha)) {
    throw new Error('Billable acceptance requires an identifiable source commit.')
  }
  const status = spawnSync('git', ['status', '--porcelain=v1', '--untracked-files=normal'], {
    cwd: repositoryRoot,
    env: environment,
    encoding: 'utf8',
    maxBuffer: 8 * 1024 * 1024,
  })
  if (status.error) throw status.error
  if (status.status !== 0) throw new Error('Could not determine whether the billable acceptance source is dirty.')
  const dirtyEntries = String(status.stdout || '').split(/\r?\n/).filter(Boolean)
  return {
    commit_sha: commitSha,
    dirty: dirtyEntries.length > 0,
    dirty_entry_count: dirtyEntries.length,
  }
}

function runChecked(command, args, cwd, environment, artifactRoot, scrubValues = [], label = 'command') {
  const result = spawnSync(command, args, { cwd, env: environment, encoding: 'utf8' })
  const output = sanitize(`${result.stdout || ''}${result.stderr || ''}`, scrubValues)
  if (artifactRoot) writeFileSync(resolve(artifactRoot, `${label}.log`), output, { mode: 0o600 })
  if (result.error) throw result.error
  if (result.status !== 0) throw new Error(`${label} failed with exit code ${result.status}.`)
}

function startService(name, command, args, cwd, environment, artifactRoot, scrubValues) {
  const log = createWriteStream(resolve(artifactRoot, `${name}.log`), { flags: 'a', mode: 0o600 })
  const child = spawn(command, args, { cwd, env: environment, detached: true, stdio: ['ignore', 'pipe', 'pipe'] })
  const service = { name, child, log, startError: null, outputBuffer: '', scrubValues }
  const write = (chunk) => {
    service.outputBuffer += chunk.toString('utf8')
    const boundary = service.outputBuffer.lastIndexOf('\n')
    if (boundary >= 0) {
      log.write(sanitize(service.outputBuffer.slice(0, boundary + 1), scrubValues))
      service.outputBuffer = service.outputBuffer.slice(boundary + 1)
    } else if (service.outputBuffer.length > 1024 * 1024) {
      log.write(sanitize(service.outputBuffer, scrubValues))
      service.outputBuffer = ''
    }
  }
  child.stdout.on('data', write)
  child.stderr.on('data', write)
  child.once('error', (error) => { service.startError = error })
  child.once('exit', (code, signal) => {
    if (service.outputBuffer) {
      log.write(sanitize(service.outputBuffer, scrubValues))
      service.outputBuffer = ''
    }
    log.write(`\n[service-exit code=${code ?? ''} signal=${signal ?? ''}]\n`)
  })
  return service
}

async function waitForServiceExit(service) {
  if (service.startError) throw service.startError
  if (service.child.exitCode !== null || service.child.signalCode !== null) {
    return { code: service.child.exitCode, signal: service.child.signalCode }
  }
  return new Promise((resolveExit, rejectExit) => {
    const onError = (error) => rejectExit(error)
    service.child.once('error', onError)
    service.child.once('exit', (code, signal) => {
      service.child.removeListener('error', onError)
      resolveExit({ code, signal })
    })
  })
}

async function stopService(service) {
  if (!service) return
  const { child, log } = service
  if (child.exitCode === null && child.signalCode === null && child.pid) {
    try { process.kill(-child.pid, 'SIGTERM') } catch { /* Already stopped. */ }
    await Promise.race([
      new Promise((resolveExit) => child.once('exit', resolveExit)),
      new Promise((resolveTimeout) => setTimeout(resolveTimeout, 2_000)),
    ])
    if (child.exitCode === null && child.signalCode === null) {
      try { process.kill(-child.pid, 'SIGKILL') } catch { /* Already stopped. */ }
      await Promise.race([
        new Promise((resolveExit) => child.once('exit', resolveExit)),
        new Promise((resolveTimeout) => setTimeout(resolveTimeout, 1_000)),
      ])
    }
  }
  if (service.outputBuffer) {
    log.write(sanitize(service.outputBuffer, service.scrubValues))
    service.outputBuffer = ''
  }
  await new Promise((resolveEnd) => log.end(resolveEnd))
}

function sanitize(value, scrubValues) {
  let result = value
  for (const secret of scrubValues) {
    if (secret) result = result.split(secret).join('[REDACTED]')
  }
  return result
    .replaceAll(/\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{16,}\b/g, '[REDACTED_OPENAI_KEY]')
    .replaceAll(/(\bAuthorization\b\s*:\s*Bearer\s+)[^\s,}\]]+/gi, '$1[REDACTED]')
    .replaceAll(/(\bx-api-key\b\s*:\s*)[^\s,}\]]+/gi, '$1[REDACTED]')
    .replaceAll(/(\b(?:OPENAI_API_KEY|ANTHROPIC_API_KEY|API_KEY|ACCESS_TOKEN|REFRESH_TOKEN|CLIENT_SECRET|PASSWORD)\b\s*[=:]\s*)[^\s,}\]]+/gi, '$1[REDACTED]')
    .replaceAll(/(["'](?:api[_-]?key|access[_-]?token|refresh[_-]?token|client[_-]?secret|password|authorization)["']\s*:\s*["'])[^"']*(["'])/gi, '$1[REDACTED]$2')
}

function writeManifest(artifactRoot, manifest) {
  writeFileSync(resolve(artifactRoot, 'manifest.json'), `${JSON.stringify(manifest, null, 2)}\n`, { mode: 0o600 })
}

async function choosePort(environmentName, excluded = new Set()) {
  if (process.env[environmentName]) {
    const port = boundedInteger(environmentName, 0, 1024, 65535)
    if (excluded.has(port) || !(await portIsFree(port))) throw new Error(`${environmentName} must be a free, dedicated port.`)
    return port
  }
  for (let attempt = 0; attempt < 10; attempt += 1) {
    const port = await ephemeralPort()
    if (!excluded.has(port) && await portIsFree(port)) return port
  }
  throw new Error('Could not allocate a dedicated local port for the disposable suite.')
}

function ephemeralPort() {
  return new Promise((resolvePort, reject) => {
    const server = createServer()
    server.unref()
    server.once('error', reject)
    server.listen(0, '127.0.0.1', () => {
      const address = server.address()
      const port = typeof address === 'object' && address ? address.port : 0
      server.close((error) => error ? reject(error) : resolvePort(port))
    })
  })
}

function portIsFree(port) {
  return new Promise((resolveFree) => {
    const server = createServer()
    server.unref()
    server.once('error', () => resolveFree(false))
    server.listen(port, '127.0.0.1', () => server.close(() => resolveFree(true)))
  })
}

async function waitForHttp(url, service, label, timeoutMs = 30_000) {
  const deadline = Date.now() + timeoutMs
  let lastError = ''
  while (Date.now() < deadline) {
    if (service?.startError) throw service.startError
    if (service?.child.exitCode !== null || service?.child.signalCode !== null) throw new Error(`${service.name} exited before ${label}.`)
    try {
      const response = await fetch(url, { signal: AbortSignal.timeout(2_000) })
      if (response.ok) return
      lastError = `HTTP ${response.status}`
    } catch (error) {
      lastError = String(error?.message || error)
    }
    await new Promise((resolveWait) => setTimeout(resolveWait, 250))
  }
  throw new Error(`${label} timed out (${lastError}).`)
}

async function waitForWorker(apiOrigin, bootstrap, service) {
  const login = await fetch(`${apiOrigin}/api/v1/auth/login`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ email: bootstrap.email, password: bootstrap.password }),
  })
  if (!login.ok) throw new Error(`Disposable worker readiness login failed (${login.status}).`)
  const token = String((await login.json()).access_token || '')
  if (!token) throw new Error('Disposable worker readiness login returned no access token.')
  const deadline = Date.now() + 30_000
  while (Date.now() < deadline) {
    if (service.startError) throw service.startError
    if (service.child.exitCode !== null || service.child.signalCode !== null) throw new Error('Worker exited before reporting ready.')
    const response = await fetch(`${apiOrigin}/api/v1/admin/operations/health`, {
      headers: { Authorization: `Bearer ${token}` },
    })
    if (response.ok && (await response.json()).components?.agent_worker === 'healthy') return
    await new Promise((resolveWait) => setTimeout(resolveWait, 250))
  }
  throw new Error('Disposable worker did not report healthy before the timeout.')
}

async function disposableAccessToken(apiOrigin, bootstrap) {
  const response = await fetch(`${apiOrigin}/api/v1/auth/login`, {
    method: 'POST',
    headers: { 'content-type': 'application/json' },
    body: JSON.stringify({ email: bootstrap.email, password: bootstrap.password }),
  })
  if (!response.ok) throw new Error(`Disposable audit login failed (${response.status}).`)
  const token = String((await response.json()).access_token || '')
  if (!token) throw new Error('Disposable audit login returned no access token.')
  return token
}

async function authenticatedJson(apiOrigin, token, path) {
  const response = await fetch(`${apiOrigin}${path}`, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!response.ok) throw new Error(`Disposable evidence request failed (${response.status} ${path}).`)
  return response.json()
}

async function disposableBalance(apiOrigin, bootstrap) {
  const token = await disposableAccessToken(apiOrigin, bootstrap)
  const configuration = await authenticatedJson(
    apiOrigin,
    token,
    `/api/v1/projects/${bootstrap.project_id}/ai/configuration`,
  )
  return Number(configuration.billing?.credit_balance_usd || 0)
}

async function waitForManualRelease(sentinelPath, holdSeconds, services) {
  const deadline = Date.now() + holdSeconds * 1_000
  while (Date.now() < deadline) {
    for (const service of services) {
      if (service.startError) throw service.startError
      if (service.child.exitCode !== null || service.child.signalCode !== null) {
        throw new Error(`${service.name} exited during manual browser acceptance.`)
      }
    }
    if (existsSync(sentinelPath) && readFileSync(sentinelPath, 'utf8').trim() === 'release') return
    await new Promise((resolveWait) => setTimeout(resolveWait, 500))
  }
  throw new Error(`Manual browser acceptance timed out after ${holdSeconds} seconds without the explicit release sentinel.`)
}

async function auditManualRelease(apiOrigin, bootstrap, initialBalance, artifactRoot, source) {
  const token = await disposableAccessToken(apiOrigin, bootstrap)
  const configuration = await authenticatedJson(
    apiOrigin,
    token,
    `/api/v1/projects/${bootstrap.project_id}/ai/configuration`,
  )
  const runs = await authenticatedJson(
    apiOrigin,
    token,
    `/api/v1/projects/${bootstrap.project_id}/agent-runs`,
  )
  const runDetails = await Promise.all(runs.map((run) => authenticatedJson(
    apiOrigin,
    token,
    `/api/v1/projects/${bootstrap.project_id}/agent-runs/${run.id}`,
  )))
  const conversations = await authenticatedJson(
    apiOrigin,
    token,
    `/api/v1/projects/${bootstrap.project_id}/ai/conversations`,
  )
  const ordinaryRuns = runDetails.filter((run) => !run.goal_id)
  const goalRuns = runDetails.filter((run) => Boolean(run.goal_id))
  const providerCalls = runDetails.reduce(
    (total, run) => total + Number(run.checkpoint?.provider_calls_started || 0),
    0,
  )
  const providerTokenCountCalls = runDetails.reduce(
    (total, run) => total + Number(run.checkpoint?.provider_token_count_calls_started || 0),
    0,
  )
  const ordinaryCredits = ordinaryRuns.reduce((total, run) => total + Number(run.credits_consumed || 0), 0)
  const goalCredits = goalRuns.reduce((total, run) => total + Number(run.credits_consumed || 0), 0)
  const suiteCredits = ordinaryCredits + goalCredits
  const providerRequests = runDetails.reduce(
    (total, run) => total + Number(run.provider_request_count || 0),
    0,
  )
  const positiveCostRecords = runDetails.reduce(
    (total, run) => total + Number(run.positive_cost_record_count || 0),
    0,
  )
  const recordedProviderCost = runDetails.reduce(
    (total, run) => total + Number(run.recorded_provider_cost_usd || 0),
    0,
  )
  const finalBalance = Number(configuration.billing?.credit_balance_usd || 0)
  const balanceDelta = initialBalance - finalBalance
  const calledSteps = runDetails.flatMap((run) => (run.orchestration_steps || []).filter(
    (step) => Number(step.attempt || 0) > 0 && step.provider,
  ))

  if (configuration.model_name !== platformDefaultModel) {
    throw new Error('Manual browser acceptance changed the Terra platform default.')
  }
  if (!runDetails.length || providerCalls < 1 || !calledSteps.length) {
    throw new Error('Manual browser acceptance released without a recorded real-provider interaction.')
  }
  if (providerCalls < calledSteps.length) {
    throw new Error('Manual browser provider-call accounting is lower than its persisted called-step provenance.')
  }
  for (const run of ordinaryRuns) {
    if (Number(run.credits_consumed || 0) > ordinaryCap) throw new Error('A manual ordinary run exceeded its credit cap.')
    if (Number(run.checkpoint?.provider_credit_envelopes_started || 0) > ordinaryCap) {
      throw new Error('A manual ordinary run admitted provider envelopes above its six-credit cap.')
    }
  }
  for (const run of runDetails) {
    const admissions = Array.isArray(run.checkpoint?.provider_call_admissions)
      ? run.checkpoint.provider_call_admissions
      : []
    const runCalls = Number(run.checkpoint?.provider_calls_started || 0)
    const admittedCredits = admissions.reduce(
      (total, admission) => total + Number(admission.credit_envelope || 0),
      0,
    )
    if (admissions.length !== runCalls || admittedCredits !== Number(run.checkpoint?.provider_credit_envelopes_started || 0)) {
      throw new Error('Manual browser activity lacks one bounded token admission per provider call.')
    }
    for (const admission of admissions) {
      const inputLimit = Number(admission.input_token_limit || 0)
      const outputLimit = Number(admission.output_token_limit || 0)
      const tokenEnvelope = Number(admission.token_envelope || 0)
      const pricingRates = admission.pricing_rates && typeof admission.pricing_rates === 'object'
        ? admission.pricing_rates
        : {}
      if (!admission.usage_recorded || inputLimit <= 0 || outputLimit <= 0 || tokenEnvelope !== inputLimit + outputLimit || !pricingRates.input_uncached || !pricingRates.output) {
        throw new Error('Manual browser activity contains an incomplete or invalid provider token envelope.')
      }
      if (Number(admission.credit_envelope || 0) !== Math.ceil(tokenEnvelope / 1000)) {
        throw new Error('Manual browser provider credits were not reserved from the authoritative token envelope.')
      }
    }
  }
  if (goalCredits > goalCap) throw new Error('Manual Goal activity exceeded its total credit cap.')
  if (suiteCredits > suiteCap) throw new Error('Manual browser activity exceeded the suite credit cap.')
  if (providerCalls > providerCallCap) throw new Error('Manual browser activity exceeded the provider generation-call cap.')
  if (providerTokenCountCalls > providerTokenCountCallCap) {
    throw new Error('Manual browser activity exceeded the non-generative provider token-count control-call cap.')
  }
  if (providerTokenCountCalls !== providerCalls) {
    throw new Error('Successful manual browser activity requires exactly one token-count control call per provider generation call.')
  }
  if (providerRequests !== providerCalls || positiveCostRecords !== providerCalls) {
    throw new Error('Manual browser activity lacks one positive provider usage identity and cost record per admitted call.')
  }
  if (!(recordedProviderCost > 0) || recordedProviderCost > costCap) {
    throw new Error('Manual browser activity has invalid recorded provider cost evidence.')
  }
  if (balanceDelta < -0.000001 || balanceDelta > costCap) throw new Error('Manual browser activity exceeded the prepaid balance-delta cap.')
  if (runDetails.some((run) => ['failed', 'cancelled', 'rejected'].includes(run.status))) {
    throw new Error('Manual browser activity contains a failed, cancelled or rejected run.')
  }
  for (const step of calledSteps) {
    if (step.provider !== 'openai' || step.model_name !== acceptanceModel || step.reasoning_effort !== acceptanceDepth) {
      throw new Error('Manual browser provider provenance escaped the required OpenAI Luna/low boundary.')
    }
  }
  const goalIds = [...new Set(conversations.map((conversation) => String(conversation.goal?.id || '')).filter(Boolean))]
  const goalDetails = await Promise.all(goalIds.map((goalId) => authenticatedJson(
    apiOrigin,
    token,
    `/api/v1/projects/${bootstrap.project_id}/ai/goals/${goalId}`,
  )))
  const completedGoals = []
  for (const goal of goalDetails) {
    if (goal.status !== 'completed') continue
    if (
      !goal.final_version_id
      || goal.last_project_version_id !== goal.final_version_id
      || !goal.lead_review_id
      || !Array.isArray(goal.latest_evidence)
      || !goal.latest_evidence.length
    ) continue
    const finalVersion = await authenticatedJson(
      apiOrigin,
      token,
      `/api/v1/projects/${bootstrap.project_id}/versions/${goal.final_version_id}`,
    )
    const reviews = await authenticatedJson(
      apiOrigin,
      token,
      `/api/v1/projects/${bootstrap.project_id}/versions/${goal.final_version_id}/reviews`,
    )
    const leadReview = reviews.find((review) => (
      review.id === goal.lead_review_id
      && review.goal_id === goal.id
      && review.is_lead === true
      && review.status === 'approved'
    ))
    if (
      finalVersion.id !== goal.final_version_id
      || finalVersion.goal_id !== goal.id
      || finalVersion.is_latest !== true
      || finalVersion.provenance?.source !== 'goal'
      || finalVersion.provenance?.kind !== 'final'
      || finalVersion.provenance?.goal_id !== goal.id
      || JSON.stringify(finalVersion.provenance?.evidence || []) !== JSON.stringify(goal.latest_evidence)
      || !leadReview
    ) continue
    completedGoals.push({
      goal_id: goal.id,
      final_version_id: goal.final_version_id,
      lead_review_id: goal.lead_review_id,
      evidence_count: goal.latest_evidence.length,
    })
  }
  if (!completedGoals.length) {
    throw new Error('Manual browser acceptance has no exact completed Goal with current final-version evidence and an approved lead review.')
  }
  const board = await authenticatedJson(apiOrigin, token, `/api/v1/boards/${bootstrap.board_id}/snapshot`)
  const invokedBpmn = calledSteps.some((step) => step.domain === 'bpmn')
  const bpmnValidation = (Array.isArray(board.bpmnDefinitions) ? board.bpmnDefinitions : []).map(manualBpmnValidation)
  if (invokedBpmn && (!bpmnValidation.length || bpmnValidation.some((item) => !item.passed))) {
    throw new Error('Manual BPMN interaction did not persist a current canonical XSD/DI/round-trip-valid definition.')
  }
  const report = {
    released_at: new Date().toISOString(),
    source,
    project_id: bootstrap.project_id,
    board_id: bootstrap.board_id,
    platform_default_model: platformDefaultModel,
    platform_default_depth: platformDefaultDepth,
    model: acceptanceModel,
    depth: acceptanceDepth,
    feature_flags: { specialist_orchestration: true, canonical_bpmn: true },
    budgets: {
      provider_generation_calls: providerCalls,
      provider_token_count_control_calls: providerTokenCountCalls,
      ordinary_credits: ordinaryCredits,
      goal_credits: goalCredits,
      suite_credits: suiteCredits,
      provider_request_count: providerRequests,
      positive_cost_record_count: positiveCostRecords,
      recorded_provider_cost_usd: recordedProviderCost,
      initial_balance_usd: initialBalance,
      final_balance_usd: finalBalance,
      actual_balance_delta_usd: balanceDelta,
    },
    persisted_content: {
      nodes: Array.isArray(board.nodes) ? board.nodes.length : 0,
      edges: Array.isArray(board.edges) ? board.edges.length : 0,
      bpmn_definitions: Array.isArray(board.bpmnDefinitions) ? board.bpmnDefinitions.length : 0,
      bpmn_validation: bpmnValidation,
    },
    goals: completedGoals,
    provider_steps: calledSteps.map((step) => ({
      role: step.role,
      domain: step.domain,
      attempt: step.attempt,
      provider: step.provider,
      model_name: step.model_name,
      reasoning_effort: step.reasoning_effort,
    })),
  }
  writeFileSync(resolve(artifactRoot, 'manual-acceptance-evidence.json'), `${JSON.stringify(report, null, 2)}\n`, { mode: 0o600 })
}

function manualBpmnValidation(definition) {
  const report = definition?.validationReport || {}
  const xsd = report.xsd_validation || {}
  const di = report.di_validation || {}
  const roundTrip = report.semantic_round_trip || {}
  const semanticSha256 = String(report.semantic_sha256 || '')
  const semanticDocument = definition?.semanticDocument || {}
  const flowCount = Array.isArray(semanticDocument.flows) ? semanticDocument.flows.length : 0
  const shapeFloor = (
    (Array.isArray(semanticDocument.nodes) ? semanticDocument.nodes.length : 0)
    + (Array.isArray(semanticDocument.lanes) ? semanticDocument.lanes.length : 0)
    + (Array.isArray(semanticDocument.pools) ? semanticDocument.pools.length : 0)
    + 1
  )
  const passed = Boolean(
    definition?.validatedVersionId
    && definition?.standardVersion === '2.0.2'
    && definition?.conformanceClass === 'process_modeling'
    && report.pre_validation?.valid === true
    && report.post_validation?.valid === true
    && report.xml_validation?.valid === true
    && xsd.performed === true
    && String(xsd.validator || '').startsWith('omg-bpmn-2.0.2-dtc-10-05-04:')
    && /^https:\/\//.test(String(xsd.normative_schema_url || ''))
    && di.passed === true
    && Array.isArray(di.error_codes)
    && di.error_codes.length === 0
    && Number(di.shape_count) >= shapeFloor
    && Number(di.edge_count) >= flowCount
    && roundTrip.passed === true
    && semanticSha256.length === 64
    && roundTrip.semantic_sha256 === semanticSha256
    && roundTrip.parsed_sha256 === semanticSha256
    && String(definition?.canonicalXml || '').includes('bpmn:definitions')
    && String(definition?.canonicalXml || '').includes('bpmndi:BPMNDiagram')
  )
  return {
    definition_id: definition?.id,
    validated_version_id: definition?.validatedVersionId,
    semantic_sha256: semanticSha256,
    xsd_performed: xsd.performed === true,
    xsd_validator: String(xsd.validator || ''),
    di_passed: di.passed === true,
    semantic_round_trip_passed: roundTrip.passed === true,
    passed,
  }
}
