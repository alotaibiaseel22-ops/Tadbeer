import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import * as api from '../lib/api.js'

const AuthContext = createContext(null)

// The account lives on the backend (users.json): the profile is fetched after
// sign-in, so it is the same in every browser.
function toUser(session, profile) {
  if (!session) return null
  return {
    username: session.username,
    fullName: profile?.full_name || session.username,
    role: profile?.role || 'Project Manager',
    profile: profile || null,
  }
}

/**
 * Holds who is signed in and exposes login / register / logout / saveProfile.
 *
 * `session` (token + username) is kept in localStorage so a page refresh stays
 * signed in; `profile` is the full account details fetched from /api/auth/me.
 */
export function AuthProvider({ children }) {
  // Lazy initial state: read localStorage once on first render, not every render.
  const [session, setSession] = useState(() => api.getStoredSession())
  const [profile, setProfile] = useState(null)

  const logout = useCallback(() => {
    api.clearSession()
    setSession(null)
    setProfile(null)
  }, [])

  function signedIn(result) {
    api.storeSession(result)
    setSession({ token: result.token, username: result.username })
    setProfile(result.user)
  }

  async function login(username, password) {
    signedIn(await api.login(username, password))
  }

  async function register(details) {
    signedIn(await api.register(details))
  }

  async function saveProfile(changes) {
    const updated = await api.updateMe(changes)
    setProfile(updated)
    return updated
  }

  // Any API call answered 401 (token expired or account deleted) signs the
  // user out, which makes ProtectedRoute send them back to /login.
  useEffect(() => {
    api.setUnauthorizedHandler(logout)
  }, [logout])

  // A stored session from an earlier visit: load its profile.
  useEffect(() => {
    if (!session || profile) return
    api
      .getMe()
      .then(setProfile)
      .catch(() => {}) // a 401 signs out through the handler; anything else keeps the session
  }, [session, profile])

  return (
    <AuthContext.Provider
      value={{ user: toUser(session, profile), login, register, logout, saveProfile }}
    >
      {children}
    </AuthContext.Provider>
  )
}

/** Access the auth state from any component: `const { user, logout } = useAuth()`. */
export function useAuth() {
  return useContext(AuthContext)
}
