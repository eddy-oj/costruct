import { useEffect, useState } from 'react'
import { api } from './api'

// Role kinds, participant values and source references shared with a connected
// definition library all start with one key that the server is configured with.
export const DEFAULT_PLATFORM_KEY = 'platform'

let current = DEFAULT_PLATFORM_KEY
let loading: Promise<string> | null = null

export function loadPlatformKey(): Promise<string> {
  loading ??= api.definitionPlatform()
    .then((result) => { if (/^[a-z][a-z0-9]{1,30}$/.test(result?.key || '')) current = result.key; return current })
    .catch(() => current)
  return loading
}

export function platformValues(key: string) {
  return {
    role: key,
    agentRole: `${key}_agent`,
    operations: `${key}_operations`,
    boundary: `${key}_boundary`,
    definition: `${key}_definition`,
  }
}

export function usePlatformKey(): string {
  const [key, setKey] = useState(current)
  useEffect(() => {
    let live = true
    void loadPlatformKey().then((value) => { if (live) setKey(value) })
    return () => { live = false }
  }, [])
  return key
}
