import { useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertTriangleIcon, ChevronDownIcon } from './icons.jsx'
import { DEVIATION_LABEL, formatDateTime } from '../utils/runStatus.js'

const DOT = { critical: 'bg-red-500', warning: 'bg-amber-500' }

// Monitoring alerts, shown at the top of every dashboard page while any
// ClickUp task is overdue, at risk, blocked or deleted. This is where the team
// hears about them: they are not posted to Slack (MONITOR_SLACK_ALERTS).
export default function AlertBar({ alerts }) {
  const [open, setOpen] = useState(false)
  if (!alerts?.length) return null

  const critical = alerts.some((a) => a.severity === 'critical')
  const tone = critical
    ? 'border-red-200 bg-red-50 text-red-800'
    : 'border-amber-200 bg-amber-50 text-amber-800'

  return (
    <div className={`mb-6 rounded-xl border ${tone}`} role="status">
      <button
        onClick={() => setOpen(!open)}
        aria-expanded={open}
        className="flex w-full items-center gap-3 px-4 py-3 text-left"
      >
        <AlertTriangleIcon className="h-5 w-5 shrink-0" />
        <span className="flex-1 text-sm font-semibold">
          {alerts.length} task{alerts.length > 1 ? 's' : ''} in ClickUp need
          {alerts.length > 1 ? '' : 's'} attention
          <span className="ml-2 font-normal opacity-80">
            {alerts
              .slice(0, 2)
              .map((a) => a.task_name)
              .join(', ')}
            {alerts.length > 2 ? ` and ${alerts.length - 2} more` : ''}
          </span>
        </span>
        <span className="text-xs font-medium">{open ? 'Hide' : 'Show'}</span>
        <ChevronDownIcon className={`h-4 w-4 transition ${open ? 'rotate-180' : ''}`} />
      </button>

      {open && (
        <ul className="divide-y divide-black/5 border-t border-black/5 bg-white/60">
          {alerts.map((a) => (
            <li key={a.id} className="flex flex-wrap items-start gap-x-3 gap-y-1 px-4 py-3 text-sm">
              <span
                className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${DOT[a.severity] || 'bg-slate-400'}`}
              />
              <div className="min-w-0 flex-1">
                <p className="text-slate-900">
                  <span className="font-semibold">{DEVIATION_LABEL[a.kind] || a.kind}:</span>{' '}
                  {a.task_name}
                </p>
                <p className="text-slate-600">{a.message}</p>
                <p className="mt-0.5 text-xs text-slate-400">
                  {a.project_name || a.run_title} · detected {formatDateTime(a.detected_at)}
                </p>
              </div>
              <Link
                to={`/projects/${a.run_id}#monitoring`}
                className="shrink-0 rounded-lg border border-slate-200 bg-white px-3 py-1 text-xs font-semibold text-slate-700 hover:bg-slate-50"
              >
                Open project
              </Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  )
}
