import { getIntegrations } from '../lib/api.js'
import { usePolling } from '../hooks/usePolling.js'
import { Card, ErrorNote, PageHeader } from '../components/ui.jsx'
import {
  BellIcon,
  BotIcon,
  ChatIcon,
  GitBranchIcon,
  GlobeIcon,
  ListIcon,
  SparkIcon,
} from '../components/icons.jsx'

// Settings page: a read-only view of how the backend is configured (which
// integrations are connected, which notifications are on). Values come from
// the backend's .env; nothing on this page writes to it.

// Icon and colour per integration card.
const SERVICE_STYLE = {
  Slack: { icon: ChatIcon, className: 'bg-purple-50 text-purple-600' },
  ClickUp: { icon: ListIcon, className: 'bg-pink-50 text-pink-600' },
  GitHub: { icon: GitBranchIcon, className: 'bg-slate-100 text-slate-700' },
  Vercel: { icon: GlobeIcon, className: 'bg-slate-900 text-white' },
  OpenAI: { icon: SparkIcon, className: 'bg-teal-50 text-teal-700' },
}

// What the agent posts to the project's Slack channel. The review cards are how
// approval happens, so they are always sent; the rest follow
// SLACK_PROGRESS_UPDATES, and otherwise appear on this dashboard only.
const SLACK_NOTIFICATIONS = [
  [
    'Output ready for review',
    'The project plan with Approve and Request changes buttons; work breakdown, diagrams and prototype with a link to approve them on the dashboard',
    true,
  ],
  ['Dashboard decision', 'Who approved an output on the dashboard', true],
  ['Stage completed', 'Work breakdown, diagrams and prototype as each finishes', false],
  ['Run stopped', 'Which stage failed and why', false],
  ['Delivery recap', 'Links to ClickUp, GitHub and the live prototype', false],
]

// Read-only: shows the configured state, which is changed in .env.
function Switch({ on }) {
  return (
    <span
      role="switch"
      aria-checked={on}
      aria-readonly="true"
      className={`relative inline-flex h-6 w-11 shrink-0 items-center rounded-full ${
        on ? 'bg-teal-600' : 'bg-slate-200'
      }`}
    >
      <span
        className={`inline-block h-5 w-5 rounded-full bg-white shadow transition ${
          on ? 'translate-x-5' : 'translate-x-0.5'
        }`}
      />
    </span>
  )
}

function SettingRow({ label, description, on, hint }) {
  return (
    <div className="flex items-center justify-between gap-4 py-3">
      <div className="min-w-0">
        <p className="text-sm font-medium text-slate-900">{label}</p>
        <p className="text-xs text-slate-500">{description}</p>
        {hint && <p className="mt-0.5 font-mono text-[11px] text-slate-400">{hint}</p>}
      </div>
      <Switch on={on} />
    </div>
  )
}

function IntegrationCard({ integration }) {
  const style = SERVICE_STYLE[integration.name] || SERVICE_STYLE.GitHub
  const Icon = style.icon
  return (
    <div className="flex flex-col rounded-xl border border-slate-200 p-4">
      <div className="flex items-start justify-between gap-3">
        <div className="flex items-center gap-3">
          <span
            className={`flex h-10 w-10 items-center justify-center rounded-lg ${style.className}`}
          >
            <Icon className="h-5 w-5" />
          </span>
          <div>
            <p className="font-semibold text-slate-900">{integration.name}</p>
            <p
              className={`text-xs ${integration.configured ? 'text-green-600' : 'text-red-600'}`}
            >
              {integration.configured ? 'Connected' : 'Not configured'}
            </p>
          </div>
        </div>
        <span
          className={`mt-1.5 h-2.5 w-2.5 rounded-full ${
            integration.configured ? 'bg-green-500' : 'bg-red-500'
          }`}
        />
      </div>
      <p className="mt-3 flex-1 text-sm text-slate-500">{integration.detail}</p>
      {integration.url && (
        <a
          href={integration.url}
          target="_blank"
          rel="noreferrer"
          className="mt-4 rounded-lg border border-slate-200 py-2 text-center text-sm font-semibold text-slate-700 transition hover:bg-slate-50"
        >
          Manage
        </a>
      )}
    </div>
  )
}

export default function Settings() {
  const { data, error, loading } = usePolling(getIntegrations, 30000)

  return (
    <div>
      <PageHeader title="Settings" subtitle="How Tadbeer is configured on this server" />
      {error && <ErrorNote>{error.message}</ErrorNote>}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card title="AI Agent Settings" icon={BotIcon} subtitle="Configure how the AI agent behaves">
          <div className="-my-3 divide-y divide-slate-100">
            {loading && <p className="py-3 text-sm text-slate-500">Loading…</p>}
            {(data?.agent || []).map((setting) => (
              <SettingRow
                key={setting.label}
                label={setting.label}
                description={setting.description}
                on={setting.enabled}
                hint={setting.env === 'always on' ? null : setting.env}
              />
            ))}
          </div>
        </Card>

        <Card
          title="Slack Notifications"
          icon={BellIcon}
          subtitle="What is posted to each project's Slack channel; everything is always on this dashboard"
        >
          <div className="-my-3 divide-y divide-slate-100">
            {SLACK_NOTIFICATIONS.map(([label, description, always]) => (
              <SettingRow
                key={label}
                label={label}
                description={description}
                on={always || Boolean(data?.slack_progress_updates)}
                hint={always ? 'always on' : 'SLACK_PROGRESS_UPDATES'}
              />
            ))}
          </div>
        </Card>
      </div>

      <Card
        title="Connected Integrations"
        subtitle="Credentials are read from the .env file; run `make check` to verify them live"
        className="mt-6"
      >
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {(data?.integrations || []).map((integration) => (
            <IntegrationCard key={integration.name} integration={integration} />
          ))}
        </div>
        <p className="mt-5 text-xs text-slate-400">
          To change a setting, edit .env in the project folder and restart the backend.
        </p>
      </Card>
    </div>
  )
}
