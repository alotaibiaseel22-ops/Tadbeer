import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import './index.css'
import App from './App.jsx'
import { AuthProvider } from './context/AuthContext.jsx'

// Entry point: mounts <App> into index.html's #root.
// BrowserRouter gives every page URL-based routing; AuthProvider makes the
// signed-in user available to every page through useAuth().
// StrictMode double-runs effects in development only, to surface bugs early.
createRoot(document.getElementById('root')).render(
  <StrictMode>
    <BrowserRouter>
      <AuthProvider>
        <App />
      </AuthProvider>
    </BrowserRouter>
  </StrictMode>,
)
