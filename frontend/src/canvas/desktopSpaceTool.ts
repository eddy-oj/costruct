import { useEffect, useState } from 'react'
export const DESKTOP_SPACE_QUERY = '(min-width: 641px) and (pointer: fine)'
export function useDesktopSpaceTool() {
  const [enabled, setEnabled] = useState(() => typeof matchMedia !== 'undefined' && matchMedia(DESKTOP_SPACE_QUERY).matches)
  useEffect(() => {
    if (typeof matchMedia === 'undefined') return
    const media = matchMedia(DESKTOP_SPACE_QUERY)
    const update = () => setEnabled(media.matches)
    update(); media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])
  return enabled
}
