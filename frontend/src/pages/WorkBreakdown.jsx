import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { checkClickUpNow, getWbs } from '../lib/api.js'
import { usePolling } from '../hooks/usePolling.js'
import { useProject } from '../hooks/useProject.js'
import { DEVIATION_LABEL, formatDate, formatDateTime } from '../utils/runStatus.js'
import ProjectGate from '../components/ProjectGate.jsx'
import ProjectSwitcher from '../components/ProjectSwitcher.jsx'
import RequestChangesButton from '../components/RequestChanges.jsx'
import ApproveButton from '../components/ApproveButton.jsx'
import StatCard from '../components/StatCard.jsx'
import { Badge, Card, EmptyState, ErrorNote, PageHeader, ProgressBar } from '../components/ui.jsx'
import {
  AlertTriangleIcon,
  CheckCircleIcon,
  ClockIcon,
  ExternalLinkIcon,
  ListIcon,
  PencilIcon,
} from '../components/icons.jsx'

// How each kind of ClickUp change is flagged on a task.
const CHANGE_STYLE = {
  TASK_RENAMED: 'bg-blue-50 text-blue-700',
  DESCRIPTION_CHANGED: 'bg-blue-50 text-blue-700',
  TASK_ADDED: 'bg-purple-50 text-purple-700',
  DUE_DATE_MOVED: 'bg-amber-50 text-amber-700',
  OVERDUE: 'bg-red-50 text-red-600',
  DEPENDENCY_LATE: 'bg-amber-50 text-amber-700',
  TASK_REMOVED: 'bg-red-50 text-red-600',
}

function StatusPill({ task }) {
  if (task.removed) return <Badge className="bg-red-50 text-red-600">Deleted</Badge>
  if (!task.status) return <Badge>Not synced</Badge>
  const done = task.status_type === 'done' || task.status_type === 'closed'
  return (
    <span className="inline-flex shrink-0 items-center gap-1.5 rounded-md bg-slate-100 px-2 py-0.5 text-xs font-semibold capitalize text-slate-700">
      <span
        className="h-2 w-2 rounded-full"
        style={{ backgroundColor: task.status_color || (done ? '#22c55e' : '#94a3b8') }}
      />
      {task.status}
    </span>
  )
}

function TaskRow({ task }) {
  const renamed = task.planned_name && task.planned_name !== task.name
  return (
    <div className={`flex gap-4 px-6 py-4 ${task.removed ? 'opacity-60' : ''}`}>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2">
          <p className={`font-medium text-slate-900 ${task.removed ? 'line-through' : ''}`}>
            {task.name}
          </p>
          {task.changes.map((kind) => (
            <Badge key={kind} className={CHANGE_STYLE[kind] || 'bg-slate-100 text-slate-600'}>
              {DEVIATION_LABEL[kind] || kind}
            </Badge>
          ))}
        </div>
        {renamed && (
          <p className="mt-0.5 text-xs text-slate-400">Planned as “{task.planned_name}”</p>
        )}
        {task.description && (
          <p className="mt-1 line-clamp-2 whitespace-pre-line text-sm text-slate-500">
            {task.description}
          </p>
        )}
        <div className="mt-2 flex flex-wrap gap-x-4 gap-y-1 text-xs text-slate-500">
          {task.owner_role && <span>Role: {task.owner_role}</span>}
          {task.estimate_days && <span>Estimate: {task.estimate_days} d</span>}
          {task.depends_on.length > 0 && <span>Depends on: {task.depends_on.join(', ')}</span>}
        </div>
      </div>
      <div className="flex w-44 shrink-0 flex-col items-end gap-1.5 text-right">
        <StatusPill task={task} />
        <p className="text-xs text-slate-500">
          {task.assignees.length ? task.assignees.join(', ') : 'Unassigned'}
        </p>
        <p className="text-xs text-slate-400">
          {task.due ? `Due ${formatDate(task.due)}` : 'No due date'}
        </p>
        {task.url && (
          <a
            href={task.url}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-xs font-medium text-teal-600 hover:text-teal-500"
          >
            Open <ExternalLinkIcon className="h-3 w-3" />
          </a>
        )}
      </div>
    </div>
  )
}

// [[phase, tasks], ...] in the order phases first appear. A Map (not an
// object) keeps that insertion order, which is the plan's phase order.
function groupByPhase(tasks) {
  const groups = new Map()
  for (const task of tasks) {
    const phase = task.phase || 'Other'
    if (!groups.has(phase)) groups.set(phase, [])
    groups.get(phase).push(task)
  }
  return [...groups.entries()]
}

// Work Breakdown page: the WBS tasks grouped by phase, with live ClickUp
// status and any edits made in ClickUp since the plan was published.
export default function WorkBreakdown() {
  const { id } = useParams()
  const project = useProject(id)
  const { data: wbs, error } = usePolling(() => getWbs(id), 15000)
  // A manual sync's result is shown until a poll arrives that is at least as
  // fresh (compared by synced_at), so an older poll cannot hide it.
  const [override, setOverride] = useState(null)
  const [syncing, setSyncing] = useState(false)
  const [syncError, setSyncError] = useState(null)
  const shown = override && wbs && override.synced_at >= (wbs.synced_at || '') ? override : wbs

  async function syncNow({ quiet = false } = {}) {
    setSyncing(true)
    setSyncError(null)
    try {
      await checkClickUpNow(id)
      setOverride(await getWbs(id))
    } catch (err) {
      // Opening the page syncs quietly: a project that was never published
      // answers 400, which is not an error worth showing.
      if (!quiet) setSyncError(err.message)
    } finally {
      setSyncing(false)
    }
  }

  // Fresh from ClickUp on arrival, rather than as of the last background check.
  useEffect(() => {
    syncNow({ quiet: true })
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])

  return (
    <ProjectGate {...project} run={project.data} title="Work Breakdown">
      {(run) => (
        <div>
          <PageHeader
            title="Work Breakdown"
            subtitle={`Tasks for ${run.title}, as they are in ClickUp now`}
          >
            <ProjectSwitcher currentId={run.id} section="wbs" />
            <RequestChangesButton run={run} stage="WBS" onRequested={project.refresh} />
            <ApproveButton run={run} stage="WBS" onApproved={project.refresh} />
            {shown?.published && (
              <>
                <button
                  onClick={() => syncNow()}
                  disabled={syncing}
                  className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500 disabled:opacity-50"
                >
                  {syncing ? 'Syncing…' : 'Sync with ClickUp now'}
                </button>
                <a
                  href={shown.clickup_url}
                  target="_blank"
                  rel="noreferrer"
                  className="rounded-lg border border-slate-200 bg-white px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
                >
                  Open in ClickUp
                </a>
              </>
            )}
          </PageHeader>

          {(syncError || shown?.error || error) && (
            <ErrorNote>
              Could not reach ClickUp: {syncError || shown?.error || error?.message}
            </ErrorNote>
          )}

          {!shown ? (
            <p className="text-slate-500">Loading…</p>
          ) : shown.tasks.length === 0 ? (
            <EmptyState icon={ListIcon} title="No work breakdown yet">
              The task list is built and published to ClickUp after the plan is approved in Slack.
            </EmptyState>
          ) : (
            <>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
                <StatCard
                  icon={ListIcon}
                  label="Tasks"
                  value={shown.total}
                  iconColorClass="bg-teal-50 text-teal-600"
                />
                <StatCard
                  icon={CheckCircleIcon}
                  label="Done"
                  value={shown.done}
                  iconColorClass="bg-green-50 text-green-600"
                />
                <StatCard
                  icon={ClockIcon}
                  label="In Progress"
                  value={shown.in_progress}
                  iconColorClass="bg-blue-50 text-blue-600"
                />
                <StatCard
                  icon={PencilIcon}
                  label="Changed in ClickUp"
                  value={shown.changed}
                  iconColorClass="bg-purple-50 text-purple-600"
                />
              </div>

              <Card className="mt-6">
                <div className="flex flex-wrap items-center justify-between gap-2 text-sm">
                  <span className="text-slate-500">Completed in ClickUp</span>
                  <span className="font-semibold text-slate-900">{shown.progress}%</span>
                </div>
                <div className="mt-2">
                  <ProgressBar value={shown.progress} />
                </div>
                <p className="mt-3 text-xs text-slate-400">
                  {shown.published
                    ? shown.synced_at
                      ? `Last synced ${formatDateTime(shown.synced_at)} · syncs automatically every few minutes`
                      : 'Not synced yet'
                    : 'Publishing to ClickUp is turned off; this is the planned breakdown.'}
                </p>
              </Card>

              {shown.added.length > 0 && (
                <div className="mt-6 flex items-start gap-3 rounded-xl border border-purple-200 bg-purple-50 px-5 py-4 text-sm text-purple-800">
                  <AlertTriangleIcon className="mt-0.5 h-5 w-5 shrink-0" />
                  <p>
                    {shown.added.length} task{shown.added.length === 1 ? ' was' : 's were'} added in
                    ClickUp and {shown.added.length === 1 ? 'is' : 'are'} not part of the approved
                    plan, so the diagrams and prototype do not cover{' '}
                    {shown.added.length === 1 ? 'it' : 'them'}.
                  </p>
                </div>
              )}

              {groupByPhase([...shown.tasks, ...shown.added]).map(([phase, tasks]) => (
                <div
                  key={phase}
                  className="mt-6 overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm"
                >
                  <div className="flex items-center justify-between border-b border-slate-100 px-6 py-4">
                    <h2 className="font-semibold text-slate-900">{phase}</h2>
                    <span className="text-sm text-slate-500">
                      {tasks.filter((t) => t.status_type === 'done' || t.status_type === 'closed').length}
                      /{tasks.length} done
                    </span>
                  </div>
                  <div className="divide-y divide-slate-100">
                    {tasks.map((task) => (
                      <TaskRow key={task.clickup_id || task.wbs_id} task={task} />
                    ))}
                  </div>
                </div>
              ))}
            </>
          )}
        </div>
      )}
    </ProjectGate>
  )
}
