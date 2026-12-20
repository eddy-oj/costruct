import { spawnSync } from 'node:child_process'
import { existsSync, mkdirSync, rmSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { dirname, resolve } from 'node:path'

const frontendRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repositoryRoot = resolve(frontendRoot, '..')
const backendRoot = resolve(repositoryRoot, 'backend')
const e2eState = resolve(frontendRoot, '.e2e')
const databasePath = resolve(e2eState, 'costruct2-e2e.sqlite')
const defaultDatabaseUrl = `sqlite+aiosqlite:///${databasePath}`
const databaseUrl = process.env.E2E_DATABASE_URL || defaultDatabaseUrl
const virtualenvPython = resolve(repositoryRoot, '.venv/bin/python')
const python = process.env.PYTHON || (existsSync(virtualenvPython) ? virtualenvPython : 'python3')

if (process.env.E2E_DATABASE_URL && process.env.E2E_DATABASE_CONFIRM !== 'use-e2e-database') {
  throw new Error('E2E_DATABASE_CONFIRM=use-e2e-database is required for a custom E2E database')
}

mkdirSync(e2eState, { recursive: true })
if (!process.env.E2E_DATABASE_URL) {
  for (const suffix of ['', '-shm', '-wal']) rmSync(`${databasePath}${suffix}`, { force: true })
}

const environment = { ...process.env, E2E_DATABASE_URL: databaseUrl, DATABASE_URL: databaseUrl }

function run(command, args, cwd) {
  const result = spawnSync(command, args, { cwd, env: environment, stdio: 'inherit' })
  if (result.error) throw result.error
  if (result.status !== 0) process.exit(result.status ?? 1)
}

run(python, ['-m', 'alembic', 'upgrade', 'head'], backendRoot)
run(python, ['-m', 'app.seed'], backendRoot)
run(python, ['-m', 'app.e2e_seed'], backendRoot)
run(resolve(frontendRoot, 'node_modules/.bin/playwright'), ['test', ...process.argv.slice(2)], frontendRoot)
