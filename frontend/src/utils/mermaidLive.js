// Links that open a diagram in the Mermaid Live Editor (https://mermaid.live).
//
// The editor keeps its whole state in the URL fragment, in the same format as
// its own share links: `#pako:` + URL-safe base64 of the zlib-deflated JSON
// state. The fragment is never sent to a server, and the editor renders in the
// browser, so the diagram source stays on the developer's machine.
//
// Edits made there do not flow back into Tadbeer: the developer copies the
// result (or re-runs the DESIGN stage with feedback).

const EDITOR_URL = 'https://mermaid.live/edit'

function toBase64Url(bytes) {
  let binary = ''
  const chunk = 0x8000 // String.fromCharCode has an argument limit
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk))
  }
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

async function deflate(bytes) {
  // 'deflate' is the zlib format, which is what the editor's pako inflate reads.
  const stream = new Blob([bytes]).stream().pipeThrough(new CompressionStream('deflate'))
  return new Uint8Array(await new Response(stream).arrayBuffer())
}

export async function mermaidLiveUrl(code) {
  const state = {
    code,
    mermaid: JSON.stringify({ theme: 'default' }),
    updateDiagram: true,
    rough: false,
    panZoom: true,
    grid: true,
  }
  const json = new TextEncoder().encode(JSON.stringify(state))

  if (typeof CompressionStream === 'function') {
    try {
      return `${EDITOR_URL}#pako:${toBase64Url(await deflate(json))}`
    } catch {
      // fall through to the uncompressed form
    }
  }
  return `${EDITOR_URL}#base64:${toBase64Url(json)}`
}
