import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { useProject } from '../hooks/useProject.js'
import { planOf, requirementsApproved, requirementsOf } from '../utils/artifacts.js'
import ProjectGate from '../components/ProjectGate.jsx'
import ProjectSwitcher from '../components/ProjectSwitcher.jsx'
import RequestChangesButton from '../components/RequestChanges.jsx'
import { Badge, Card, EmptyState, PageHeader, Tabs } from '../components/ui.jsx'
import {
  AlertTriangleIcon,
  BoltIcon,
  BookIcon,
  CheckCircleIcon,
  ClockIcon,
  DocumentIcon,
  ListIcon,
  ShieldIcon,
} from '../components/icons.jsx'

// Requirements page: what the INGEST agent extracted from the Slack
// conversation (features, constraints, actors, open questions), plus a
// documentation tab combining requirements with the approved plan.

// MoSCoW priority from the backend -> the label and colour shown to users.
const PRIORITY = {
  MUST: { label: 'High', className: 'bg-red-50 text-red-600' },
  SHOULD: { label: 'Medium', className: 'bg-amber-50 text-amber-700' },
  COULD: { label: 'Low', className: 'bg-blue-50 text-blue-600' },
  WONT: { label: "Won't", className: 'bg-slate-100 text-slate-500' },
}

// Icon and colour per requirement type.
const TYPE = {
  functional: { icon: BoltIcon, className: 'text-blue-600' },
  non_functional: { icon: ShieldIcon, className: 'text-purple-600' },
  constraint: { icon: AlertTriangleIcon, className: 'text-amber-600' },
}

// One flat list, so the tabs are just filters over it.
function itemsOf(data) {
  return [
    ...(data.features || []).map((feature) => ({
      type: 'functional',
      title: feature.title,
      description: feature.description,
      priority: feature.priority,
      actor: feature.actor,
      source: feature.source,
    })),
    ...(data.non_functional || []).map((text) => ({ type: 'non_functional', title: text })),
    ...(data.constraints || []).map((constraint) => ({
      type: 'constraint',
      title: `${constraint.kind.charAt(0)}${constraint.kind.slice(1).toLowerCase()} constraint`,
      description: constraint.description,
    })),
  ]
}

function RequirementCard({ item, approved }) {
  const { icon: Icon, className } = TYPE[item.type]
  const priority = PRIORITY[item.priority]
  return (
    <div className="rounded-xl border border-slate-200 bg-white p-5 shadow-sm">
      <div className="flex items-start justify-between gap-4">
        <div className="flex min-w-0 gap-3">
          <Icon className={`mt-0.5 h-5 w-5 shrink-0 ${className}`} />
          <div className="min-w-0">
            <p className="font-semibold text-slate-900">{item.title}</p>
            {item.description && <p className="mt-1 text-sm text-slate-500">{item.description}</p>}
            {item.source && (
              <p className="mt-2 text-xs italic text-slate-400">From Slack: “{item.source}”</p>
            )}
          </div>
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1.5">
          {approved ? (
            <Badge className="bg-green-50 text-green-700" icon={CheckCircleIcon}>
              Approved
            </Badge>
          ) : (
            <Badge className="bg-amber-50 text-amber-700" icon={ClockIcon}>
              Pending
            </Badge>
          )}
          {priority && <Badge className={priority.className}>{priority.label}</Badge>}
          {item.actor && <Badge>{item.actor}</Badge>}
        </div>
      </div>
    </div>
  )
}

function Bullets({ items, empty = 'None.' }) {
  if (!items?.length) return <p className="text-sm text-slate-400">{empty}</p>
  return (
    <ul className="space-y-1.5 text-sm text-slate-600">
      {items.map((item, index) => (
        <li key={index} className="flex gap-2">
          <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-teal-500" />
          {item}
        </li>
      ))}
    </ul>
  )
}

function Documentation({ data, plan, counts }) {
  const [tab, setTab] = useState('overview')
  return (
    <Card
      title="Generated Documentation"
      icon={BookIcon}
      subtitle="AI-generated project documentation based on the requirements"
    >
      <div className="grid grid-cols-2 gap-1 rounded-lg bg-slate-100 p-1">
        {['overview', 'scope'].map((value) => (
          <button
            key={value}
            onClick={() => setTab(value)}
            className={`rounded-md py-1.5 text-sm font-medium capitalize transition ${
              tab === value ? 'bg-white text-slate-900 shadow-sm' : 'text-slate-600'
            }`}
          >
            {value}
          </button>
        ))}
      </div>

      <div className="mt-4 rounded-lg bg-slate-50 p-4 text-sm">
        {tab === 'overview' ? (
          <div className="space-y-3">
            <p className="font-semibold text-slate-900">Project: {data.project_name}</p>
            <p className="leading-relaxed text-slate-600">{data.goal}</p>
            {plan?.executive_summary && (
              <p className="leading-relaxed text-slate-600">{plan.executive_summary}</p>
            )}
            {data.actors?.length > 0 && (
              <div>
                <p className="mb-1.5 font-semibold text-slate-900">Users</p>
                <ul className="space-y-1.5 text-slate-600">
                  {data.actors.map((actor) => (
                    <li key={actor.name}>
                      <span className="font-medium text-slate-800">{actor.name}</span> —{' '}
                      {actor.description}
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        ) : (
          <div className="space-y-4">
            <div>
              <p className="mb-1.5 font-semibold text-slate-900">In scope</p>
              <Bullets items={plan?.in_scope} empty="Defined once the plan is drafted." />
            </div>
            <div>
              <p className="mb-1.5 font-semibold text-slate-900">Out of scope</p>
              <Bullets items={plan?.out_of_scope?.length ? plan.out_of_scope : data.out_of_scope} />
            </div>
            <div>
              <p className="mb-1.5 font-semibold text-slate-900">Assumptions</p>
              <Bullets items={data.assumptions} />
            </div>
            <div>
              <p className="mb-1.5 font-semibold text-slate-900">Open questions</p>
              <Bullets items={data.open_questions} />
            </div>
          </div>
        )}
      </div>

      <dl className="mt-5 space-y-3 text-sm">
        {[
          ['Total Requirements', counts.all, ListIcon],
          ['Functional', counts.functional, BoltIcon],
          ['Non-Functional', counts.non_functional, ShieldIcon],
          ['Constraints', counts.constraint, AlertTriangleIcon],
        ].map(([label, value, Icon]) => (
          <div key={label} className="flex items-center justify-between">
            <dt className="flex items-center gap-2 text-slate-500">
              <Icon className="h-4 w-4" />
              {label}
            </dt>
            <dd className="font-semibold text-slate-900">{value}</dd>
          </div>
        ))}
      </dl>
    </Card>
  )
}

const EDIT_KINDS = new Set(['TASK_RENAMED', 'DESCRIPTION_CHANGED', 'TASK_ADDED', 'TASK_REMOVED'])

// These requirements come from the Slack conversation; the tasks built from
// them can be edited in ClickUp afterwards. Say so when they have been.
function ClickUpEdits({ run }) {
  const edits = run.deviations.filter((d) => !d.resolved_at && EDIT_KINDS.has(d.kind))
  if (edits.length === 0) return null
  return (
    <div className="mb-6 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-blue-200 bg-blue-50 px-5 py-4 text-sm text-blue-800">
      <p>
        <span className="font-semibold">
          {edits.length} task{edits.length === 1 ? ' was' : 's were'} changed in ClickUp
        </span>{' '}
        since the plan was approved. The requirements below are from the Slack conversation.
      </p>
      <Link
        to={`/projects/${run.id}/wbs`}
        className="rounded-lg bg-white px-3 py-1.5 font-semibold text-blue-700 shadow-sm hover:bg-blue-100"
      >
        See the changes
      </Link>
    </div>
  )
}

export default function Requirements() {
  const { id } = useParams()
  const project = useProject(id)
  const [filter, setFilter] = useState('all')

  return (
    <ProjectGate {...project} run={project.data} title="Requirements">
      {(run) => {
        const data = requirementsOf(run)
        const plan = planOf(run)
        const approved = requirementsApproved(run)
        const items = data ? itemsOf(data) : []
        const counts = {
          all: items.length,
          functional: items.filter((i) => i.type === 'functional').length,
          non_functional: items.filter((i) => i.type === 'non_functional').length,
          constraint: items.filter((i) => i.type === 'constraint').length,
        }
        const shown = filter === 'all' ? items : items.filter((i) => i.type === filter)

        return (
          <div>
            <PageHeader
              title="Requirements"
              subtitle={`AI-generated requirements from the Slack conversation for ${run.title}`}
            >
              <ProjectSwitcher currentId={run.id} section="requirements" />
              <RequestChangesButton run={run} stage="INGEST" onRequested={project.refresh} />
              {data && (
                <>
                  <Badge className="bg-green-50 px-3 py-1 text-green-700" icon={CheckCircleIcon}>
                    {approved ? items.length : 0} Approved
                  </Badge>
                  <Badge className="bg-amber-50 px-3 py-1 text-amber-700" icon={ClockIcon}>
                    {approved ? 0 : items.length} Pending
                  </Badge>
                </>
              )}
            </PageHeader>

            <ClickUpEdits run={run} />

            {!data ? (
              <EmptyState icon={DocumentIcon} title="No requirements yet">
                {run.status === 'FAILED'
                  ? 'Requirements could not be extracted from the conversation.'
                  : 'The Requirements Agent is reading the Slack conversation…'}
              </EmptyState>
            ) : (
              <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
                <div className="space-y-4 xl:col-span-2">
                  <Tabs
                    value={filter}
                    onChange={setFilter}
                    tabs={[
                      { value: 'all', label: `All (${counts.all})`, icon: ListIcon },
                      { value: 'functional', label: 'Functional', icon: BoltIcon },
                      { value: 'non_functional', label: 'Non-Functional', icon: ShieldIcon },
                      { value: 'constraint', label: 'Constraints', icon: AlertTriangleIcon },
                    ]}
                  />
                  {shown.length === 0 ? (
                    <p className="text-sm text-slate-500">None in this category.</p>
                  ) : (
                    shown.map((item, index) => (
                      <RequirementCard key={index} item={item} approved={approved} />
                    ))
                  )}
                </div>
                <div className="self-start xl:sticky xl:top-8">
                  <Documentation data={data} plan={plan} counts={counts} />
                </div>
              </div>
            )}
          </div>
        )
      }}
    </ProjectGate>
  )
}
