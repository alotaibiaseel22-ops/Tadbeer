import { useEffect, useState } from 'react'
import { getIntegrations } from '../lib/api.js'

// The Slack web client opened on this bot's workspace
// (https://app.slack.com/client/<team id>), so nobody is asked which
// workspace they mean. Fetched once per page load and shared.
export const GENERIC_SLACK_URL = 'https://app.slack.com/client'

let cached = null

function loadSlackUrl() {
  if (!cached) {
    cached = getIntegrations()
      .then(({ integrations }) => integrations.find((i) => i.name === 'Slack')?.url)
      .then((url) => url || GENERIC_SLACK_URL)
      .catch(() => {
        cached = null // retry on the next mount
        return GENERIC_SLACK_URL
      })
  }
  return cached
}

// Pass a channel id to link straight to that channel.
export function useSlackUrl(channelId) {
  const [base, setBase] = useState(GENERIC_SLACK_URL)

  useEffect(() => {
    let active = true
    loadSlackUrl().then((url) => active && setBase(url))
    return () => {
      active = false
    }
  }, [])

  // A channel id only means something inside a known workspace.
  return channelId && base !== GENERIC_SLACK_URL ? `${base}/${channelId}` : base
}
