import { Link } from 'react-router-dom'
import { FolderIcon } from './icons.jsx'
import { EmptyState, PageHeader } from './ui.jsx'

// Loading and not-found states shared by every project page.
export default function ProjectGate({ loading, error, run, title, children }) {
  if (loading && !run) return <p className="text-slate-500">Loading…</p>
  if (!run) {
    return (
      <div>
        <PageHeader title={title} />
        <EmptyState icon={FolderIcon} title="Project not found">
          {error?.status === 404
            ? 'This project no longer exists: projects are cleared when the backend restarts. '
            : `${error?.message || ''} `}
          <Link to="/dashboard" className="font-medium text-teal-600 hover:text-teal-500">
            Back to Dashboard
          </Link>
        </EmptyState>
      </div>
    )
  }
  return children(run)
}
