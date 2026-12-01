import { useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { useAuth } from '../context/AuthContext.jsx'
import { changePassword, listRuns } from '../lib/api.js'
import { usePolling } from '../hooks/usePolling.js'
import { Card, ErrorNote, PageHeader, initials } from '../components/ui.jsx'
import {
  BriefcaseIcon,
  BuildingIcon,
  LogoutIcon,
  MailIcon,
  MapPinIcon,
  PencilIcon,
  PhoneIcon,
  UserIcon,
} from '../components/icons.jsx'

// Profile page: edit your own details and change your password. Saved to the
// backend (users.json), so they follow the account to any browser.

// The editable profile fields; keys match the backend's ProfileIn model.
const FIELDS = [
  { key: 'full_name', label: 'Full Name', icon: UserIcon, type: 'text' },
  { key: 'email', label: 'Email', icon: MailIcon, type: 'email' },
  { key: 'phone', label: 'Phone', icon: PhoneIcon, type: 'tel' },
  { key: 'location', label: 'Location', icon: MapPinIcon, type: 'text' },
  { key: 'department', label: 'Department', icon: BuildingIcon, type: 'text' },
  { key: 'role', label: 'Role', icon: BriefcaseIcon, type: 'text' },
]

// Shared Tailwind class strings for inputs and buttons on this page.
const INPUT =
  'mt-1 w-full rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-900 focus:border-teal-500 focus:outline-none focus:ring-2 focus:ring-teal-500/20'
const PRIMARY =
  'rounded-lg bg-teal-600 px-4 py-2 text-sm font-semibold text-white transition hover:bg-teal-500 disabled:opacity-50'
const SECONDARY =
  'rounded-lg border border-slate-200 px-4 py-2 text-sm font-semibold text-slate-700 transition hover:bg-slate-50'

function PersonalInfo({ user, onSave }) {
  const profile = user.profile || {}
  const [editing, setEditing] = useState(false)
  const [draft, setDraft] = useState(profile)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState(null)

  function startEditing() {
    setDraft({ ...profile, full_name: profile.full_name || user.username })
    setError(null)
    setEditing(true)
  }

  async function save(event) {
    event.preventDefault()
    setSaving(true)
    setError(null)
    try {
      const changes = Object.fromEntries(FIELDS.map(({ key }) => [key, draft[key] || '']))
      await onSave(changes)
      setEditing(false)
    } catch (err) {
      setError(err.message)
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card
      title="Personal Information"
      subtitle="Saved to your account, so it is the same on every device"
      action={
        !editing && (
          <button
            onClick={startEditing}
            disabled={!user.profile}
            className="flex items-center gap-1.5 rounded-lg border border-slate-200 px-3 py-1.5 text-sm font-semibold text-slate-700 transition hover:bg-slate-50 disabled:opacity-50"
          >
            <PencilIcon className="h-4 w-4" />
            Edit
          </button>
        )
      }
    >
      <div className="flex items-center gap-5 border-b border-slate-100 pb-6">
        <div className="flex h-20 w-20 shrink-0 items-center justify-center rounded-full bg-teal-600 text-2xl font-semibold text-white">
          {initials(user.fullName)}
        </div>
        <div className="min-w-0">
          <p className="text-xl font-semibold text-slate-900">{user.fullName}</p>
          <p className="text-slate-500">{user.role}</p>
          <p className="mt-1 text-xs text-slate-400">Signed in as {user.username}</p>
        </div>
      </div>

      {editing ? (
        <form onSubmit={save} className="mt-6">
          {error && <ErrorNote>{error}</ErrorNote>}
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            {FIELDS.map(({ key, label, type }) => (
              <label key={key} className="block">
                <span className="text-sm font-medium text-slate-700">{label}</span>
                <input
                  id={`profile-${key}`}
                  type={type}
                  value={draft[key] || ''}
                  onChange={(event) => setDraft({ ...draft, [key]: event.target.value })}
                  className={INPUT}
                />
              </label>
            ))}
          </div>
          <div className="mt-6 flex gap-3">
            <button type="submit" disabled={saving} className={PRIMARY}>
              {saving ? 'Saving…' : 'Save changes'}
            </button>
            <button type="button" onClick={() => setEditing(false)} className={SECONDARY}>
              Cancel
            </button>
          </div>
        </form>
      ) : (
        <dl className="mt-6 grid grid-cols-1 gap-x-8 gap-y-5 sm:grid-cols-2">
          {FIELDS.filter((f) => f.key !== 'role').map(({ key, label, icon: Icon }) => (
            <div key={key}>
              <dt className="flex items-center gap-2 text-sm text-slate-500">
                <Icon className="h-4 w-4" />
                {label}
              </dt>
              <dd className="mt-1 font-medium text-slate-900">
                {key === 'full_name'
                  ? user.fullName
                  : profile[key] || <span className="font-normal text-slate-400">Not set</span>}
              </dd>
            </div>
          ))}
        </dl>
      )}
    </Card>
  )
}

function PasswordCard() {
  const [current, setCurrent] = useState('')
  const [next, setNext] = useState('')
  const [confirm, setConfirm] = useState('')
  const [saving, setSaving] = useState(false)
  const [message, setMessage] = useState(null)

  async function submit(event) {
    event.preventDefault()
    if (next !== confirm) {
      setMessage({ ok: false, text: 'The new passwords do not match.' })
      return
    }
    setSaving(true)
    setMessage(null)
    try {
      await changePassword(current, next)
      setCurrent('')
      setNext('')
      setConfirm('')
      setMessage({ ok: true, text: 'Password changed.' })
    } catch (err) {
      setMessage({ ok: false, text: err.message })
    } finally {
      setSaving(false)
    }
  }

  return (
    <Card title="Change Password">
      <form onSubmit={submit} className="space-y-3">
        {[
          ['password-current', 'Current password', current, setCurrent],
          ['password-new', 'New password (at least 8 characters)', next, setNext],
          ['password-confirm', 'Confirm new password', confirm, setConfirm],
        ].map(([id, label, value, setValue]) => (
          <label key={id} className="block">
            <span className="text-sm font-medium text-slate-700">{label}</span>
            <input
              id={id}
              type="password"
              required
              value={value}
              onChange={(event) => setValue(event.target.value)}
              className={INPUT}
            />
          </label>
        ))}
        {message && (
          <p className={`text-sm ${message.ok ? 'text-green-700' : 'text-red-600'}`}>
            {message.text}
          </p>
        )}
        <button type="submit" disabled={saving} className={`${PRIMARY} w-full`}>
          {saving ? 'Changing…' : 'Change password'}
        </button>
      </form>
    </Card>
  )
}

export default function Profile() {
  const { user, logout, saveProfile } = useAuth()
  const navigate = useNavigate()
  const { data: runs } = usePolling(listRuns, 10000)
  const list = runs || []

  const stats = [
    ['Pipeline Runs', list.length],
    ['Requirements Extracted', list.reduce((sum, r) => sum + r.requirement_count, 0)],
    ['Diagrams Generated', list.reduce((sum, r) => sum + r.diagram_count, 0)],
    ['Outputs Approved', list.reduce((sum, r) => sum + r.approved_count, 0)],
    ['Prototypes Deployed', list.filter((r) => r.vercel_url).length],
  ]

  return (
    <div>
      <PageHeader title="Profile" subtitle="Manage your account settings and preferences" />
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-3">
        <div className="xl:col-span-2">
          <PersonalInfo
            key={`${user.username}-${Boolean(user.profile)}`}
            user={user}
            onSave={saveProfile}
          />
        </div>
        <div className="space-y-6">
          <PasswordCard />
          <Card title="Account Stats">
            <dl className="divide-y divide-slate-100">
              {stats.map(([label, value]) => (
                <div key={label} className="flex items-center justify-between py-3 text-sm">
                  <dt className="text-slate-500">{label}</dt>
                  <dd className="text-lg font-semibold text-slate-900">{value}</dd>
                </div>
              ))}
            </dl>
            <p className="mt-2 text-xs text-slate-400">
              Counts the pipeline runs held by the backend since it last started.
            </p>
          </Card>
          <Card title="Session">
            <button
              onClick={() => {
                logout()
                navigate('/login')
              }}
              className="flex w-full items-center justify-center gap-2 rounded-lg border border-slate-200 px-4 py-2.5 text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
            >
              <LogoutIcon className="h-4 w-4" />
              Log Out
            </button>
          </Card>
        </div>
      </div>
    </div>
  )
}
