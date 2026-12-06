import { readdir, readFile } from 'node:fs/promises'
import { existsSync, readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { parse, compileScript, compileTemplate } from 'vue/compiler-sfc'

const base = new URL('../src/', import.meta.url)
let checked = 0
for (const path of await readdir(base, { recursive: true })) {
  if (!path.endsWith('.vue')) continue
  const url = new URL(path.replaceAll('\\', '/'), base)
  const filename = fileURLToPath(url)
  const { descriptor, errors } = parse(await readFile(url, 'utf8'), { filename })
  if (errors.length) throw new Error(`${path}: ${errors.join('; ')}`)
  const script = compileScript(descriptor, {
    id: path,
    fs: { fileExists: existsSync, readFile: (name) => readFileSync(name, 'utf8') },
  })
  const result = compileTemplate({
    source: descriptor.template.content,
    filename,
    id: path,
    compilerOptions: { bindingMetadata: script.bindings },
  })
  if (result.errors.length) throw new Error(`${path}: ${result.errors.join('; ')}`)
  checked++
}
console.log(`Compiled ${checked} Vue components including development-only entries`)
