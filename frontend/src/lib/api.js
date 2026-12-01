const TOKEN_KEY = 'tadbeer_token'
const USER_KEY = 'tadbeer_username'

export function getStoredSession() {
  const token = localStorage.getItem(TOKEN_KEY)
  const username = localStorage.getItem(USER_KEY)
  return token && username ? { token, username } : null
}

export function storeSession({ token, username }) {
  localStorage.setItem(TOKEN_KEY, token)
  localStorage.setItem(USER_KEY, username)
}

export function clearSession() {
  localStorage.removeItem(TOKEN_KEY)
  localStorage.removeItem(USER_KEY)
}

export class ApiError extends Error {
  constructor(status, message) {
    super(message)
    this.status = status
  }
}

let onUnauthorized = () => {}

export function setUnauthorizedHandler(handler) {
  onUnauthorized = handler
}

async function request(path, options = {}) {
  const session = getStoredSession()
  const headers = { 'Content-Type': 'application/json', ...options.headers }
  if (session) headers.Authorization = `Bearer ${session.token}`

  let response
  try {
    response = await fetch(path, { ...options, headers })
  } catch {
    throw new ApiError(0, 'Cannot reach the Tadbeer backend. Is it running on port 8000?')
  }

  if (!response.ok) {
    let detail = `Request failed (${response.status})`
    try {
      const body = await response.json()
      if (typeof body.detail === 'string') detail = body.detail
    } catch {
      // keep the generic message
    }
    if (response.status === 401 && path !== '/api/auth/login') onUnauthorized()
    throw new ApiError(response.status, detail)
  }

  if (response.status === 204) return null
  return response.json()
}

export function login(username, password) {
  return request('/api/auth/login', {
    method: 'POST',
    body: JSON.stringify({ username, password }),
  })
}

export function register(details) {
  return request('/api/auth/register', { method: 'POST', body: JSON.stringify(details) })
}

export function getAuthConfig() {
  return request('/api/auth/config')
}

// ---------------------------------------------------------------- account

export function getMe() {
  return request('/api/auth/me')
}

export function updateMe(profile) {
  return request('/api/auth/me', { method: 'PATCH', body: JSON.stringify(profile) })
}

export function changePassword(currentPassword, newPassword) {
  return request('/api/auth/me/password', {
    method: 'POST',
    body: JSON.stringify({ current_password: currentPassword, new_password: newPassword }),
  })
}

// ---------------------------------------------------------------- projects

export function listProjects() {
  return request('/api/projects')
}

export function createProject(project) {
  return request('/api/projects', { method: 'POST', body: JSON.stringify(project) })
}

export function updateProject(id, changes) {
  return request(`/api/projects/${id}`, { method: 'PATCH', body: JSON.stringify(changes) })
}

export function verifyProject(id) {
  return request(`/api/projects/${id}/verify`, { method: 'POST' })
}

export function deleteProject(id) {
  return request(`/api/projects/${id}`, { method: 'DELETE' })
}

// ---------------------------------------------------------------- runs

export function listRuns(projectId) {
  return request(projectId ? `/api/runs?project_id=${projectId}` : '/api/runs')
}

export function getRun(id) {
  return request(`/api/runs/${id}`)
}

export function getWbs(id) {
  return request(`/api/runs/${id}/wbs`)
}

export function getRunActivity(id) {
  return request(`/api/runs/${id}/activity`)
}

export function getRecentActivity(limit = 6) {
  return request(`/api/activity?limit=${limit}`)
}

export function getIntegrations() {
  return request('/api/integrations')
}

// Redo `stage` (and every stage after it) with the reviewer's feedback.
// Approve an output waiting on the dashboard; the next stage starts at once.
// The project plan is the exception: it is approved in Slack.
export function approveStage(id, stage) {
  return request(`/api/runs/${id}/approve`, {
    method: 'POST',
    body: JSON.stringify({ stage }),
  })
}

export function requestChanges(id, stage, feedback) {
  return request(`/api/runs/${id}/rerun`, {
    method: 'POST',
    body: JSON.stringify({ stage, feedback }),
  })
}

// Open overdue / at-risk / blocked tasks across every project, most urgent first.
export function getAlerts() {
  return request('/api/alerts')
}

export function checkClickUpNow(id) {
  return request(`/api/runs/${id}/monitor`, { method: 'POST' })
}

// Ask the Schedule Recovery agent for new due dates; they are approved in Slack.
export function proposeSchedule(id) {
  return request(`/api/runs/${id}/schedule`, { method: 'POST' })
}
