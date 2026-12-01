import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'
import { listRuns } from '../lib/api.js'

// Switch the current page to another project, keeping the same section.
export default function ProjectSwitcher({ currentId, section = '' }) {
  const [runs, setRuns] = useState([])
  const navigate = useNavigate()

  useEffect(() => {
    listRuns()
      .then(setRuns)
      .catch(() => setRuns([]))
  }, [currentId])

  if (runs.length < 2) return null
  return (
    <select
      value={currentId}
      onChange={(event) =>
        navigate(`/projects/${event.target.value}${section ? `/${section}` : ''}`)
      }
      className="rounded-lg border border-slate-200 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 shadow-sm focus:border-teal-500 focus:outline-none"
      aria-label="Switch project"
    >
      {runs.map((run) => (
        <option key={run.id} value={run.id}>
          {run.title}
        </option>
      ))}
    </select>
  )
}
