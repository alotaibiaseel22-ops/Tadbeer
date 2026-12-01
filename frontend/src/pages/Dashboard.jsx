import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import { getRecentActivity, listRuns } from '../lib/api.js'
import { getCurrentProject } from '../lib/preferences.js'
import { usePolling } from '../hooks/usePolling.js'
import { useSlackUrl } from '../hooks/useSlackUrl.js'
import { formatDate, phaseInfo, timeAgo } from '../utils/runStatus.js'
import StatCard from '../components/StatCard.jsx'
import ActivityIcon from '../components/ActivityIcon.jsx'
import NewProjectModal from '../components/NewProjectModal.jsx'
import { Badge, Card, EmptyState, ErrorNote, ProgressBar } from '../components/ui.jsx'
import {
  ArrowRightIcon,
  ChatIcon,
  CheckCircleIcon,
  ClockIcon,
  FolderIcon,
  GitBranchIcon,
  ListIcon,
} from '../components/icons.jsx'

// Home page after sign-in: headline stats, the current project, every
// project, and a recent-activity feed. Refreshes every POLL_MS.

const POLL_MS = 4000
// Run statuses that count as "active" in the stats (not finished, failed or cancelled).
const ACTIVE = new Set(['PENDING', 'RUNNING', 'AWAITING_APPROVAL'])

function greeting() {
  const hour = new Date().getHours()
  if (hour < 12) return 'Good morning'
  if (hour < 18) return 'Good afternoon'
  return 'Good evening'
}

function today() {
  return new Date().toLocaleDateString('en-US', {
    weekday: 'long',
    year: 'numeric',
    month: 'long',
    day: 'numeric',
  })
}

// "https://github.com/owner/repo" -> "owner/repo", for a shorter label.
function repoName(url) {
  return url ? url.replace(/^https:\/\/github\.com\//, '') : null
}

// One external link (Slack / ClickUp / GitHub). Rendered as plain text until
// the pipeline has created the thing it points to.
function Integration({ icon: Icon, label, value, href }) {
  const body = (
    <>
      <Icon className="h-4 w-4 shrink-0 text-slate-400" />
      <span className="text-slate-500">{label}:</span>
      <span className="truncate font-medium text-slate-800">{value || 'Not yet'}</span>
    </>
  )
  return href ? (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="flex min-w-0 items-center gap-1.5 hover:text-teal-600"
    >
      {body}
    </a>
  ) : (
    <span className="flex min-w-0 items-center gap-1.5">{body}</span>
  )
}

// The large card for the current project: progress, links and shortcuts.
function FeaturedProject({ run }) {
  const phase = phaseInfo(run)
  const slackUrl = useSlackUrl(run.slack_channel_id)
  const button =
    'rounded-lg border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50'
  return (
    <Card>
      <div className="flex items-start justify-between gap-3">
        <h2 className="text-xl font-semibold text-slate-900">{run.title}</h2>
        <Badge className={phase.badge}>{phase.label}</Badge>
      </div>
      <p className="mt-2 line-clamp-2 text-sm text-slate-500">
        {run.description || 'The agent is reading the Slack conversation…'}
      </p>

      <div className="mt-5 flex justify-between text-sm">
        <span className="text-slate-500">Overall Progress</span>
        <span className="font-semibold text-slate-900">{run.progress}%</span>
      </div>
      <div className="mt-2">
        <ProgressBar value={run.progress} />
      </div>

      <div className="mt-5 grid grid-cols-1 gap-3 text-sm sm:grid-cols-3">
        <Integration
          icon={ChatIcon}
          label="Slack"
          value={run.slack_channel_id}
          href={run.slack_channel_id ? slackUrl : null}
        />
        <Integration
          icon={ListIcon}
          label="ClickUp"
          value={run.clickup_url ? 'Project folder' : null}
          href={run.clickup_url}
        />
        <Integration
          icon={GitBranchIcon}
          label="GitHub"
          value={repoName(run.github_repo_url)}
          href={run.github_repo_url}
        />
      </div>

      <div className="mt-6 flex flex-wrap gap-3">
        <Link
          to={`/projects/${run.id}`}
          className="inline-flex items-center gap-2 rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500"
        >
          View Project
          <ArrowRightIcon className="h-4 w-4" />
        </Link>
        <Link to={`/projects/${run.id}/diagrams`} className={button}>
          View Diagrams
        </Link>
        <Link to={`/projects/${run.id}/requirements`} className={button}>
          View Requirements
        </Link>
      </div>
    </Card>
  )
}

// One compact row in the "All Projects" list.
function ProjectRow({ run }) {
  const phase = phaseInfo(run)
  return (
    <Link
      to={`/projects/${run.id}`}
      className="flex items-center gap-4 rounded-lg px-3 py-3 transition hover:bg-slate-50"
    >
      <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg bg-teal-50 text-teal-600">
        <FolderIcon className="h-5 w-5" />
      </div>
      <div className="min-w-0 flex-1">
        <p className="truncate font-medium text-slate-900">{run.title}</p>
        <p className="text-xs text-slate-500">Started {formatDate(run.created_at)}</p>
      </div>
      <div className="hidden w-32 sm:block">
        <ProgressBar value={run.progress} />
      </div>
      <Badge className={phase.badge}>{phase.label}</Badge>
    </Link>
  )
}

export default function Dashboard() {
  const { user } = useAuth()
  const [showNew, setShowNew] = useState(false)
  // Two independent polls: the run list and the latest 6 activity events.
  const { data: runs, error, loading } = usePolling(listRuns, POLL_MS)
  const { data: activity } = usePolling(() => getRecentActivity(6), POLL_MS)
  const list = runs || [] // null until the first response arrives
  const firstName = (user?.fullName || '').split(' ')[0]

  const stats = [
    {
      label: list.filter((r) => ACTIVE.has(r.status)).length === 1 ? 'Active Project' : 'Active Projects',
      icon: FolderIcon,
      iconColorClass: 'bg-teal-50 text-teal-600',
      value: list.filter((r) => ACTIVE.has(r.status)).length,
    },
    {
      label: 'Approved Items',
      icon: CheckCircleIcon,
      iconColorClass: 'bg-green-50 text-green-600',
      value: list.reduce((sum, r) => sum + r.approved_count, 0),
    },
    {
      label: 'Pending Review',
      icon: ClockIcon,
      iconColorClass: 'bg-amber-50 text-amber-600',
      value: list.filter((r) => r.status === 'AWAITING_APPROVAL').length,
    },
    {
      label: 'Total Diagrams',
      icon: GitBranchIcon,
      iconColorClass: 'bg-purple-50 text-purple-600',
      value: list.reduce((sum, r) => sum + r.diagram_count, 0),
    },
  ]

  // Feature the project the user last opened; otherwise the newest one.
  const stored = getCurrentProject()
  const featured = list.find((r) => r.id === stored) || list[0]

  return (
    <div>
      <h1 className="text-3xl font-bold text-slate-900">
        {greeting()}, {firstName}
      </h1>
      <p className="mt-1 text-slate-500">{today()}</p>

      {error && (
        <div className="mt-4">
          <ErrorNote>{error.message}</ErrorNote>
        </div>
      )}

      <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {stats.map((stat) => (
          <StatCard key={stat.label} {...stat} />
        ))}
      </div>

      <div className="mt-6 grid grid-cols-1 gap-6 xl:grid-cols-3">
        <div className="space-y-6 xl:col-span-2">
          {loading ? (
            <p className="text-slate-500">Loading projects…</p>
          ) : featured ? (
            <FeaturedProject run={featured} />
          ) : (
            <EmptyState icon={FolderIcon} title="No projects yet">
              <button
                onClick={() => setShowNew(true)}
                className="font-medium text-teal-600 hover:text-teal-500"
              >
                Start your first project from Slack
              </button>
            </EmptyState>
          )}

          {list.length > 1 && (
            <Card title="All Projects" subtitle={`${list.length} projects`}>
              <div className="-mx-3 divide-y divide-slate-100">
                {list.map((run) => (
                  <ProjectRow key={run.id} run={run} />
                ))}
              </div>
            </Card>
          )}
        </div>

        <Card title="Recent Activity" className="self-start">
          {!activity || activity.length === 0 ? (
            <p className="text-sm text-slate-500">No activity yet.</p>
          ) : (
            <ul className="space-y-4">
              {activity.map((event) => (
                <li key={event.id} className="flex gap-3">
                  <span className="mt-0.5">
                    <ActivityIcon event={event} />
                  </span>
                  <Link to={`/projects/${event.run_id}/timeline`} className="min-w-0 group">
                    <p className="text-sm text-slate-800 group-hover:text-teal-600">
                      {event.title}
                    </p>
                    <p className="text-xs text-slate-400">
                      {list.length > 1 ? `${event.run_title} · ` : ''}
                      {timeAgo(event.at)}
                    </p>
                  </Link>
                </li>
              ))}
            </ul>
          )}
        </Card>
      </div>

      {showNew && <NewProjectModal onClose={() => setShowNew(false)} />}
    </div>
  )
}
