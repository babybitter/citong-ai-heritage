import { readFile, writeFile } from 'node:fs/promises'
import openapiTS, { astToString } from 'openapi-typescript'

const source = new URL('./openapi.json', import.meta.url)
const target = new URL('./src/openapi.d.ts', import.meta.url)
const nodes = await openapiTS(source)
const output = astToString(nodes, { formatOptions: { removeComments: true } })

if (process.argv.includes('--check')) {
  if ((await readFile(target, 'utf8')) !== output) {
    throw new Error('Generated contract differs. Run pnpm generate in packages/contracts.')
  }
} else {
  await writeFile(target, output)
}
