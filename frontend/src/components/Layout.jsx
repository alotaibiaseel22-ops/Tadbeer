import { Outlet } from 'react-router-dom'
import Sidebar from './Sidebar.jsx'
import AlertBar from './AlertBar.jsx'
import { getAlerts } from '../lib/api.js'
import { usePolling } from '../hooks/usePolling.js'

// The monitor checks ClickUp every few minutes; half a minute is plenty here.
const ALERT_POLL_MS = 30000

export default function Layout() {
  const { data: alerts } = usePolling(getAlerts, ALERT_POLL_MS)

  return (
    <div className="flex min-h-screen bg-slate-50">
      <Sidebar alertCount={alerts?.length || 0} />
      <main className="min-w-0 flex-1 px-6 py-8 lg:px-10">
        <AlertBar alerts={alerts} />
        <Outlet />
      </main>
    </div>
  )
}
