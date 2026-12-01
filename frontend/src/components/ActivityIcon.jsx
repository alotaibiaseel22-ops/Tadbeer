import {
  AlertTriangleIcon,
  CheckCircleIcon,
  CircleIcon,
  ClockIcon,
  DocumentIcon,
  GitBranchIcon,
  XIcon,
} from './icons.jsx'

// Colour says how it went; for finished work the icon says what it was.
const STATUS = {
  completed: { icon: CheckCircleIcon, className: 'text-green-600 bg-green-50' },
  in_progress: { icon: ClockIcon, className: 'text-blue-600 bg-blue-50' },
  pending: { icon: ClockIcon, className: 'text-amber-600 bg-amber-50' },
  warning: { icon: AlertTriangleIcon, className: 'text-amber-600 bg-amber-50' },
  failed: { icon: XIcon, className: 'text-red-600 bg-red-50' },
  upcoming: { icon: CircleIcon, className: 'text-slate-400 bg-slate-100' },
}

const KIND_ICON = { INGEST: DocumentIcon, DESIGN: GitBranchIcon }

export const STATUS_PILL = {
  completed: { label: 'Completed', className: 'bg-green-50 text-green-700' },
  in_progress: { label: 'In Progress', className: 'bg-blue-50 text-blue-700' },
  pending: { label: 'Pending', className: 'bg-amber-50 text-amber-700' },
  warning: { label: 'Attention', className: 'bg-amber-50 text-amber-700' },
  failed: { label: 'Failed', className: 'bg-red-50 text-red-700' },
  upcoming: { label: 'Upcoming', className: 'bg-slate-100 text-slate-500' },
}

export default function ActivityIcon({ event, size = 'h-4 w-4', boxed = false }) {
  const status = STATUS[event.status] || STATUS.upcoming
  const Icon = (event.status === 'completed' && KIND_ICON[event.kind]) || status.icon
  if (!boxed) return <Icon className={`${size} shrink-0 ${status.className.split(' ')[0]}`} />
  return (
    <span
      className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-lg ${status.className}`}
    >
      <Icon className={size} />
    </span>
  )
}
