import { useEffect } from 'react'
import { getRun } from '../lib/api.js'
import { setCurrentProject } from '../lib/preferences.js'
import { usePolling } from './usePolling.js'

const TERMINAL = new Set(['COMPLETE', 'FAILED', 'CANCELLED'])

// One project, refreshed while its pipeline is moving (and while a published
// project is still being monitored). Opening it makes it the current project.
export function useProject(id, intervalMs = 2500) {
  const result = usePolling(
    () => getRun(id),
    intervalMs,
    (run) => !TERMINAL.has(run.status) || Boolean(run.clickup_url),
  )
  useEffect(() => {
    if (result.data?.id) setCurrentProject(result.data.id)
  }, [result.data?.id])
  return result
}
