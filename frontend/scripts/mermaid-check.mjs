// Parse Mermaid sources with the same Mermaid version the dashboard renders,
// so the backend can reject a diagram before it is stored rather than after it
// fails in the browser.
//
//   stdin:  ["flowchart LR\n a --> b", ...]
//   stdout: [null, "Parse error on line 2: ...", ...]   (null = parses)
//
// Run by backend/app/mermaid.py. Parsing only: nothing is rendered, so the
// browser-only sanitiser is stubbed out.

import DOMPurify from 'dompurify'

DOMPurify.addHook ||= () => {}
DOMPurify.removeHook ||= () => {}
DOMPurify.sanitize ||= (source) => source

const { default: mermaid } = await import('mermaid')

let input = ''
for await (const chunk of process.stdin) input += chunk

const results = []
for (const source of JSON.parse(input)) {
  try {
    await mermaid.parse(source)
    results.push(null)
  } catch (error) {
    results.push(String(error?.message || error).trim())
  }
}
process.stdout.write(JSON.stringify(results))
