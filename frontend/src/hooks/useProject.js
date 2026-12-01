import { useEffect } from 'react'
import { getRun } from '../lib/api.js'
import { setCurrentProject } from '../lib/preferences.js'
import { usePolling } from './usePolling.js'

// Statuses after which a run never changes again by itself.
const TERMINAL = new Set(['COMPLETE', 'FAILED', 'CANCELLED'])

// One project (a pipeline run, by run id), refreshed while its pipeline is
// moving, and while a published project is still being monitored in ClickUp.
// Opening it makes it the current project, which the sidebar links follow.
export function useProject(id, intervalMs = 2500) {
  const result = usePolling(
    () => getRun(id),
    intervalMs,
    // Keep polling while the run is active, or once it has a ClickUp board,
    // because the monitor can still add deviations after the run finishes.
    (run) => !TERMINAL.has(run.status) || Boolean(run.clickup_url),
  )
  useEffect(() => {
    if (result.data?.id) setCurrentProject(result.data.id)
  }, [result.data?.id])
  return result
}
