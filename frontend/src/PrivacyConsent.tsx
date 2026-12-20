import { useState } from 'react'
import { PRIVACY_CONSENT_KEY, trackProductEvent } from './api'

export function PrivacyConsent({ onPrivacy }: { onPrivacy: () => void }) {
  const [choice, setChoice] = useState(() => localStorage.getItem(PRIVACY_CONSENT_KEY) || '')
  if (choice) return null
  const choose = (value: 'essential' | 'analytics') => {
    localStorage.setItem(PRIVACY_CONSENT_KEY, value)
    setChoice(value)
    if (value === 'analytics') void trackProductEvent('analytics_enabled', 'home')
  }
  return <aside className="privacy-consent" aria-label="Privacy choices">
    <p><strong>Your privacy choices</strong>Costruct uses essential browser storage for secure sessions and logs page visits, including your IP address, for security and traffic monitoring. Optional product analytics are disabled unless you allow them.</p>
    <div><button type="button" onClick={onPrivacy}>Privacy details</button><button type="button" onClick={() => choose('essential')}>Essential only</button><button className="primary" type="button" onClick={() => choose('analytics')}>Allow analytics</button></div>
  </aside>
}
