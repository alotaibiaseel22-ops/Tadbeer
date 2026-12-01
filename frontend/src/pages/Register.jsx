import { useEffect, useState } from 'react'
import { Link, Navigate, useNavigate } from 'react-router-dom'
import FormField from '../components/FormField.jsx'
import { LockIcon, MailIcon, UserIcon } from '../components/icons.jsx'
import { useAuth } from '../context/AuthContext.jsx'
import { getAuthConfig } from '../lib/api.js'

/**
 * Sign-up page. Asks the backend whether registration is allowed
 * (ALLOW_REGISTRATION) and shows a notice instead of the form if not.
 * A new account is signed in straight away and sent to /projects.
 */
export default function Register() {
  const [form, setForm] = useState({ full_name: '', email: '', username: '', password: '' })
  const [confirm, setConfirm] = useState('')
  const [error, setError] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [allowed, setAllowed] = useState(true)
  const { user, register } = useAuth()
  const navigate = useNavigate()

  // Runs once on mount ([] = no dependencies). If the check fails we keep
  // showing the form; the backend still refuses sign-up when it is off.
  useEffect(() => {
    getAuthConfig()
      .then((config) => setAllowed(config.allow_registration))
      .catch(() => {})
  }, [])

  if (user) return <Navigate to="/dashboard" replace />

  // set('email') returns an onChange handler that updates just that field.
  const set = (key) => (event) => setForm({ ...form, [key]: event.target.value })

  async function handleSubmit(event) {
    event.preventDefault()
    setError('')
    // Checked here only; the backend never sees the confirmation field.
    if (form.password !== confirm) {
      setError('The two passwords do not match.')
      return
    }
    setSubmitting(true)
    try {
      await register({ ...form, username: form.username.trim() })
      navigate('/projects')
    } catch (err) {
      setError(err.message)
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <div className="flex min-h-screen items-center justify-center bg-slate-950 px-4 py-10">
      <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900 p-8 shadow-2xl">
        <h1 className="text-3xl font-bold text-white">Create an account</h1>
        <p className="mt-2 text-slate-400">Sign up to create and manage projects</p>

        {!allowed ? (
          <p className="mt-8 rounded-lg border border-amber-900 bg-amber-950/40 px-3 py-3 text-sm text-amber-200">
            Sign-up is turned off on this dashboard. Ask an administrator to create an account for
            you.
          </p>
        ) : (
          <form className="mt-8 space-y-5" onSubmit={handleSubmit}>
            <FormField
              label="Full name"
              icon={UserIcon}
              name="full_name"
              placeholder="Your name"
              value={form.full_name}
              onChange={set('full_name')}
              required={false}
            />
            <FormField
              label="Email"
              icon={MailIcon}
              type="email"
              name="email"
              placeholder="you@example.com"
              value={form.email}
              onChange={set('email')}
              required={false}
            />
            <FormField
              label="Username"
              icon={UserIcon}
              name="username"
              placeholder="3–32 letters, digits, . _ -"
              value={form.username}
              onChange={set('username')}
            />
            <FormField
              label="Password"
              icon={LockIcon}
              type="password"
              name="password"
              placeholder="At least 8 characters"
              value={form.password}
              onChange={set('password')}
            />
            <FormField
              label="Confirm password"
              icon={LockIcon}
              type="password"
              name="confirm"
              placeholder="Type it again"
              value={confirm}
              onChange={(e) => setConfirm(e.target.value)}
            />

            {error && (
              <p className="rounded-lg border border-red-900 bg-red-950/50 px-3 py-2 text-sm text-red-300">
                {error}
              </p>
            )}

            <button
              type="submit"
              disabled={submitting}
              className="w-full rounded-lg bg-teal-500 py-3 font-semibold text-white transition hover:bg-teal-400 disabled:opacity-60"
            >
              {submitting ? 'Creating account…' : 'Create account'}
            </button>
          </form>
        )}

        <p className="mt-6 text-center text-sm text-slate-400">
          Already have an account?{' '}
          <Link to="/login" className="font-semibold text-teal-400 hover:text-teal-300">
            Sign in
          </Link>
        </p>
      </div>
    </div>
  )
}
