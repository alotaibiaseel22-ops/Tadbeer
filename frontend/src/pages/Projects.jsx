import { useState } from 'react'
import { Link } from 'react-router-dom'
import { deleteProject, listProjects, verifyProject } from '../lib/api.js'
import { usePolling } from '../hooks/usePolling.js'
import { useSlackUrl } from '../hooks/useSlackUrl.js'
import { formatDate } from '../utils/runStatus.js'
import LinkChecks from '../components/LinkChecks.jsx'
import NewProjectModal from '../components/NewProjectModal.jsx'
import { Badge, Card, EmptyState, ErrorNote, PageHeader } from '../components/ui.jsx'
import {
  ArrowRightIcon,
  ChatIcon,
  ExternalLinkIcon,
  FolderIcon,
  GitBranchIcon,
  ListIcon,
  PlusIcon,
} from '../components/icons.jsx'

// Projects page: the saved project records (projects.json on the backend).
// A project links one Slack channel to one ClickUp list and one GitHub repo;
// running /pm start in that channel creates a pipeline run for it.
// Everyone can see every project, but only the owner can edit or delete it.

// Badge colour for the project's latest run status; any other status is purple.
const STATUS_BADGE = {
  COMPLETE: 'bg-green-50 text-green-700',
  FAILED: 'bg-red-50 text-red-600',
  AWAITING_APPROVAL: 'bg-amber-50 text-amber-700',
  CANCELLED: 'bg-slate-100 text-slate-500',
}

// One "Slack / ClickUp / GitHub: <id>" line; a link when we know the URL.
function LinkRow({ icon: Icon, label, value, href }) {
  return (
    <div className="flex min-w-0 items-center gap-2 text-sm">
      <Icon className="h-4 w-4 shrink-0 text-slate-400" />
      <span className="w-20 shrink-0 text-slate-500">{label}</span>
      {href ? (
        <a
          href={href}
          target="_blank"
          rel="noreferrer"
          className="inline-flex min-w-0 items-center gap-1 truncate font-mono text-xs text-teal-700 hover:underline"
        >
          <span className="truncate">{value}</span>
          <ExternalLinkIcon className="h-3.5 w-3.5 shrink-0" />
        </a>
      ) : (
        <span className="truncate font-mono text-xs text-slate-700">{value}</span>
      )}
    </div>
  )
}

// One project: its links, its latest run, and owner-only Edit / Delete.
function ProjectCard({ project, onEdit, onChanged }) {
  const slackUrl = useSlackUrl(project.slack_channel_id)
  const [checks, setChecks] = useState(null) // link-check results, once "Check links" is pressed
  const [busy, setBusy] = useState(null) // null | 'check' | 'delete': disables buttons meanwhile
  const [error, setError] = useState(null)
  const [confirming, setConfirming] = useState(false) // showing the "Delete this project?" bar

  // Ask the backend to re-check Slack, ClickUp and GitHub access for this project.
  async function check() {
    setBusy('check')
    setError(null)
    try {
      setChecks((await verifyProject(project.id)).checks)
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(null)
    }
  }

  async function remove() {
    setBusy('delete')
    setError(null)
    try {
      await deleteProject(project.id)
      onChanged() // reload the list; this card disappears, so busy is not reset
    } catch (err) {
      setError(err.message)
      setBusy(null)
    }
  }

  // ClickUp's web URL needs the workspace id, which only the link check returns.
  const clickupUrl = checks?.find((c) => c.service === 'clickup')?.url

  return (
    <Card className="flex flex-col">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h2 className="truncate text-lg font-semibold text-slate-900">{project.name}</h2>
          <p className="text-xs text-slate-400">
            {project.is_owner ? 'Yours' : `Owned by ${project.owner_name || 'a deleted account'}`} ·
            created {formatDate(project.created_at)}
          </p>
        </div>
        {project.latest_run_status && (
          <Badge className={STATUS_BADGE[project.latest_run_status] || 'bg-purple-50 text-purple-700'}>
            {project.latest_run_status.replace('_', ' ').toLowerCase()}
          </Badge>
        )}
      </div>
      {project.description && <p className="mt-2 text-sm text-slate-600">{project.description}</p>}

      <div className="mt-4 space-y-2">
        <LinkRow icon={ChatIcon} label="Slack" value={project.slack_channel_id} href={slackUrl} />
        <LinkRow
          icon={ListIcon}
          label="ClickUp"
          value={project.clickup_list_id}
          href={clickupUrl}
        />
        <LinkRow
          icon={GitBranchIcon}
          label="GitHub"
          value={project.github_repo}
          href={project.github_url}
        />
      </div>

      {error && (
        <div className="mt-4">
          <ErrorNote>{error}</ErrorNote>
        </div>
      )}
      {checks && (
        <div className="mt-4 rounded-lg bg-slate-50 p-4">
          <LinkChecks checks={checks} />
        </div>
      )}

      <div className="mt-auto flex flex-wrap items-center gap-2 border-t border-slate-100 pt-4">
        {project.latest_run_id ? (
          <Link
            to={`/projects/${project.latest_run_id}`}
            className="inline-flex items-center gap-1 rounded-lg bg-teal-600 px-3 py-1.5 text-sm font-semibold text-white transition hover:bg-teal-500"
          >
            Open latest run <ArrowRightIcon className="h-4 w-4" />
          </Link>
        ) : (
          <span className="text-sm text-slate-500">
            No runs yet: run <span className="font-mono text-xs">/pm start</span> in its channel
          </span>
        )}
        <div className="ml-auto flex gap-2">
          <button
            onClick={check}
            disabled={busy !== null}
            className="rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
          >
            {busy === 'check' ? 'Checking…' : 'Check links'}
          </button>
          {project.is_owner && !confirming && (
            <>
              <button
                onClick={() => onEdit(project)}
                className="rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
              >
                Edit
              </button>
              <button
                onClick={() => setConfirming(true)}
                className="rounded-lg border border-red-200 px-3 py-1.5 text-sm font-semibold text-red-600 transition hover:bg-red-50"
              >
                Delete
              </button>
            </>
          )}
        </div>
      </div>
      {confirming && (
        <div className="mt-3 flex flex-wrap items-center gap-2 rounded-lg bg-red-50 p-3 text-sm text-red-700">
          <span className="mr-auto">
            Delete this project? Its ClickUp tasks and GitHub commits stay where they are.
          </span>
          <button
            onClick={remove}
            disabled={busy !== null}
            className="rounded-lg bg-red-600 px-3 py-1.5 font-semibold text-white hover:bg-red-500 disabled:opacity-50"
          >
            {busy === 'delete' ? 'Deleting…' : 'Delete'}
          </button>
          <button
            onClick={() => setConfirming(false)}
            className="rounded-lg border border-red-200 bg-white px-3 py-1.5 font-semibold text-red-700"
          >
            Keep it
          </button>
        </div>
      )}
    </Card>
  )
}

export default function Projects() {
  // Slow poll (15 s): projects change rarely, but teammates may add one.
  const { data, error, loading, refresh } = usePolling(listProjects, 15000)
  const [editing, setEditing] = useState(null) // null | 'new' | project

  return (
    <div>
      <PageHeader
        title="Projects"
        subtitle="Each project links one Slack channel, one ClickUp list and one GitHub repository. Run /pm start in its channel to start the agent."
      >
        <button
          onClick={() => setEditing('new')}
          className="flex items-center gap-2 rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500"
        >
          <PlusIcon className="h-4 w-4" />
          New project
        </button>
      </PageHeader>

      {error && <ErrorNote>{error.message}</ErrorNote>}

      {!loading && data?.length === 0 ? (
        <EmptyState icon={FolderIcon} title="No projects yet">
          Create one to link a Slack channel, a ClickUp list and a GitHub repository.
        </EmptyState>
      ) : (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          {(data || []).map((project) => (
            <ProjectCard
              key={project.id}
              project={project}
              onEdit={setEditing}
              onChanged={refresh}
            />
          ))}
        </div>
      )}

      {/* The same modal creates (project=null) or edits an existing project. */}
      {editing && (
        <NewProjectModal
          project={editing === 'new' ? null : editing}
          onClose={() => setEditing(null)}
          onSaved={refresh}
        />
      )}
    </div>
  )
}
