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

export function AuthProvider({ children }) {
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

export function useAuth() {
  return useContext(AuthContext)
}
