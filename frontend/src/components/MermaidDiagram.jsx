import { useEffect, useId, useState } from 'react'

// Mermaid is large, so it is loaded the first time a diagram is shown rather
// than with the rest of the dashboard.
let mermaidReady = null

function loadMermaid() {
  if (!mermaidReady) {
    mermaidReady = import('mermaid').then(({ default: mermaid }) => {
      // strict: labels come from the model, so no HTML or click handlers.
      mermaid.initialize({ startOnLoad: false, securityLevel: 'strict', theme: 'neutral' })
      return mermaid
    })
  }
  return mermaidReady
}

// fit: shrink to the card's width. Otherwise natural size, scrolling sideways,
// which is the readable view for a wide, detailed diagram.
// The same known-safe repairs the backend applies (backend/app/mermaid.py), for
// diagrams stored before it did: empty edge labels, and words Mermaid does not
// allow after an ERD attribute name (NULLABLE, UNIQUE...), moved to a comment.
function repair(source) {
  const header = source.trim().split(/\s/)[0]
  if (header === 'flowchart' || header === 'graph') {
    return source
      .replace(/\s--\s*""\s*(-->|-\.->|==>)/g, ' $1')
      .replace(/(-->|-\.->|==>|---)\s*\|\s*""\s*\|/g, '$1')
  }
  if (header !== 'erDiagram') return source
  let depth = 0
  return source
    .split('\n')
    .map((line) => {
      const trimmed = line.trim()
      if (trimmed.endsWith('{')) depth += 1
      else if (trimmed === '}') depth = Math.max(0, depth - 1)
      if (depth === 0 || trimmed.endsWith('{') || !trimmed || trimmed.startsWith('%%')) return line
      const match = line.match(/^(\s*)([\w[\]()-]+)\s+([\w-]+)((?:\s+[^\s"]+)*)(\s+"[^"]*")?\s*$/)
      if (!match) return line
      const [, indent, type, name, extras = '', comment = ''] = match
      const words = extras.split(/[\s,]+/).filter(Boolean)
      const keys = words.filter((w) => ['PK', 'FK', 'UK'].includes(w.toUpperCase()))
      const dropped = words.filter((w) => !['PK', 'FK', 'UK'].includes(w.toUpperCase()))
      if (dropped.length === 0) return line
      const note = [comment.trim().replace(/^"|"$/g, ''), dropped.join(' ').toLowerCase()]
        .filter(Boolean)
        .join(' ')
      return `${indent}${type} ${name}${keys.length ? ` ${keys.join(',').toUpperCase()}` : ''} "${note}"`
    })
    .join('\n')
}

export default function MermaidDiagram({ source, fit = true }) {
  const id = `mermaid-${useId().replace(/[^a-zA-Z0-9]/g, '')}`
  const [svg, setSvg] = useState(null)
  const [error, setError] = useState(null)

  useEffect(() => {
    let cancelled = false
    setError(null)
    loadMermaid()
      .then((mermaid) =>
        mermaid.render(id, source).catch((error) => {
          const repaired = repair(source)
          if (repaired === source) throw error
          return mermaid.render(id, repaired)
        }),
      )
      .then(({ svg: rendered }) => {
        if (!cancelled) setSvg(rendered)
      })
      .catch((err) => {
        if (!cancelled) setError(err?.message || String(err))
      })
    return () => {
      cancelled = true
    }
  }, [id, source])

  if (error) {
    return (
      <div>
        <p className="mb-2 text-sm text-red-600">This diagram could not be drawn: {error}</p>
        <pre className="overflow-x-auto rounded-lg bg-slate-50 p-4 text-xs text-slate-700">
          {source}
        </pre>
      </div>
    )
  }
  if (!svg) return <p className="text-sm text-slate-400">Drawing diagram…</p>
  // Mermaid emits width="100%" plus an inline max-width of the natural size;
  // pinning the width to that value shows the diagram at 100% scale.
  const natural = svg.match(/max-width:\s*([\d.]+)px/)?.[1]
  const shown = !fit && natural ? svg.replace(/width="100%"/, `width="${natural}"`) : svg
  return (
    <div
      className={`overflow-auto [&_svg]:mx-auto [&_svg]:h-auto ${
        fit ? '[&_svg]:max-w-full' : 'max-h-[80vh]'
      }`}
      dangerouslySetInnerHTML={{ __html: shown }}
    />
  )
}
