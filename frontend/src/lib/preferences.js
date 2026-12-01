// Per-browser preferences. Nothing here is sent to the backend; the account
// and its profile live there (users.json). Every read and write tolerates
// blocked storage.

const PROJECT_KEY = 'tadbeer_project'

function read(key) {
  try {
    return localStorage.getItem(key)
  } catch {
    return null
  }
}

function write(key, value) {
  try {
    localStorage.setItem(key, value)
  } catch {
    // storage unavailable: the preference just won't persist
  }
}

// The project the Requirements, Diagrams and Timeline links open.
export function getCurrentProject() {
  return read(PROJECT_KEY)
}

export function setCurrentProject(id) {
  if (id) write(PROJECT_KEY, id)
}
