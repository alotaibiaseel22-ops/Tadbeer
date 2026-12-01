import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { CheckCircleIcon, FolderIcon, XIcon } from './icons.jsx'
import { ErrorNote } from './ui.jsx'
import LinkChecks from './LinkChecks.jsx'
import { createProject, updateProject } from '../lib/api.js'

// Create or edit a project: one Slack channel, one ClickUp list, one GitHub
// repository. IDs and links are both accepted; the backend extracts the ID.
const FIELDS = [
  {
    key: 'slack_channel_id',
    label: 'Slack channel',
    placeholder: 'C0123ABCD45 or the channel link',
    help: 'In Slack, open the channel, click its name, and copy the Channel ID at the bottom.',
  },
  {
    key: 'clickup_list_id',
    label: 'ClickUp list',
    placeholder: '901234567 or the list link',
    help: 'Open the list in ClickUp and copy the address from the browser.',
  },
  {
    key: 'github_repo',
    label: 'GitHub repository',
    placeholder: 'owner/name or the repository link',
    help: 'The prototype is committed to a prototype/ folder; other files are left alone.',
  },
]

const INPUT =
  'mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900 focus:border-teal-500 focus:outline-none focus:ring-2 focus:ring-teal-500/20'

function Code({ children }) {
  return (
    <span className="rounded bg-slate-100 px-1.5 py-0.5 font-mono text-xs text-teal-700">
      {children}
    </span>
  )
}

export default function NewProjectModal({ project, onClose, onSaved }) {
  const editing = Boolean(project)
  const navigate = useNavigate()
  const [form, setForm] = useState({
    name: project?.name || '',
    description: project?.description || '',
    slack_channel_id: project?.slack_channel_id || '',
    clickup_list_id: project?.clickup_list_id || '',
    github_repo: project?.github_repo || '',
  })
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)
  const [saved, setSaved] = useState(null)

  useEffect(() => {
    const onKey = (event) => event.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  async function submit(event) {
    event.preventDefault()
    setSaving(true)
    setError(null)
    try {
      const result = editing ? await updateProject(project.id, form) : await createProject(form)
      setSaved(result)
      onSaved?.(result)
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-slate-900/50 p-4"
      onClick={onClose}
    >
      <div
        className="my-auto w-full max-w-lg rounded-xl bg-white p-6 shadow-xl"
        onClick={(event) => event.stopPropagation()}
        role="dialog"
        aria-modal="true"
        aria-labelledby="project-form-title"
      >
        <div className="flex items-start justify-between gap-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-teal-50 text-teal-600">
              {saved ? <CheckCircleIcon className="h-5 w-5" /> : <FolderIcon className="h-5 w-5" />}
            </div>
            <div>
              <h2 id="project-form-title" className="text-lg font-semibold text-slate-900">
                {saved ? `${saved.name} saved` : editing ? 'Edit project' : 'New project'}
              </h2>
              <p className="text-sm text-slate-500">
                {saved
                  ? 'Here is what the backend found at each link'
                  : 'Link one Slack channel, one ClickUp list and one GitHub repository'}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="rounded-lg p-1 text-slate-400 hover:bg-slate-100 hover:text-slate-600"
            aria-label="Close"
          >
            <XIcon className="h-5 w-5" />
          </button>
        </div>

        {saved ? (
          <div className="mt-6 space-y-5">
            <LinkChecks checks={saved.checks} />
            {!editing && (
              <div className="rounded-lg bg-slate-50 p-4 text-sm text-slate-600">
                <p className="font-medium text-slate-900">Next: start the agent</p>
                <p className="mt-1">
                  Discuss what you want built in the project's Slack channel, then run{' '}
                  <Code>/pm start</Code> there. The work breakdown goes to the ClickUp list and the
                  prototype to the repository.
                </p>
              </div>
            )}
            <div className="flex justify-end gap-3">
              <button
                onClick={() => {
                  onClose()
                  navigate('/projects')
                }}
                className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500"
              >
                Done
              </button>
            </div>
          </div>
        ) : (
          <form onSubmit={submit} className="mt-6 space-y-4">
            {error && <ErrorNote>{error}</ErrorNote>}
            <label className="block">
              <span className="text-sm font-medium text-slate-700">Project name</span>
              <input
                id="project-name"
                required
                maxLength={80}
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                placeholder="Clinic booking app"
                className={INPUT}
              />
            </label>
            <label className="block">
              <span className="text-sm font-medium text-slate-700">
                Description <span className="font-normal text-slate-400">(optional)</span>
              </span>
              <textarea
                id="project-description"
                rows={2}
                maxLength={1000}
                value={form.description}
                onChange={(e) => setForm({ ...form, description: e.target.value })}
                className={INPUT}
              />
            </label>
            {FIELDS.map(({ key, label, placeholder, help }) => (
              <label key={key} className="block">
                <span className="text-sm font-medium text-slate-700">{label}</span>
                <input
                  id={`project-${key}`}
                  required
                  value={form[key]}
                  onChange={(e) => setForm({ ...form, [key]: e.target.value })}
                  placeholder={placeholder}
                  className={INPUT}
                />
                <span className="mt-1 block text-xs text-slate-400">{help}</span>
              </label>
            ))}
            <div className="flex justify-end gap-3 pt-2">
              <button
                type="button"
                onClick={onClose}
                className="rounded-lg border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
              >
                Cancel
              </button>
              <button
                type="submit"
                disabled={saving}
                className="rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500 disabled:opacity-50"
              >
                {saving ? 'Saving and checking links…' : editing ? 'Save changes' : 'Create project'}
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}
