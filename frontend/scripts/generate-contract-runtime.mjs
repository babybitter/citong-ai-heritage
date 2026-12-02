import { readFile, writeFile } from 'node:fs/promises'
import { createHash } from 'node:crypto'
import prettier from 'prettier'
import { fileURLToPath } from 'node:url'

const source = await readFile(new URL('../../packages/contracts/openapi.json', import.meta.url))
const schema = JSON.parse(source)
const schemas = schema.components.schemas
const fields = schemas.ErrorDetail.properties.fields.anyOf.find((v) => v.type === 'array').items
  .enum
const catalog = schema['x-error-catalog']
if (!catalog || !fields || !schema.paths['/api/auth/session'])
  throw new Error('Unsupported contract')
const navigation = schemas.CapabilitiesResponse.properties.navigation_keys.items.enum
const actionSchema = schemas.CapabilitiesResponse.properties.allowed_project_actions.items
const actions = actionSchema.enum ?? [actionSchema.const]
const output = await prettier.format(
  `// Generated from packages/contracts/openapi.json. Run pnpm contracts:generate; do not edit.
export const CONTRACT_SHA256 = '${createHash('sha256').update(source).digest('hex')}'
export const ERROR_CATALOG = ${JSON.stringify(catalog)} as const
export const ERROR_FIELDS = ${JSON.stringify(fields)} as const
export const NAVIGATION_KEYS = ${JSON.stringify(navigation)} as const
export const PROJECT_ACTIONS = ${JSON.stringify(actions)} as const
`,
  {
    ...(await prettier.resolveConfig(
      fileURLToPath(new URL('../.prettierrc.json', import.meta.url)),
    )),
    parser: 'typescript',
  },
)
const target = new URL('../src/services/contract-runtime.ts', import.meta.url)
if (process.argv.includes('--check')) {
  if ((await readFile(target, 'utf8')) !== output)
    throw new Error('Contract runtime drift: run pnpm contracts:generate')
} else await writeFile(target, output)
