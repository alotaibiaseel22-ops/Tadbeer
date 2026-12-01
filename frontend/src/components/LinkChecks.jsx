import { AlertTriangleIcon, CheckCircleIcon, CircleIcon, ExternalLinkIcon } from './icons.jsx'

const SERVICE = { slack: 'Slack channel', clickup: 'ClickUp list', github: 'GitHub repository' }

const STATUS = {
  ok: { icon: CheckCircleIcon, className: 'text-green-600' },
  failed: { icon: AlertTriangleIcon, className: 'text-red-600' },
  unchecked: { icon: CircleIcon, className: 'text-slate-400' },
}

// What the backend found at each of a project's links.
export default function LinkChecks({ checks }) {
  if (!checks?.length) return null
  return (
    <ul className="space-y-3">
      {checks.map((check) => {
        const { icon: Icon, className } = STATUS[check.status] || STATUS.unchecked
        return (
          <li key={check.service} className="flex gap-3">
            <Icon className={`mt-0.5 h-5 w-5 shrink-0 ${className}`} />
            <div className="min-w-0 text-sm">
              <p className="font-medium text-slate-900">
                {SERVICE[check.service] || check.service}
                {check.url && (
                  <a
                    href={check.url}
                    target="_blank"
                    rel="noreferrer"
                    className="ml-2 inline-flex items-center gap-1 font-normal text-teal-700 hover:underline"
                  >
                    open <ExternalLinkIcon className="h-3.5 w-3.5" />
                  </a>
                )}
              </p>
              <p className="text-slate-600">{check.detail}</p>
            </div>
          </li>
        )
      })}
    </ul>
  )
}
