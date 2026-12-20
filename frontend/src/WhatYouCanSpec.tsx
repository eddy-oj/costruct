import './WhatYouCanSpec.css'

// Everything an agent touches that co:struct can hold as a signed-off spec.
// Each entry matches a capability listed on the technical spec page.
const specAreas = [
  ['BPMN 2.0', 'Processes', 'Steps, lanes, hand-offs and the controls on each one.'],
  ['DBML · SQL', 'Data', 'Schemas with history and visual migration diffs.'],
  ['Org charts', 'Owners', 'Roles linked to the steps and decisions they sign.'],
  ['Documents', 'APIs & systems', 'Integrations documented next to the systems they connect.'],
  ['Timelines', 'Delivery plans', 'Work breakdown, dependencies, owners and milestones.'],
  ['Sign-off', 'Approval rules', 'Reviewers, release gates and an append-only audit trail.'],
] as const

export function WhatYouCanSpec() {
  return <section id="specs" className="index-specs" aria-labelledby="index-specs-title">
    <small>What you can spec</small>
    <header>
      <h2 id="index-specs-title">Spec everything an agent touches.</h2>
      <p>One versioned project holds the map of how you work and the spec for what changes next. Agents read it over MCP. People sign it off.</p>
    </header>
    <ul>{specAreas.map(([format, title, body]) => <li key={title}><small>{format}</small><h3>{title}</h3><p>{body}</p></li>)}</ul>
    <p className="index-specs__promise">Agents work from the spec. Changes don&rsquo;t ship until a named person signs them off.</p>
  </section>
}
