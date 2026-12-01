import { useParams } from 'react-router-dom'
import { getRunActivity } from '../lib/api.js'
import { usePolling } from '../hooks/usePolling.js'
import { useProject } from '../hooks/useProject.js'
import { formatDateTime } from '../utils/runStatus.js'
import ActivityIcon, { STATUS_PILL } from '../components/ActivityIcon.jsx'
import ProjectGate from '../components/ProjectGate.jsx'
import ProjectSwitcher from '../components/ProjectSwitcher.jsx'
import StatCard from '../components/StatCard.jsx'
import { Badge, Card, PageHeader } from '../components/ui.jsx'
import { CalendarIcon, CheckCircleIcon, CircleIcon, ClockIcon } from '../components/icons.jsx'

// Timeline page for one project: every event of its run (stages, approvals,
// ClickUp deviations, schedule changes) as a vertical list. The events are
// built by the backend (app/api/activity.py); this page only displays them.

// Colour of the dot on the timeline line, by event status.
const DOT = {
  completed: 'bg-green-500',
  in_progress: 'bg-blue-500',
  pending: 'bg-amber-500',
  warning: 'bg-amber-500',
  failed: 'bg-red-500',
  upcoming: 'bg-slate-300',
}

function TimelineList({ events }) {
  return (
    <ol className="relative">
      {events.map((event, index) => {
        const pill = STATUS_PILL[event.status] || STATUS_PILL.upcoming
        const last = index === events.length - 1
        return (
          <li key={event.id} className="relative flex gap-4 pb-6">
            {/* The vertical connector line, drawn down to the next event (none after the last). */}
            {!last && <span className="absolute left-[5px] top-4 h-full w-px bg-slate-200" />}
            <span
              className={`relative z-10 mt-2 h-2.5 w-2.5 shrink-0 rounded-full ring-4 ring-white ${DOT[event.status]}`}
            />
            <ActivityIcon event={event} boxed />
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-start justify-between gap-2">
                <p
                  className={`font-medium ${event.status === 'upcoming' ? 'text-slate-400' : 'text-slate-900'}`}
                >
                  {event.title}
                </p>
                <div className="flex items-center gap-3">
                  <Badge className={pill.className}>{pill.label}</Badge>
                  <span className="w-36 text-right text-xs text-slate-400">
                    {event.at ? formatDateTime(event.at) : '—'}
                  </span>
                </div>
              </div>
              {event.detail && (
                <p
                  className={`mt-0.5 text-sm ${event.status === 'failed' ? 'text-red-600' : 'text-slate-500'}`}
                >
                  {event.detail}
                </p>
              )}
            </div>
          </li>
        )
      })}
    </ol>
  )
}

export default function Timeline() {
  const { id } = useParams()
  const project = useProject(id)
  const { data: events } = usePolling(() => getRunActivity(id), 3000)
  const list = events || []
  // count('pending', 'failed') = how many events have any of those statuses.
  const count = (...statuses) => list.filter((e) => statuses.includes(e.status)).length

  return (
    // ProjectGate shows loading / not-found states, and calls this function
    // with the run only once it has loaded.
    <ProjectGate {...project} run={project.data} title="Project Timeline">
      {(run) => (
        <div>
          <PageHeader title="Project Timeline" subtitle={`Track the progress of ${run.title}`}>
            <ProjectSwitcher currentId={run.id} section="timeline" />
          </PageHeader>

          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
            <StatCard
              icon={CheckCircleIcon}
              label="Completed"
              value={count('completed')}
              iconColorClass="bg-green-50 text-green-600"
            />
            <StatCard
              icon={ClockIcon}
              label="In Progress"
              value={count('in_progress')}
              iconColorClass="bg-amber-50 text-amber-600"
            />
            <StatCard
              icon={CircleIcon}
              label="Pending"
              value={count('pending', 'warning', 'failed')}
              iconColorClass="bg-blue-50 text-blue-600"
            />
            <StatCard
              icon={CalendarIcon}
              label="Upcoming"
              value={count('upcoming')}
              iconColorClass="bg-slate-100 text-slate-500"
            />
          </div>

          <Card
            title="Activity Timeline"
            subtitle="All project events and AI actions"
            className="mt-6"
          >
            {list.length === 0 ? (
              <p className="text-sm text-slate-500">Loading…</p>
            ) : (
              <TimelineList events={list} />
            )}
          </Card>
        </div>
      )}
    </ProjectGate>
  )
}
