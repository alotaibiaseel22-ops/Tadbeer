import { Navigate, Route, Routes } from 'react-router-dom'
import Login from './pages/Login.jsx'
import Register from './pages/Register.jsx'
import Projects from './pages/Projects.jsx'
import Dashboard from './pages/Dashboard.jsx'
import Profile from './pages/Profile.jsx'
import ProjectOverviewIndex from './pages/ProjectOverviewIndex.jsx'
import ProjectOverview from './pages/ProjectOverview.jsx'
import Requirements from './pages/Requirements.jsx'
import Diagrams from './pages/Diagrams.jsx'
import Timeline from './pages/Timeline.jsx'
import WorkBreakdown from './pages/WorkBreakdown.jsx'
import Settings from './pages/Settings.jsx'
import Layout from './components/Layout.jsx'
import ProtectedRoute from './components/ProtectedRoute.jsx'

/**
 * Every page of the dashboard and the URL it lives at.
 *
 * /login and /register are public. Everything else is wrapped in
 * <ProtectedRoute> (redirects to /login when signed out) and <Layout>
 * (sidebar + header), whose <Outlet> renders the matched child route.
 */
export default function App() {
  return (
    <Routes>
      <Route path="/login" element={<Login />} />
      <Route path="/register" element={<Register />} />

      <Route
        element={
          <ProtectedRoute>
            <Layout />
          </ProtectedRoute>
        }
      >
        <Route path="/dashboard" element={<Dashboard />} />
        <Route path="/projects" element={<Projects />} />
        <Route path="/profile" element={<Profile />} />
        <Route path="/settings" element={<Settings />} />

        {/* Sidebar entry points: continue to the current project's section. */}
        <Route path="/project-overview" element={<ProjectOverviewIndex />} />
        <Route
          path="/requirements"
          element={<ProjectOverviewIndex section="requirements" title="Requirements" />}
        />
        <Route
          path="/diagrams"
          element={<ProjectOverviewIndex section="diagrams" title="System Diagrams" />}
        />
        <Route
          path="/timeline"
          element={<ProjectOverviewIndex section="timeline" title="Project Timeline" />}
        />
        <Route path="/wbs" element={<ProjectOverviewIndex section="wbs" title="Work Breakdown" />} />

        {/* Per-project pages. :id is a pipeline run id: the dashboard shows
            each run as a "project" (see useProject, which calls getRun). */}
        <Route path="/projects/:id" element={<ProjectOverview />} />
        <Route path="/projects/:id/requirements" element={<Requirements />} />
        <Route path="/projects/:id/diagrams" element={<Diagrams />} />
        <Route path="/projects/:id/timeline" element={<Timeline />} />
        <Route path="/projects/:id/wbs" element={<WorkBreakdown />} />
      </Route>

      {/* Unknown URL: go to /login, which forwards signed-in users to /dashboard. */}
      <Route path="*" element={<Navigate to="/login" replace />} />
    </Routes>
  )
}
