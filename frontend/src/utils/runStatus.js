// Display helpers for pipeline runs: status labels and colours, stage names,
// and date formatting. Pure functions, no API calls.

// Label and badge colour for each run status the backend can return.
export const RUN_STATUS = {
  PENDING: { label: 'Pending', badge: 'bg-slate-100 text-slate-600' },
  RUNNING: { label: 'Running', badge: 'bg-blue-50 text-blue-600' },
  AWAITING_APPROVAL: { label: 'Awaiting approval', badge: 'bg-amber-50 text-amber-600' },
  COMPLETE: { label: 'Complete', badge: 'bg-green-50 text-green-600' },
  FAILED: { label: 'Failed', badge: 'bg-red-50 text-red-600' },
  CANCELLED: { label: 'Cancelled', badge: 'bg-slate-100 text-slate-500' },
}

// Display names for the backend's stage identifiers, in pipeline order.
export const STAGE_LABEL = {
  INGEST: 'Requirements',
  PLAN: 'Planning',
  WBS: 'WBS',
  DESIGN: 'Design',
  PROTOTYPE: 'Prototype',
  DONE: 'Done',
}

// Falls back to a readable form of the identifier if the backend adds a stage.
export function stageLabel(kind) {
  if (!kind) return ''
  return STAGE_LABEL[kind] || kind.charAt(0) + kind.slice(1).toLowerCase().replace(/_/g, ' ')
}

// Statuses where the pipeline is working and no human action is possible yet.
export const IN_PROGRESS = new Set(['PENDING', 'RUNNING'])

// Label + badge for a status; an unknown status shows as-is in grey, never crashes.
export function statusInfo(status) {
  return RUN_STATUS[status] || { label: status, badge: 'bg-slate-100 text-slate-600' }
}

// The newest version of an artifact kind (e.g. 'PLAN'). Revising a stage adds
// a new version rather than replacing the old one, so pick the highest.
export function latestArtifact(run, kind) {
  const matching = (run?.artifacts || []).filter((artifact) => artifact.kind === kind)
  if (matching.length === 0) return null
  return matching.reduce((best, artifact) => (artifact.version > best.version ? artifact : best))
}

// ISO timestamp from the backend -> "Dec 1, 2026, 09:05 AM" in the user's timezone.
export function formatDateTime(iso) {
  return new Date(iso).toLocaleString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  })
}

// ISO timestamp -> "Dec 1, 2026"; a dash when there is no date.
export function formatDate(iso) {
  if (!iso) return '—'
  return new Date(iso).toLocaleDateString('en-US', {
    year: 'numeric',
    month: 'short',
    day: 'numeric',
  })
}

// Relative time such as "5 minutes ago" or "2 weeks ago".
export function timeAgo(iso) {
  if (!iso) return ''
  // Clamp at 0 so a server clock slightly ahead of the browser never shows negative times.
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000)
  if (seconds < 60) return 'just now'
  // [how many of this unit make the next one, unit name]. Starting in minutes,
  // keep dividing until the value is smaller than the next unit's size.
  // 4.35 = average weeks per month.
  const units = [
    [60, 'minute'],
    [24, 'hour'],
    [7, 'day'],
    [4.35, 'week'],
    [12, 'month'],
  ]
  let value = seconds / 60
  let unit = 'minute'
  for (const [size, name] of units) {
    unit = name
    if (value < size) break
    value /= size
  }
  const whole = Math.floor(value)
  return `${whole} ${unit}${whole === 1 ? '' : 's'} ago`
}

// The purple phase pill next to a project title.
export function phaseInfo(run) {
  if (run.status === 'COMPLETE') return { label: 'Delivered', badge: 'bg-green-50 text-green-700' }
  if (run.status === 'FAILED') return { label: 'Failed', badge: 'bg-red-50 text-red-600' }
  if (run.status === 'CANCELLED') return { label: 'Cancelled', badge: 'bg-slate-100 text-slate-500' }
  if (run.status === 'AWAITING_APPROVAL')
    return { label: 'Awaiting approval', badge: 'bg-amber-50 text-amber-700' }
  return {
    label: run.current_stage ? stageLabel(run.current_stage) : 'Starting',
    badge: 'bg-purple-50 text-purple-700',
  }
}

export const DEVIATION_LABEL = {
  OVERDUE: 'Overdue',
  DUE_SOON: 'At risk',
  DUE_DATE_MOVED: 'Due date moved',
  DEPENDENCY_LATE: 'Blocked by late task',
  TASK_REMOVED: 'Removed from ClickUp',
  TASK_RENAMED: 'Renamed in ClickUp',
  DESCRIPTION_CHANGED: 'Edited in ClickUp',
  TASK_ADDED: 'Added in ClickUp',
}

export const SEVERITY_BADGE = {
  critical: 'bg-red-50 text-red-600',
  warning: 'bg-amber-50 text-amber-600',
  info: 'bg-blue-50 text-blue-600',
}
