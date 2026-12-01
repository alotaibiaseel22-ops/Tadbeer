import { Navigate } from 'react-router-dom'
import { listRuns } from '../lib/api.js'
import { getCurrentProject } from '../lib/preferences.js'
import { usePolling } from '../hooks/usePolling.js'
import { FolderIcon } from '../components/icons.jsx'
import { EmptyState, PageHeader } from '../components/ui.jsx'

// The sidebar's project links land here and continue to the same section of
// the current project: the one last opened, else the newest.
export default function ProjectOverviewIndex({ section = '', title = 'Project Overview' }) {
  const { data: runs, error, loading } = usePolling(listRuns, 4000, (result) => result.length === 0)

  if (runs && runs.length > 0) {
    const stored = getCurrentProject()
    const id = runs.some((run) => run.id === stored) ? stored : runs[0].id
    return <Navigate to={`/projects/${id}${section ? `/${section}` : ''}`} replace />
  }

  return (
    <div>
      <PageHeader title={title} />
      <EmptyState icon={FolderIcon} title={error ? 'Cannot load projects' : 'No projects yet'}>
        {error
          ? error.message
          : loading
            ? 'Loading…'
            : 'Use “New Project” to see how to start one from Slack.'}
      </EmptyState>
    </div>
  )
}
