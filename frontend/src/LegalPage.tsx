import { useEffect, useState } from 'react'
import { PRIVACY_CONSENT_KEY, trackProductEvent } from './api'
import './LegalPage.css'

type Kind = 'terms' | 'privacy' | 'cookies'
type LegalSection = { title: string; paragraphs: string[] }
type LegalContent = { title: string; intro: string; sections: LegalSection[] }

const content: Record<Kind, LegalContent> = {
  terms: {
    title: 'Terms of service',
    intro: 'These Terms govern access to and use of the Costruct platform, website, and related services (the “Service”).',
    sections: [
      {
        title: '1. Acceptance of terms',
        paragraphs: [
          'By accessing or using the Service, you agree to be bound by these Terms. If you do not agree, do not use the Service. We may update these Terms from time to time and will communicate material contractual or privacy changes before they take effect.',
        ],
      },
      {
        title: '2. Your account',
        paragraphs: [
          'You are responsible for maintaining the confidentiality of your credentials and for activity under your account. Provide accurate, current registration information and notify support promptly if you believe access has been compromised.',
          'We may suspend or terminate an account that violates these Terms, threatens the Service, or creates risk for other users. Organisation and project administrators may separately manage access within workspaces they control.',
        ],
      },
      {
        title: '3. Your content and ownership',
        paragraphs: [
          'You retain ownership of the models, diagrams, documents, comments, designs, and other materials you submit (“Your Content”). Costruct claims no ownership of Your Content.',
          'You grant Costruct only the limited rights needed to host, process, transmit, back up, and display Your Content to you and your authorised collaborators, and to operate features you request. You are responsible for ensuring you have the rights needed to submit that content.',
        ],
      },
      {
        title: '4. Acceptable use',
        paragraphs: [
          'Do not use the Service for an unlawful purpose; harm others; probe or access systems without authorisation; upload malware or harmful material; interfere with Service operation; bypass access, usage, or billing controls; or scrape or extract Service data without written permission.',
        ],
      },
      {
        title: '5. AI-powered features',
        paragraphs: [
          'When you request an AI-assisted run, Costruct may send bounded project context to the AI provider configured for that workspace. The context depends on the requested task, selected material, and applicable project and organisation policy.',
          'AI output can be incomplete, inaccurate, or unsuitable. Review proposals, evidence, and generated material before approval or use. You remain responsible for decisions made from AI output and for ensuring the submitted context is appropriate for the configured provider.',
        ],
      },
      {
        title: '6. Service availability and changes',
        paragraphs: [
          'We aim to keep the Service available and reliable but do not guarantee uninterrupted or error-free operation. We may maintain, update, change, or temporarily suspend the Service and will make reasonable efforts to communicate planned disruption or material changes.',
        ],
      },
      {
        title: '7. Payment and subscriptions',
        paragraphs: [
          'Some features require a paid subscription. Prices, billing cycles, plan limits, and included features are presented at purchase. Payments are processed through Stripe; Costruct stores billing-provider identifiers and status, while payment-card details remain with Stripe.',
          'Cancellation takes effect according to the terms shown for the subscription. Unless a mandatory legal right applies, refund eligibility is determined by the purchase terms and the circumstances of the request.',
        ],
      },
      {
        title: '8. Disclaimers and limitation of liability',
        paragraphs: [
          'The Service is provided on an “as is” and “as available” basis to the extent permitted by law. Costruct does not exclude liability that cannot legally be excluded.',
          'To the fullest extent permitted by law, Costruct and its team are not liable for indirect, incidental, special, or consequential loss arising from use of the Service. To that same extent, total liability for a claim relating to the Service is limited to the amount paid for the Service in the twelve months before the event giving rise to the claim.',
        ],
      },
      {
        title: '9. Costruct intellectual property',
        paragraphs: [
          'The Service—including its software, design, branding, and documentation—is owned by Costruct or its licensors and is protected by applicable intellectual-property laws. These Terms do not transfer ownership of the Service or permit its unauthorised copying, modification, distribution, or reverse engineering.',
        ],
      },
      {
        title: '10. Termination',
        paragraphs: [
          'You may stop using the Service and may request account deletion through the authenticated Support area. Because accounts can own or collaborate on shared work, deletion is a verified process rather than an immediate client-side action.',
          'We may suspend or terminate access for a material breach of these Terms or conduct that harms users or the Service. On termination, the right to use the Service ends; content and account data are handled under the Privacy notice and any applicable contractual or legal retention requirements.',
        ],
      },
      {
        title: '11. Governing law and disputes',
        paragraphs: [
          'These Terms are governed by the law specified in the applicable order, customer agreement, or mandatory local law. Where none is specified, the law and courts of the jurisdiction in which the Costruct service operator is established apply, subject to rights that cannot be waived. The parties should first try to resolve disputes in good faith.',
        ],
      },
      {
        title: '12. Contact',
        paragraphs: [
          'Questions about these Terms can be raised through the authenticated Support area or through the contact channel supplied by your organisation administrator or Costruct service operator.',
        ],
      },
    ],
  },
  privacy: {
    title: 'Privacy notice',
    intro: 'This notice explains how Costruct handles personal information when you use the platform, website, and related services.',
    sections: [
      {
        title: '1. Introduction',
        paragraphs: [
          'Costruct is a collaborative modelling, planning, and governed-change platform. The Costruct service operator is responsible for the platform data described here; an organisation using Costruct may also be responsible for project content and member information under its own policies.',
          'This notice covers the Costruct Service. A separately configured payment, email, hosting, identity, database, or AI provider may publish additional terms for its processing.',
        ],
      },
      {
        title: '2. Your content and controls',
        paragraphs: [
          'Your models, diagrams, documents, comments, designs, and other project content remain yours or your organisation’s. Costruct processes that content to provide the features you and your authorised collaborators request; it does not sell your content.',
          'Organisation, project, and object permissions determine who can access shared work. AI features receive bounded context only when a run is requested and according to the configured project and organisation policy.',
        ],
      },
      {
        title: '3. Information we collect',
        paragraphs: [
          'Account information includes identifiers such as your name, email address, verification state, and authentication records. Workspace information includes organisation and project memberships, roles, invitations, permissions, and activity attributed to your account.',
          'Service information includes project content you choose to store, governed change and audit evidence, support correspondence, data-rights requests, usage and AI-credit ledger entries, billing-provider identifiers, and technical records needed to secure and operate the Service.',
          'Optional public-site analytics are collected only after consent. They contain a fixed event name and public surface, a server timestamp, and a random row identifier—not an account, device, network, URL, query, referrer, free-text, canvas, or project identifier.',
          'We log each visit to co:struct pages, both public pages and signed-in areas. Each entry records the time, the page (without any project or board identifier), your IP address, your browser’s description, whether you arrived from another website and which one, the account you were signed in with (if any), and the choice you made in our privacy banner. We use these logs to monitor traffic, detect misuse and keep the Service secure, relying on our legitimate interests in operating a safe service. They are not used for advertising, are visible only to Costruct platform administrators, and are deleted after 90 days.',
        ],
      },
      {
        title: '4. How we use information',
        paragraphs: [
          'We process information to provide and secure accounts and workspaces; enforce permissions, plans, and usage limits; operate requested collaboration and AI features; reconcile billing; respond to support and privacy requests; diagnose and improve the Service; and meet contractual and legal obligations.',
          'Costruct does not use project content for advertising. Visit logs show how people reach and use the site and help us spot abuse, and optional identity-free product analytics answer only which entry actions are used by visitors who opted in.',
        ],
      },
      {
        title: '5. Data storage and security',
        paragraphs: [
          'Costruct uses measures including scoped access controls, hashed credentials and tokens, encrypted sensitive connection configuration, audit trails, tenant and project permission checks, and guarded backup procedures. Deployment operators are responsible for configuring secure transport, infrastructure, secrets, backups, and retention for their environment.',
          'No system is risk-free. You should protect your credentials, grant only necessary access, and avoid submitting information that is not appropriate for your organisation’s configured environment and providers.',
        ],
      },
      {
        title: '6. Providers and sharing',
        paragraphs: [
          'Information is shared only with authorised collaborators, the organisation controlling the workspace, and providers needed to operate features you use—for example hosting, email, payment, identity, database, or explicitly configured AI providers. Payment-card details remain with Stripe.',
          'Provider secrets remain in protected worker or service infrastructure. The Costruct AI usage ledger records run attribution, model details, credits, and token counts rather than prompt or response bodies. A provider’s own processing and retention are governed by its configuration and applicable provider agreement.',
          'Information may also be disclosed where required by law, to protect users or the Service, or as part of a properly governed business transfer. Costruct does not sell personal information to advertisers or data brokers.',
        ],
      },
      {
        title: '7. Cookies and browser storage',
        paragraphs: [
          'Costruct uses essential browser storage and a secure refresh cookie to maintain authentication, routing, and preferences. Visit logging uses no cookies or browser storage. Optional first-party public-site analytics remain disabled unless you choose Allow analytics.',
          'Costruct does not include advertising pixels in this analytics flow. You can review or reset your saved choice on the Cookies and browser storage page.',
        ],
      },
      {
        title: '8. Your rights',
        paragraphs: [
          'Depending on where you live and the circumstances, you may have rights to access, export, correct, delete, restrict, or object to processing and to withdraw consent. Signed-in users can download a personal-data package and submit a request from the Support and privacy area.',
          'A request can require identity, ownership, legal-hold, billing, and shared-collaboration checks before it is fulfilled. Withdrawing optional analytics consent does not affect processing already performed lawfully or essential processing needed to provide the Service.',
        ],
      },
      {
        title: '9. Data retention',
        paragraphs: [
          'Information is retained according to operational, security, contractual, and legal needs and the retention settings approved for the deployment. Consented public analytics events are deleted after 30 days by default, and visit logs, including IP addresses, after 90 days. Terminal data-rights request metadata is deleted after 730 days by default.',
          'Submitting an account-deletion request does not immediately erase shared project content. An administrator verifies the request and any ownership, collaboration, billing, backup, or legal-retention consequences before carrying out an approved deletion procedure.',
        ],
      },
      {
        title: '10. Children’s privacy',
        paragraphs: [
          'The Service is not directed to children under 16, and Costruct does not knowingly collect their personal information. If you believe a child has supplied personal information, contact the service operator so it can be investigated and handled appropriately.',
        ],
      },
      {
        title: '11. Changes to this notice',
        paragraphs: [
          'We may update this notice as the Service, providers, or legal requirements change. The updated date appears on this page, and material privacy changes will be communicated before they take effect where required.',
        ],
      },
      {
        title: '12. Contact',
        paragraphs: [
          'Privacy questions and data-rights requests are handled separately from support conversations through the contact channel supplied by your organisation administrator or Costruct service operator.',
        ],
      },
    ],
  },
  cookies: {
    title: 'Cookies and browser storage',
    intro: 'Costruct uses the minimum browser storage needed to operate securely, logs page visits without cookies, and asks before enabling optional product analytics.',
    sections: [
      {
        title: '1. Essential storage',
        paragraphs: ['A secure refresh cookie and browser session storage maintain authentication and routing. Local storage remembers interface preferences and your privacy choice. Essential storage is necessary for the requested Service features and cannot be disabled while those features are in use.'],
      },
      {
        title: '2. Visit logging',
        paragraphs: ['Visits are logged without cookies or browser storage. Each entry holds the page, the time, your IP address, your browser’s description, the referring website or campaign tag, the account you were signed in with (if any) and your privacy-banner choice. Logging is for traffic monitoring and security and does not depend on the optional analytics choice; logs are deleted after 90 days. See the privacy notice for details.'],
      },
      {
        title: '3. Optional analytics',
        paragraphs: ['Optional first-party analytics require an explicit choice. Events use a fixed catalogue and contain no account, device, network, URL, query, referrer, free-text, canvas, or project identity. Analytics requests omit account credentials.'],
      },
      {
        title: '4. Your choice',
        paragraphs: ['Choosing Essential only prevents optional analytics. Choosing Allow analytics enables the limited events described above. You can reset your saved choice below at any time; optional collection stops unless you allow it again.'],
      },
      {
        title: '5. Retention and reporting',
        paragraphs: ['Analytics events are deleted after 30 days by default and visit logs after 90 days. Platform administrators can see individual visit log entries, including IP addresses, for traffic monitoring and security.'],
      },
      {
        title: '6. Third-party services',
        paragraphs: ['Stripe-hosted billing and explicitly configured external identity, database, or AI services may apply their own cookie or storage policies on their domains or clients. Review those providers directly.'],
      },
    ],
  },
}

export function LegalPage({ kind, onBack, onNavigate }: { kind: Kind; onBack: () => void; onNavigate: (kind: Kind) => void }) {
  const page = content[kind]
  const [reset, setReset] = useState(false)
  useEffect(() => { void trackProductEvent('page_view', kind) }, [kind])
  const resetConsent = () => {
    localStorage.removeItem(PRIVACY_CONSENT_KEY)
    setReset(true)
  }
  return <main className="legal-page">
    <nav><button type="button" onClick={onBack}>← Costruct</button><div>{(['terms', 'privacy', 'cookies'] as const).map((item) => <a className={item === kind ? 'active' : ''} href={`/legal/${item}`} aria-current={item === kind ? 'page' : undefined} key={item} onClick={(event) => { event.preventDefault(); onNavigate(item) }}>{content[item].title}</a>)}</div></nav>
    <article><span>Last updated 6 December 2026</span><h1>{page.title}</h1><p className="legal-intro">{page.intro}</p>{page.sections.map((section) => <section key={section.title}><h2>{section.title}</h2>{section.paragraphs.map((paragraph) => <p key={paragraph}>{paragraph}</p>)}</section>)}{kind === 'cookies' && <section className="legal-choice"><h2>Privacy preference</h2><p>{reset ? 'Your saved choice has been removed. Return to a public page to choose again.' : 'Reset your saved choice to see the privacy options again.'}</p><button type="button" onClick={resetConsent}>Reset privacy choice</button></section>}</article>
  </main>
}
