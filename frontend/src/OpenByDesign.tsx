import { SourceCodeText } from './SourceCodeLink'
import './OpenByDesign.css'

// What a customer takes with them if they leave: the no lock-in promise.
const exitReceiptRows = [
  ['Every process', 'BPMN 2.0 XML'],
  ['Sign-off packs', 'PDF'],
  ['Your AI keys', 'always yours'],
  ['The whole app', 'source on GitHub'],
  ['Hosting', 'self-host it'],
] as const

export function OpenByDesign() {
  return <section id="open" className="index-open" aria-labelledby="index-open-title">
    <div>
      <small>Open by design</small>
      <h2 id="index-open-title">We&rsquo;d rather earn your renewal than trap it.</h2>
      <p>Everything you build in co:struct can leave with you. If you stay, it&rsquo;s because it&rsquo;s still the best place to govern the work.</p>
      <SourceCodeText className="index-open__source">Read the source →</SourceCodeText>
    </div>
    <figure className="index-receipt" aria-label="Exit receipt: what leaves with you">
      <p className="index-receipt__title">Exit receipt</p>
      <p className="index-receipt__subtitle">co:struct · what leaves with you</p>
      <dl>{exitReceiptRows.map(([item, value]) => <div key={item}><dt>{item}</dt><dd>{value}</dd></div>)}</dl>
      <p className="index-receipt__total"><span>Exit fee</span><span>$0.00</span></p>
      <p className="index-receipt__thanks">Thank you for not being locked in.</p>
    </figure>
  </section>
}
