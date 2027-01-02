// Fail early when Studio would request Auth0 tokens the local API rejects with 401.
// Usage: node scripts/dev/check-auth-config.mjs
import { readFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { dirname, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'
import { parseEnv } from 'node:util'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../..')
const studioDir = resolve(root, 'frontend/apps/studio-app')
const require = createRequire(resolve(studioDir, 'package.json'))
const { loadEnv } = await import(pathToFileURL(require.resolve('vite')).href)

// loadEnv applies Vite's own precedence, so .env.local overrides are seen.
const studio = loadEnv('development', studioDir, 'VITE_AUTH0_')
const backend = parseEnv(readFileSync(resolve(root, 'infra/env/dev/.backend.env'), 'utf8'))

const problems = ['DOMAIN', 'AUDIENCE'].flatMap((name) => {
  const ours = studio[`VITE_AUTH0_${name}`]
  const theirs = backend[`FLOWFORM_AUTH0_${name}`]
  return ours && ours === theirs ? [] : [`  ${name}: Studio has ${ours || '(unset)'}, backend has ${theirs || '(unset)'}`]
})

if (problems.length) {
  console.error(`error: Studio and backend Auth0 settings differ, so every API request would return 401.
${problems.join('\n')}
Check frontend/apps/studio-app/.env and .env.local (.env.local wins) against infra/env/dev/.backend.env.
The client ID must belong to an Auth0 application authorized for that audience.`)
  process.exit(1)
}
