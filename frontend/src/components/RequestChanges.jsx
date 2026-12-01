import { useEffect, useState } from 'react'
import { requestChanges } from '../lib/api.js'
import { SLACK_APPROVED } from '../utils/artifacts.js'
import { PencilIcon, XIcon } from './icons.jsx'

// Asking for changes to a phase re-runs that phase's agent with the feedback,
// then every phase after it, because those were built from the output that
// is about to change. Previous versions are kept.

const STAGES = {
  INGEST: {
    what: 'requirements',
    redoes:
      'The requirements are regenerated and a new project plan is drafted from them for approval in Slack. Everything after that is rebuilt, one approved step at a time.',
    example: 'e.g. Add a "waiting list" feature for full events, and make admins an actor.',
  },
  PLAN: {
    what: 'project plan',
    redoes:
      'The project plan is regenerated and waits for approval in Slack again. Everything after it is rebuilt, one approved step at a time.',
    example: 'e.g. Split development into two phases and add a testing milestone.',
  },
  WBS: {
    what: 'work breakdown',
    redoes:
      'The work breakdown is regenerated, published to ClickUp again (the earlier tasks are kept) and waits for your approval here. The diagrams and prototype are rebuilt after that.',
    example: 'e.g. Break the booking feature into smaller tasks of at most 3 days each.',
  },
  DESIGN: {
    what: 'system diagrams',
    redoes:
      'The diagrams are regenerated and wait for your approval here. Once they are approved, the prototype is rebuilt from them and deployed to a new link. The old prototype stays online.',
    example: 'e.g. Add a Payment entity to the ERD and show the payment gateway in the architecture.',
  },
  PROTOTYPE: {
    what: 'prototype',
    redoes:
      'The prototype is regenerated, committed to GitHub, deployed to a new link and waits for your approval here. The old prototype stays online.',
    example: 'e.g. Add a "My bookings" screen and make the home page show upcoming events first.',
  },
}

const BUSY = new Set(['PENDING', 'RUNNING'])
const REVIEWABLE = new Set(['COMPLETE', 'FAILED', 'AWAITING_APPROVAL'])

// Why changes cannot be requested right now, or null if they can.
function blockedReason(run, stage) {
  if (run.status === 'CANCELLED') return 'This project was cancelled.'
  if (BUSY.has(run.status)) return 'The agents are working on this project. Wait until they finish.'
  const current = run.stages.find((s) => s.kind === stage)
  if (!current || !REVIEWABLE.has(current.status)) return 'This phase has not been produced yet.'
  if (SLACK_APPROVED.has(stage) && current.status === 'AWAITING_APPROVAL')
    return 'The project plan is waiting for a decision in Slack. Use its card there.'
  return null
}

export default function RequestChangesButton({ run, stage, onRequested, className = '' }) {
  const [open, setOpen] = useState(false)
  const info = STAGES[stage]
  const current = run.stages.find((s) => s.kind === stage)
  // Shown once the phase has produced something; disabled while agents work.
  const visible = current && (REVIEWABLE.has(current.status) || current.status === 'RUNNING')
  if (!info || !visible) return null

  const reason = blockedReason(run, stage)
  return (
    <>
      <button
        onClick={() => setOpen(true)}
        disabled={Boolean(reason)}
        title={reason || `Ask the agent to revise the ${info.what}`}
        className={`inline-flex items-center gap-2 rounded-lg border border-teal-600 bg-white px-4 py-2 text-sm font-semibold text-teal-700 transition hover:bg-teal-50 disabled:cursor-not-allowed disabled:border-slate-200 disabled:text-slate-400 disabled:hover:bg-white ${className}`}
      >
        <PencilIcon className="h-4 w-4" />
        Request changes
      </button>
      {open && (
        <RequestChangesDialog
          run={run}
          stage={stage}
          info={info}
          onClose={() => setOpen(false)}
          onSent={() => {
            setOpen(false)
            onRequested?.()
          }}
        />
      )}
    </>
  )
}

function RequestChangesDialog({ run, stage, info, onClose, onSent }) {
  const [feedback, setFeedback] = useState('')
  const [sending, setSending] = useState(false)
  const [error, setError] = useState(null)

  useEffect(() => {
    const onKey = (event) => event.key === 'Escape' && !sending && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose, sending])

  async function submit(event) {
    event.preventDefault()
    const text = feedback.trim()
    if (!text) return
    setSending(true)
    setError(null)
    try {
      await requestChanges(run.id, stage, text)
      onSent()
    } catch (err) {
      setError(err.message)
      setSending(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/50 p-4"
      onClick={() => !sending && onClose()}
    >
      <form
        onSubmit={submit}
        onClick={(event) => event.stopPropagation()}
        className="w-full max-w-lg rounded-xl bg-white p-6 shadow-xl"
        role="dialog"
        aria-modal="true"
        aria-labelledby="request-changes-title"
      >
        <div className="flex items-start justify-between gap-4">
          <div>
            <h2 id="request-changes-title" className="text-lg font-semibold text-slate-900">
              Request changes to the {info.what}
            </h2>
            <p className="mt-1 text-sm text-slate-500">
              Describe what should change. The agent revises its work using your feedback.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            disabled={sending}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
            aria-label="Close"
          >
            <XIcon className="h-5 w-5" />
          </button>
        </div>

        <label htmlFor="change-feedback" className="mt-5 block text-sm font-medium text-slate-700">
          What should change?
        </label>
        <textarea
          id="change-feedback"
          value={feedback}
          onChange={(event) => setFeedback(event.target.value)}
          rows={5}
          maxLength={4000}
          autoFocus
          placeholder={info.example}
          className="mt-1.5 w-full rounded-lg border border-slate-300 px-3 py-2 text-sm text-slate-900 placeholder:text-slate-400 focus:border-teal-500 focus:outline-none focus:ring-2 focus:ring-teal-500/20"
        />

        <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800">
          <span className="font-semibold">What happens: </span>
          {info.redoes} Earlier versions are kept.
        </p>

        {error && (
          <p className="mt-3 rounded-lg border border-red-200 bg-red-50 px-3 py-2 text-sm text-red-700">
            {error}
          </p>
        )}

        <div className="mt-6 flex justify-end gap-3">
          <button
            type="button"
            onClick={onClose}
            disabled={sending}
            className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
          >
            Cancel
          </button>
          <button
            type="submit"
            disabled={sending || !feedback.trim()}
            className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500 disabled:opacity-50"
          >
            {sending ? 'Sending…' : 'Send to the agent'}
          </button>
        </div>
      </form>
    </div>
  )
}
