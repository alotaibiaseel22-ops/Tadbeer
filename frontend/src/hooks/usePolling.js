import { useCallback, useEffect, useRef, useState } from 'react'

/**
 * Call `fetcher` now and then every `intervalMs` until `shouldContinue(result)`
 * returns false. Returns { data, error, loading, refresh }.
 *
 * The backend has no push channel (no WebSocket), so pages poll to show the
 * pipeline moving. A failed fetch keeps polling, so a brief backend restart
 * recovers on its own.
 *
 * `refresh()` fetches again at once and restarts polling, e.g. after an action
 * that set a finished run moving again.
 */
export function usePolling(fetcher, intervalMs, shouldContinue = () => true) {
  const [data, setData] = useState(null)
  const [error, setError] = useState(null)
  const [loading, setLoading] = useState(true)
  // Bumping `generation` re-runs the effect below, which restarts the loop.
  const [generation, setGeneration] = useState(0)
  const refresh = useCallback(() => setGeneration((g) => g + 1), [])
  // Callers pass new inline functions every render. Keeping the latest in refs
  // lets the loop use them without restarting each time the page re-renders.
  const fetcherRef = useRef(fetcher)
  const continueRef = useRef(shouldContinue)
  fetcherRef.current = fetcher
  continueRef.current = shouldContinue

  useEffect(() => {
    // Set on unmount/restart so a request still in flight cannot update state
    // afterwards or schedule another tick.
    let cancelled = false
    let timer

    async function tick() {
      let keepGoing = true
      try {
        const result = await fetcherRef.current()
        if (cancelled) return
        setData(result)
        setError(null)
        keepGoing = continueRef.current(result)
      } catch (err) {
        if (cancelled) return
        setError(err)
      }
      if (!cancelled) setLoading(false)
      // setTimeout after each response (not setInterval) so a slow backend
      // never gets overlapping requests.
      if (!cancelled && keepGoing) timer = setTimeout(tick, intervalMs)
    }

    tick()
    return () => {
      cancelled = true
      clearTimeout(timer)
    }
  }, [intervalMs, generation])

  return { data, error, loading, refresh }
}
