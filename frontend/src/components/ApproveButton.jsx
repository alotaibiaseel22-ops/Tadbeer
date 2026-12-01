import { useState } from 'react'
import { approveStage } from '../lib/api.js'
import { SLACK_APPROVED, stageAwaiting } from '../utils/artifacts.js'
import { CheckCircleIcon } from './icons.jsx'

// Approves an output that is waiting on the dashboard, which lets the next
// agent start. Shown only while the stage is awaiting a decision; the project
// plan is approved in Slack, so it never gets this button.
export default function ApproveButton({ run, stage, onApproved, className = '' }) {
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)

  if (SLACK_APPROVED.has(stage) || !stageAwaiting(run, stage)) return null

  async function approve() {
    setSaving(true)
    setError(null)
    try {
      await approveStage(run.id, stage)
      onApproved?.()
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <span className="inline-flex flex-col items-end gap-1">
      <button
        onClick={approve}
        disabled={saving}
        className={`inline-flex items-center gap-2 rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500 disabled:opacity-50 ${className}`}
      >
        <CheckCircleIcon className="h-4 w-4" />
        {saving ? 'Approving…' : 'Approve'}
      </button>
      {error && <span className="max-w-xs text-right text-xs text-red-600">{error}</span>}
    </span>
  )
}
