import { useState } from 'react'
import { NavLink, useLocation } from 'react-router-dom'
import {
  CalendarIcon,
  DocumentIcon,
  FolderIcon,
  GitBranchIcon,
  GridIcon,
  LayersIcon,
  ListIcon,
  PlusIcon,
  SettingsIcon,
} from './icons.jsx'
import NewProjectModal from './NewProjectModal.jsx'
import { initials } from './ui.jsx'
import { useAuth } from '../context/AuthContext.jsx'

// Project pages live under /projects/:id/<section>; the sidebar links open the
// same section of whichever project is current.
const navItems = [
  { label: 'Dashboard', to: '/dashboard', icon: GridIcon, match: /^\/dashboard/ },
  { label: 'Projects', to: '/projects', icon: LayersIcon, match: /^\/projects\/?$/ },
  {
    label: 'Project Overview',
    to: '/project-overview',
    icon: FolderIcon,
    match: /^\/(project-overview|projects\/[^/]+\/?$)/,
  },
  {
    label: 'Requirements',
    to: '/requirements',
    icon: DocumentIcon,
    match: /^\/(requirements|projects\/[^/]+\/requirements)/,
  },
  {
    label: 'Work Breakdown',
    to: '/wbs',
    icon: ListIcon,
    match: /^\/(wbs|projects\/[^/]+\/wbs)/,
  },
  {
    label: 'Diagrams',
    to: '/diagrams',
    icon: GitBranchIcon,
    match: /^\/(diagrams|projects\/[^/]+\/diagrams)/,
  },
  {
    label: 'Timeline',
    to: '/timeline',
    icon: CalendarIcon,
    match: /^\/(timeline|projects\/[^/]+\/timeline)/,
  },
]

function itemClass(active) {
  return `flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition ${
    active ? 'bg-slate-800 text-white' : 'text-slate-400 hover:bg-slate-800/60 hover:text-white'
  }`
}

export default function Sidebar({ alertCount = 0 }) {
  const { user } = useAuth()
  const { pathname } = useLocation()
  const [showNew, setShowNew] = useState(false)

  return (
    <aside className="sticky top-0 flex h-screen w-64 shrink-0 flex-col bg-slate-900">
      <div className="flex items-center gap-3 border-b border-slate-800 px-5 py-5">
        <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-teal-600 font-bold text-white">
          T
        </div>
        <div>
          <p className="font-semibold text-white">Tadbeer</p>
          <p className="text-xs text-slate-400">AI-Powered SDLC</p>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-3 py-5">
        <button
          onClick={() => setShowNew(true)}
          className="mb-5 flex w-full items-center justify-center gap-2 rounded-lg bg-teal-600 px-4 py-2.5 text-sm font-semibold text-white transition hover:bg-teal-500"
        >
          <PlusIcon className="h-4 w-4" />
          New Project
        </button>

        <nav className="space-y-1">
          {navItems.map(({ label, to, icon: Icon, match }) => (
            <NavLink key={to} to={to} className={itemClass(match.test(pathname))}>
              <Icon className="h-5 w-5" />
              {label}
              {to === '/projects' && alertCount > 0 && (
                <span
                  className="ml-auto rounded-full bg-amber-500 px-2 py-0.5 text-xs font-semibold text-white"
                  title={`${alertCount} ClickUp task alert(s)`}
                >
                  {alertCount}
                </span>
              )}
            </NavLink>
          ))}
        </nav>
      </div>

      <div className="space-y-1 border-t border-slate-800 px-3 py-4">
        <NavLink to="/settings" className={({ isActive }) => itemClass(isActive)}>
          <SettingsIcon className="h-5 w-5" />
          Settings
        </NavLink>
      </div>

      <div className="border-t border-slate-800 px-3 py-4">
        <NavLink
          to="/profile"
          className={({ isActive }) =>
            `flex items-center gap-3 rounded-lg px-3 py-2 transition ${
              isActive ? 'bg-slate-800' : 'hover:bg-slate-800/60'
            }`
          }
        >
          <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-teal-600 text-sm font-semibold text-white">
            {initials(user?.fullName)}
          </div>
          <div className="min-w-0">
            <p className="truncate text-sm font-medium text-white">{user?.fullName}</p>
            <p className="truncate text-xs text-slate-400">{user?.role}</p>
          </div>
        </NavLink>
      </div>

      {showNew && <NewProjectModal onClose={() => setShowNew(false)} />}
    </aside>
  )
}
