import { useEffect, useState } from 'react'
import MermaidDiagram from './MermaidDiagram.jsx'
import { ExternalLinkIcon, XIcon } from './icons.jsx'
import { mermaidLiveUrl } from '../utils/mermaidLive.js'

const secondaryButton =
  'inline-flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-xs font-semibold text-slate-700 transition hover:bg-slate-50'

// A diagram opened over the page, large enough to read a detailed design.
export default function DiagramViewer({ diagram, label, onClose }) {
  const [fit, setFit] = useState(true)
  const [editUrl, setEditUrl] = useState(null)
  const [copied, setCopied] = useState(false)

  useEffect(() => {
    const onKey = (event) => event.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  // Built ahead of the click, so the link opens synchronously and is not
  // treated as a popup.
  useEffect(() => {
    let cancelled = false
    setEditUrl(null)
    mermaidLiveUrl(diagram.text || '')
      .then((url) => !cancelled && setEditUrl(url))
      .catch(() => !cancelled && setEditUrl(null))
    return () => {
      cancelled = true
    }
  }, [diagram.text])

  async function copySource() {
    try {
      await navigator.clipboard.writeText(diagram.text || '')
      setCopied(true)
      setTimeout(() => setCopied(false), 2000)
    } catch {
      setCopied(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 p-4"
      onClick={onClose}
    >
      <div
        className="flex max-h-[94vh] w-full max-w-6xl flex-col rounded-xl bg-white shadow-xl"
        onClick={(event) => event.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-label={diagram.data?.title || diagram.name}
      >
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-6 py-4">
          <div className="min-w-0">
            <p className="text-xs font-semibold uppercase tracking-wide text-teal-600">{label}</p>
            <h2 className="text-lg font-semibold text-slate-900">
              {diagram.data?.title || diagram.name}
            </h2>
          </div>
          <div className="flex flex-wrap items-center justify-end gap-2">
            {editUrl && (
              <a
                href={editUrl}
                target="_blank"
                rel="noreferrer"
                title="Open this diagram in the Mermaid Live Editor. Changes there are not saved back to Tadbeer."
                className="inline-flex items-center gap-1.5 rounded-lg bg-teal-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-teal-500"
              >
                Edit in Mermaid Live
                <ExternalLinkIcon className="h-3.5 w-3.5" />
              </a>
            )}
            <button onClick={copySource} className={secondaryButton}>
              {copied ? 'Copied ✓' : 'Copy code'}
            </button>
            <button onClick={() => setFit(!fit)} className={secondaryButton}>
              {fit ? 'Actual size' : 'Fit to width'}
            </button>
            <button
              onClick={onClose}
              className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
              aria-label="Close"
            >
              <XIcon className="h-5 w-5" />
            </button>
          </div>
        </div>

        <div className="overflow-y-auto px-6 py-5">
          {diagram.data?.explanation && (
            <p className="mb-5 text-sm text-slate-600">{diagram.data.explanation}</p>
          )}
          <div className="rounded-lg border border-slate-100 p-4">
            <MermaidDiagram source={diagram.text} fit={fit} />
          </div>
          <details className="mt-4">
            <summary className="cursor-pointer text-sm font-medium text-teal-600 hover:text-teal-500">
              Mermaid source
            </summary>
            <p className="mt-2 text-xs text-slate-500">
              Edits made in Mermaid Live are not saved back here. Copy the updated code from the
              editor, or ask for changes by re-running the design stage with feedback.
            </p>
            <pre className="mt-2 overflow-x-auto rounded-lg bg-slate-50 p-4 text-xs text-slate-700">
              {diagram.text}
            </pre>
          </details>
        </div>
      </div>
    </div>
  )
}
