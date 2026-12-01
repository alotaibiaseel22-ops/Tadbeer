import { Fragment, useEffect, useState } from 'react'
import { Link, useLocation, useParams } from 'react-router-dom'
import { checkClickUpNow, proposeSchedule } from '../lib/api.js'
import { useProject } from '../hooks/useProject.js'
import { useSlackUrl } from '../hooks/useSlackUrl.js'
import { approvalPlace, planApproved, planOf, stageAwaiting } from '../utils/artifacts.js'
import {
  DEVIATION_LABEL,
  SEVERITY_BADGE,
  formatDate,
  formatDateTime,
  latestArtifact,
  phaseInfo,
  stageLabel,
} from '../utils/runStatus.js'
import ProjectGate from '../components/ProjectGate.jsx'
import ProjectSwitcher from '../components/ProjectSwitcher.jsx'
import RequestChangesButton from '../components/RequestChanges.jsx'
import ApproveButton from '../components/ApproveButton.jsx'
import { Badge, Card, ErrorNote, PageHeader, ProgressBar, initials } from '../components/ui.jsx'
import {
  ArrowRightIcon,
  CalendarIcon,
  ChatIcon,
  CheckCircleIcon,
  ClockIcon,
  DocumentIcon,
  ExternalLinkIcon,
  GitBranchIcon,
  GlobeIcon,
  ListIcon,
  UsersIcon,
  XIcon,
} from '../components/icons.jsx'

// Project Overview: the main page for one pipeline run. From top to bottom:
// the stage progress bar, links and team, the project plan (with approve /
// request changes), the prototype, and ClickUp monitoring (deviations from
// the plan and revised-schedule proposals). Polls the run via useProject.

// Badge colour for risk likelihood / impact in the plan.
const LEVEL_BADGE = {
  low: 'bg-green-50 text-green-700',
  medium: 'bg-amber-50 text-amber-700',
  high: 'bg-red-50 text-red-600',
}

function Bullets({ items }) {
  if (!items?.length) return <p className="text-sm text-slate-400">None.</p>
  return (
    <ul className="space-y-1.5 text-sm text-slate-700">
      {items.map((item, index) => (
        <li key={index} className="flex gap-2">
          <span className="mt-1.5 h-1.5 w-1.5 shrink-0 rounded-full bg-teal-500" />
          {item}
        </li>
      ))}
    </ul>
  )
}

function SectionTitle({ children }) {
  return <h2 className="mb-4 mt-10 text-xl font-bold text-slate-900">{children}</h2>
}

// ---------------------------------------------------------------- phases

// One stage in the progress strip. A stage awaiting approval counts as done:
// its output exists, it is only waiting for a human decision.
function Phase({ stage }) {
  const done = stage.status === 'COMPLETE' || stage.status === 'AWAITING_APPROVAL'
  const running = stage.status === 'RUNNING'
  const failed = stage.status === 'FAILED'
  // Stages report no percentage, so a running stage shows a fixed half-full bar.
  const fill = done || failed ? '100%' : running ? '55%' : '0%'
  return (
    <div className="min-w-0 flex-1">
      <div className="flex items-center gap-2">
        {done && <CheckCircleIcon className="h-5 w-5 shrink-0 text-green-500" />}
        {running && <ClockIcon className="h-5 w-5 shrink-0 animate-pulse text-teal-600" />}
        {failed && <XIcon className="h-5 w-5 shrink-0 text-red-500" />}
        {!done && !running && !failed && (
          <span className="h-5 w-5 shrink-0 rounded-full border-2 border-slate-200" />
        )}
        <span
          className={`truncate text-sm font-medium ${
            running ? 'text-teal-700' : done || failed ? 'text-slate-900' : 'text-slate-400'
          }`}
        >
          {stageLabel(stage.kind)}
        </span>
      </div>
      <div className="mt-2 h-1.5 rounded-full bg-teal-100">
        <div
          className={`h-1.5 rounded-full transition-all ${
            failed ? 'bg-red-500' : done ? 'bg-green-500' : 'bg-teal-600'
          }`}
          style={{ width: fill }}
        />
      </div>
      {stage.status === 'AWAITING_APPROVAL' && (
        <p className="mt-1 text-xs text-amber-600">
          Awaiting approval {approvalPlace(stage.kind)}
        </p>
      )}
    </div>
  )
}

function PhasesCard({ run, stages }) {
  const current = stages.find((s) => s.status === 'RUNNING' || s.status === 'AWAITING_APPROVAL')
  const caption =
    run.status === 'COMPLETE'
      ? 'All phases complete'
      : current
        ? `Current phase: ${stageLabel(current.kind)}`
        : run.status === 'FAILED'
          ? 'Stopped'
          : 'Starting'
  return (
    <Card title="Project Phases" subtitle={caption}>
      <div className="flex flex-col gap-4 md:flex-row md:items-start md:gap-2">
        {stages.map((stage, index) => (
          <Fragment key={stage.id}>
            {index > 0 && (
              <ArrowRightIcon className="hidden h-4 w-4 shrink-0 text-slate-300 md:mt-0.5 md:block" />
            )}
            <Phase stage={stage} />
          </Fragment>
        ))}
      </div>
    </Card>
  )
}

// ---------------------------------------------------------------- side cards

function IntegrationRow({ icon: Icon, name, value, href }) {
  return (
    <div className="flex items-center justify-between gap-3 py-3">
      <div className="flex min-w-0 items-center gap-3">
        <Icon className="h-5 w-5 shrink-0 text-slate-500" />
        <div className="min-w-0">
          <p className="text-sm font-medium text-slate-900">{name}</p>
          <p className="truncate text-xs text-slate-500">{value || 'Not created yet'}</p>
        </div>
      </div>
      {href && (
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="rounded-md p-1 text-slate-400 transition hover:bg-slate-100 hover:text-teal-600"
          aria-label={`Open ${name}`}
        >
          <ExternalLinkIcon className="h-4 w-4" />
        </a>
      )}
    </div>
  )
}

function IntegrationsCard({ run }) {
  const host = (url) => url?.replace(/^https?:\/\//, '').replace(/\/$/, '')
  const slackUrl = useSlackUrl(run.slack_channel_id)
  return (
    <Card title="Integrations">
      <div className="-my-3 divide-y divide-slate-100">
        <IntegrationRow
          icon={ChatIcon}
          name="Slack"
          value={run.slack_channel_id ? `Channel ${run.slack_channel_id}` : null}
          href={run.slack_channel_id ? slackUrl : null}
        />
        <IntegrationRow
          icon={ListIcon}
          name="ClickUp"
          value={run.clickup_url ? 'Work breakdown folder' : null}
          href={run.clickup_url}
        />
        <IntegrationRow
          icon={GitBranchIcon}
          name="GitHub"
          value={host(run.github_repo_url)?.replace('github.com/', '')}
          href={run.github_repo_url}
        />
        <IntegrationRow
          icon={GlobeIcon}
          name="Vercel"
          value={host(run.vercel_url)}
          href={run.vercel_url}
        />
      </div>
    </Card>
  )
}

function TeamCard({ team }) {
  return (
    <Card title="Team Members" icon={UsersIcon}>
      {team.length === 0 ? (
        <p className="text-sm text-slate-500">
          People who discuss the project in its Slack channel appear here.
        </p>
      ) : (
        <ul className="space-y-3">
          {team.map((member) => (
            <li key={member.name} className="flex items-center gap-3">
              <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-teal-50 text-xs font-semibold text-teal-700">
                {initials(member.name)}
              </span>
              <div className="min-w-0">
                <p className="truncate text-sm font-medium text-slate-900">{member.name}</p>
                <p className="truncate text-xs text-slate-500">
                  {member.role}
                  {member.messages > 0 &&
                    ` · ${member.messages} message${member.messages === 1 ? '' : 's'}`}
                </p>
              </div>
            </li>
          ))}
        </ul>
      )}
    </Card>
  )
}

function TimelineCard({ run }) {
  return (
    <Card title="Timeline" icon={CalendarIcon}>
      <dl className="divide-y divide-slate-100 text-sm">
        <div className="pb-3">
          <dt className="text-slate-500">Created</dt>
          <dd className="font-medium text-slate-900">{formatDate(run.created_at)}</dd>
        </div>
        <div className="py-3">
          <dt className="text-slate-500">Last Updated</dt>
          <dd className="font-medium text-slate-900">{formatDate(run.updated_at)}</dd>
        </div>
        <div className="pt-3">
          <dt className="text-slate-500">Progress</dt>
          <dd className="mt-2 flex items-center gap-3">
            <div className="flex-1">
              <ProgressBar value={run.progress} />
            </div>
            <span className="font-semibold text-slate-900">{run.progress}%</span>
          </dd>
        </div>
      </dl>
    </Card>
  )
}

function QuickActions({ run }) {
  const secondary =
    'inline-flex items-center gap-2 rounded-lg border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50'
  return (
    <Card title="Quick Actions">
      <div className="flex flex-wrap gap-3">
        <Link
          to={`/projects/${run.id}/requirements`}
          className="inline-flex items-center gap-2 rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500"
        >
          <DocumentIcon className="h-4 w-4" />
          View Requirements
        </Link>
        <Link to={`/projects/${run.id}/wbs`} className={secondary}>
          <ListIcon className="h-4 w-4" />
          Work Breakdown
        </Link>
        <Link to={`/projects/${run.id}/diagrams`} className={secondary}>
          <GitBranchIcon className="h-4 w-4" />
          View Diagrams
        </Link>
        <Link to={`/projects/${run.id}/timeline`} className={secondary}>
          <CalendarIcon className="h-4 w-4" />
          View Timeline
        </Link>
        {run.vercel_url && (
          <a href={run.vercel_url} target="_blank" rel="noreferrer" className={secondary}>
            <GlobeIcon className="h-4 w-4" />
            Open Live Prototype
          </a>
        )}
      </div>
    </Card>
  )
}

// ---------------------------------------------------------------- plan

function PlanSection({ data, approved, awaiting }) {
  return (
    <div className="space-y-6">
      <Card
        title="Executive Summary"
        subtitle={`Estimated ${data.estimated_total_days} working days`}
        action={
          approved ? (
            <Badge className="bg-green-50 text-green-700" icon={CheckCircleIcon}>
              Approved
            </Badge>
          ) : awaiting ? (
            <Badge className="bg-amber-50 text-amber-700" icon={ClockIcon}>
              Awaiting approval in Slack
            </Badge>
          ) : null
        }
      >
        <p className="text-slate-700">{data.executive_summary}</p>
        <div className="mt-5 grid grid-cols-1 gap-6 sm:grid-cols-2">
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">In scope</h3>
            <Bullets items={data.in_scope} />
          </div>
          <div>
            <h3 className="mb-2 text-sm font-semibold text-slate-900">Out of scope</h3>
            <Bullets items={data.out_of_scope} />
          </div>
        </div>
      </Card>

      <Card title="Delivery Phases" subtitle={`${data.phases?.length || 0} phases`}>
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {(data.phases || []).map((phase, index) => (
            <div key={index} className="rounded-lg border border-slate-100 p-4">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <p className="font-medium text-slate-900">
                  {index + 1}. {phase.name}
                </p>
                <Badge className="bg-teal-50 text-teal-700">
                  {phase.estimated_duration_days} days
                </Badge>
              </div>
              <p className="mb-3 mt-1 text-sm text-slate-600">{phase.objective}</p>
              <Bullets items={phase.deliverables} />
            </div>
          ))}
        </div>
      </Card>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card title="Milestones">
          {data.milestones?.length > 0 ? (
            <ul className="space-y-3 text-sm">
              {data.milestones.map((milestone, index) => (
                <li key={index}>
                  <p className="font-medium text-slate-900">
                    {milestone.name}{' '}
                    <span className="font-normal text-slate-400">· {milestone.target_phase}</span>
                  </p>
                  <p className="text-slate-600">{milestone.success_criteria}</p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-400">None.</p>
          )}
        </Card>
        <Card title="Risks">
          {data.risks?.length > 0 ? (
            <ul className="space-y-3 text-sm">
              {data.risks.map((risk, index) => (
                <li key={index}>
                  <div className="flex flex-wrap items-center gap-2">
                    <p className="font-medium text-slate-900">{risk.title}</p>
                    <Badge className={LEVEL_BADGE[risk.likelihood] || LEVEL_BADGE.medium}>
                      likelihood: {risk.likelihood}
                    </Badge>
                    <Badge className={LEVEL_BADGE[risk.impact] || LEVEL_BADGE.medium}>
                      impact: {risk.impact}
                    </Badge>
                  </div>
                  <p className="text-slate-600">{risk.mitigation}</p>
                </li>
              ))}
            </ul>
          ) : (
            <p className="text-sm text-slate-400">None.</p>
          )}
        </Card>
      </div>
    </div>
  )
}

// ---------------------------------------------------------------- prototype

function ExternalButton({ href, children, primary }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
        primary
          ? 'bg-teal-600 text-white hover:bg-teal-500'
          : 'border border-slate-200 text-slate-700 hover:bg-slate-50'
      }`}
    >
      {children}
    </a>
  )
}

function PrototypeSection({ run, prototype }) {
  const info = prototype?.data || {}
  const liveUrl = run.vercel_url || info.live_url
  const repoUrl = run.github_repo_url || info.repo_url
  const screens = info.screens || []
  const [page, setPage] = useState('')
  const frameUrl = liveUrl ? `${liveUrl.replace(/\/$/, '')}/${page}` : null

  return (
    <div className="space-y-6">
      <Card title={info.app_name || 'Prototype'} subtitle={info.tagline}>
        <div className="flex flex-wrap gap-3">
          {liveUrl && (
            <ExternalButton href={liveUrl} primary>
              Open live prototype
            </ExternalButton>
          )}
          {repoUrl && <ExternalButton href={repoUrl}>View code on GitHub</ExternalButton>}
          {run.clickup_url && (
            <ExternalButton href={run.clickup_url}>Tasks in ClickUp</ExternalButton>
          )}
        </div>
      </Card>

      {frameUrl && (
        <Card
          title="Live preview"
          action={
            screens.length > 0 && (
              <div className="flex flex-wrap justify-end gap-2">
                {screens.map((screen) => {
                  const target = screen.path === 'index.html' ? '' : screen.path
                  return (
                    <button
                      key={screen.path}
                      onClick={() => setPage(target)}
                      title={screen.purpose}
                      className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition ${
                        page === target
                          ? 'bg-teal-600 text-white'
                          : 'border border-slate-200 text-slate-700 hover:bg-slate-50'
                      }`}
                    >
                      {screen.name}
                    </button>
                  )
                })}
              </div>
            )
          }
        >
          <div className="overflow-hidden rounded-lg border border-slate-200">
            <div className="flex items-center gap-2 border-b border-slate-200 bg-slate-50 px-3 py-2">
              <span className="h-2.5 w-2.5 rounded-full bg-slate-300" />
              <span className="h-2.5 w-2.5 rounded-full bg-slate-300" />
              <span className="h-2.5 w-2.5 rounded-full bg-slate-300" />
              <span className="ml-2 truncate text-xs text-slate-500">{frameUrl}</span>
            </div>
            {/* No allow-same-origin: generated pages run their own scripts but
                cannot reach the dashboard. */}
            <iframe
              key={frameUrl}
              src={frameUrl}
              title="Live prototype"
              sandbox="allow-scripts allow-forms allow-popups"
              className="h-[640px] w-full bg-white"
            />
          </div>
        </Card>
      )}

      {(screens.length > 0 || info.notes?.length > 0) && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Card title="Screens" subtitle={`${screens.length} pages`}>
            <ul className="space-y-3 text-sm">
              {screens.map((screen) => (
                <li key={screen.path}>
                  <p className="font-medium text-slate-900">
                    {screen.name} <span className="font-normal text-slate-400">· {screen.path}</span>
                  </p>
                  <p className="text-slate-600">{screen.purpose}</p>
                </li>
              ))}
            </ul>
          </Card>
          <Card title="What this prototype fakes">
            <Bullets items={info.notes} />
          </Card>
        </div>
      )}
    </div>
  )
}

// ---------------------------------------------------------------- monitoring

function DeviationRow({ deviation: d }) {
  return (
    <div className={`rounded-lg border border-slate-100 p-4 ${d.resolved_at ? 'opacity-60' : ''}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="font-medium text-slate-900">{d.task_name}</p>
        <div className="flex items-center gap-2">
          <Badge>{DEVIATION_LABEL[d.kind] || d.kind}</Badge>
          {!d.resolved_at && (
            <Badge className={SEVERITY_BADGE[d.severity] || SEVERITY_BADGE.warning}>
              {d.severity}
            </Badge>
          )}
        </div>
      </div>
      <p className="mt-1 text-sm text-slate-600">{d.message}</p>
      <p className="mt-2 text-xs text-slate-400">
        Detected {formatDateTime(d.detected_at)}
        {d.resolved_at && ` · resolved ${formatDateTime(d.resolved_at)}`}
      </p>
    </div>
  )
}

// Differences the monitor found between the approved WBS and ClickUp today
// (overdue, renamed, deleted tasks...). Resolved ones are folded away.
function DeviationsSection({ run, onChecked }) {
  const [checking, setChecking] = useState(false)
  const [checkError, setCheckError] = useState(null)
  const open = run.deviations.filter((d) => !d.resolved_at)
  const resolved = run.deviations.filter((d) => d.resolved_at)

  // Run the monitor immediately instead of waiting for its next interval. The
  // response is the updated run, handed up so the page shows it at once.
  async function checkNow() {
    setChecking(true)
    setCheckError(null)
    try {
      onChecked(await checkClickUpNow(run.id))
    } catch (err) {
      setCheckError(err.message)
    } finally {
      setChecking(false)
    }
  }

  return (
    <Card
      title="Deviations from plan"
      subtitle={
        run.last_monitored_at
          ? `Last checked ${formatDateTime(run.last_monitored_at)}`
          : 'Not checked yet: the monitor checks ClickUp every few minutes'
      }
      action={
        <button
          onClick={checkNow}
          disabled={checking}
          className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500 disabled:opacity-50"
        >
          {checking ? 'Checking…' : 'Check ClickUp now'}
        </button>
      }
    >
      {(checkError || run.monitor_error) && (
        <ErrorNote>Could not reach ClickUp: {checkError || run.monitor_error}</ErrorNote>
      )}
      <div className="space-y-3">
        {open.length === 0 ? (
          <p className="text-sm text-slate-500">
            {run.last_monitored_at
              ? 'On track: no deviations from the plan.'
              : 'Nothing to report yet.'}
          </p>
        ) : (
          open.map((d) => <DeviationRow key={d.id} deviation={d} />)
        )}
        {resolved.length > 0 && (
          <details className="pt-2">
            <summary className="cursor-pointer text-sm font-medium text-slate-500">
              {resolved.length} resolved
            </summary>
            <div className="mt-3 space-y-3">
              {resolved.map((d) => (
                <DeviationRow key={d.id} deviation={d} />
              ))}
            </div>
          </details>
        )}
      </div>
    </Card>
  )
}

const PROPOSAL_BADGE = {
  PENDING: { label: 'Awaiting approval in Slack', className: 'bg-amber-50 text-amber-700' },
  APPROVED: { label: 'Approved · applied in ClickUp', className: 'bg-green-50 text-green-700' },
  FAILED: { label: 'Approved · some updates failed', className: 'bg-red-50 text-red-600' },
  REJECTED: { label: 'Not applied', className: 'bg-slate-100 text-slate-600' },
}

// One revised-schedule proposal: a table of old vs. new due dates, with reasons.
function ProposalCard({ proposal: p }) {
  const badge = PROPOSAL_BADGE[p.status] || PROPOSAL_BADGE.REJECTED
  const decided = p.decided_at
    ? ` · ${p.status === 'REJECTED' ? (p.rejection_feedback ? 'sent back' : 'dismissed') : 'approved'}${
        p.decided_by ? ` by ${p.decided_by}` : ''
      } ${formatDateTime(p.decided_at)}`
    : ''
  return (
    <div
      className={`rounded-lg border p-4 ${
        p.status === 'PENDING' ? 'border-amber-200 bg-amber-50/40' : 'border-slate-100'
      }`}
    >
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-xs text-slate-400">
          Proposed {formatDateTime(p.created_at)}
          {decided}
        </p>
        <Badge className={badge.className}>{badge.label}</Badge>
      </div>
      <p className="mt-2 text-sm text-slate-700">{p.summary}</p>
      {p.feedback && (
        <p className="mt-1 text-xs text-slate-500">Revised from feedback: “{p.feedback}”</p>
      )}
      <div className="mt-3 overflow-x-auto">
        <table className="w-full min-w-[480px] text-left text-sm">
          <thead className="text-xs uppercase tracking-wide text-slate-400">
            <tr>
              <th className="py-1.5 pr-3 font-medium">Task</th>
              <th className="py-1.5 pr-3 font-medium">Current due</th>
              <th className="py-1.5 pr-3 font-medium">New due</th>
              <th className="py-1.5 font-medium">Why</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100">
            {p.changes.map((c) => (
              <tr key={c.task_id} className="align-top">
                <td className="py-2 pr-3 font-medium text-slate-900">{c.task_name}</td>
                <td className="py-2 pr-3 tabular-nums text-slate-500">
                  {c.current_due ? formatDate(c.current_due) : '—'}
                </td>
                <td className="py-2 pr-3 tabular-nums font-semibold text-teal-700">
                  {formatDate(c.new_due)}
                </td>
                <td className="py-2 text-slate-600">{c.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {p.error && <p className="mt-2 text-xs text-red-600">{p.error}</p>}
    </div>
  )
}

// Schedule Recovery: ask the agent for new due dates, see past proposals.
// Approval happens in Slack; this section only requests and displays.
function ScheduleSection({ run, onRequested }) {
  const [asking, setAsking] = useState(false)
  const [askError, setAskError] = useState(null)
  const proposals = run.schedule_proposals || [] // newest first
  // Only one proposal may wait for approval at a time, so the button is
  // disabled while one is pending.
  const pending = proposals.find((p) => p.status === 'PENDING')
  const [latest, ...older] = proposals
  // Busy if this browser just asked, or the backend says the agent is working.
  const busy = asking || run.schedule_busy

  async function ask() {
    setAsking(true)
    setAskError(null)
    try {
      await proposeSchedule(run.id)
      onRequested()
    } catch (err) {
      setAskError(err.message)
    } finally {
      setAsking(false)
    }
  }

  return (
    <Card
      title="Revised schedule"
      subtitle="When a task slips, the Schedule Recovery agent proposes new due dates. Approve them in Slack and they are written to ClickUp."
      action={
        <button
          onClick={ask}
          disabled={busy || Boolean(pending)}
          title={pending ? 'A proposal is already waiting for approval in Slack' : undefined}
          className="rounded-lg border border-teal-600 px-4 py-2 text-sm font-semibold text-teal-700 transition hover:bg-teal-50 disabled:opacity-50"
        >
          {busy ? 'Agent is planning…' : 'Propose revised schedule'}
        </button>
      }
    >
      {(askError || run.schedule_error) && <ErrorNote>{askError || run.schedule_error}</ErrorNote>}
      <div className="space-y-3">
        {!latest ? (
          <p className="text-sm text-slate-500">
            {busy
              ? 'The Schedule Recovery agent is working out new due dates…'
              : 'No revised schedule yet. One is proposed automatically when a task becomes overdue or blocked.'}
          </p>
        ) : (
          <ProposalCard proposal={latest} />
        )}
        {older.length > 0 && (
          <details className="pt-2">
            <summary className="cursor-pointer text-sm font-medium text-slate-500">
              {older.length} earlier proposal{older.length > 1 ? 's' : ''}
            </summary>
            <div className="mt-3 space-y-3">
              {older.map((p) => (
                <ProposalCard key={p.id} proposal={p} />
              ))}
            </div>
          </details>
        )}
      </div>
    </Card>
  )
}

// ---------------------------------------------------------------- page

// Prefer whichever copy of the run saw the more recent ClickUp check.
function newest(a, b) {
  return (a.last_monitored_at || '') > (b.last_monitored_at || '') ? a : b
}

export default function ProjectOverview() {
  const { id } = useParams()
  const project = useProject(id)
  // `checked` is the run returned by "Check ClickUp now"; `polled` is the
  // regular poll. Whichever saw the later ClickUp check is shown, so a
  // poll that started before the manual check cannot overwrite its result.
  const [checked, setChecked] = useState(null)
  const polled = project.data
  const merged = checked && polled && checked.id === polled.id ? newest(checked, polled) : polled
  const location = useLocation()
  const loaded = Boolean(merged?.clickup_url)

  // Arriving from the alert bar (#monitoring): the section exists only once the
  // run has loaded, so the browser's own jump to the anchor would miss it.
  useEffect(() => {
    if (loaded && location.hash === '#monitoring') {
      document.getElementById('monitoring')?.scrollIntoView({ behavior: 'smooth' })
    }
  }, [loaded, location.hash, id])

  return (
    <ProjectGate {...project} run={merged} title="Project Overview">
      {(run) => {
        const phase = phaseInfo(run)
        const stages = [...run.stages].sort((a, b) => a.position - b.position)
        const plan = planOf(run)
        const prototype = latestArtifact(run, 'PROTOTYPE_FILES')
        const prototypeStage = stages.find((s) => s.kind === 'PROTOTYPE')

        return (
          <div>
            <PageHeader
              title={
                <span className="flex flex-wrap items-center gap-3">
                  {run.title}
                  <Badge className={`${phase.badge} text-sm`}>{phase.label}</Badge>
                </span>
              }
              subtitle={run.description}
            >
              <ProjectSwitcher currentId={run.id} />
            </PageHeader>

            {run.error && <ErrorNote>{run.error}</ErrorNote>}

            <PhasesCard run={run} stages={stages} />

            <div className="mt-6 grid grid-cols-1 gap-6 lg:grid-cols-3">
              <IntegrationsCard run={run} />
              <TeamCard team={run.team} />
              <TimelineCard run={run} />
            </div>

            <div className="mt-6">
              <QuickActions run={run} />
            </div>

            {plan && (
              <>
                <div className="mb-4 mt-10 flex flex-wrap items-center justify-between gap-3">
                  <h2 className="text-xl font-bold text-slate-900">Project Plan</h2>
                  <RequestChangesButton run={run} stage="PLAN" onRequested={project.refresh} />
                </div>
                <PlanSection
                  data={plan}
                  approved={planApproved(run)}
                  awaiting={stageAwaiting(run, 'PLAN')}
                />
              </>
            )}

            {(run.vercel_url || prototype || prototypeStage?.status === 'RUNNING') && (
              <>
                <div className="mb-4 mt-10 flex flex-wrap items-center justify-between gap-3">
                  <h2 className="text-xl font-bold text-slate-900">Low-Fidelity Prototype</h2>
                  <div className="flex flex-wrap items-start gap-3">
                    <RequestChangesButton
                      run={run}
                      stage="PROTOTYPE"
                      onRequested={project.refresh}
                    />
                    <ApproveButton run={run} stage="PROTOTYPE" onApproved={project.refresh} />
                  </div>
                </div>
                {run.vercel_url || prototype ? (
                  <PrototypeSection run={run} prototype={prototype} />
                ) : (
                  <Card>
                    <p className="text-center text-slate-500">
                      The Prototype Agent is building the pages, saving them to GitHub and
                      deploying them on Vercel…
                    </p>
                  </Card>
                )}
              </>
            )}

            {run.clickup_url && (
              <>
                <div id="monitoring" className="scroll-mt-6">
                  <SectionTitle>ClickUp Monitoring</SectionTitle>
                </div>
                <DeviationsSection run={run} onChecked={setChecked} />
                <div className="mt-6">
                  <ScheduleSection run={run} onRequested={project.refresh} />
                </div>
              </>
            )}
          </div>
        )
      }}
    </ProjectGate>
  )
}
