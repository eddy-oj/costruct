import { ToolbarMenu } from './ToolbarMenu'
import type { NodeTextHorizontalAlignment, NodeTextVerticalAlignment } from '../types'

interface Props {
  disabled?: boolean
  horizontal: NodeTextHorizontalAlignment | null
  vertical: NodeTextVerticalAlignment | null
  onHorizontalChange: (value: NodeTextHorizontalAlignment) => void
  onVerticalChange: (value: NodeTextVerticalAlignment) => void
}

type AlignmentIconKind = NodeTextHorizontalAlignment | NodeTextVerticalAlignment | 'menu'

function AlignmentIcon({ kind }: { kind: AlignmentIconKind }) {
  if (kind === 'top' || kind === 'middle' || kind === 'bottom') {
    const y = kind === 'top' ? 5 : kind === 'middle' ? 10 : 15
    return <svg viewBox="0 0 20 20" aria-hidden="true"><path d="M3 3h14M5 7h10M5 10h10M5 13h10M3 17h14" className="alignment-icon__faint" /><path d={`M5 ${y - 2}h10M5 ${y + 2}h10`} /></svg>
  }
  const paths = kind === 'right'
    ? ['M7 5h10', 'M3 9h14', 'M7 13h10', 'M5 17h12']
    : kind === 'center' || kind === 'menu'
      ? ['M5 5h10', 'M3 9h14', 'M5 13h10', 'M4 17h12']
      : ['M3 5h10', 'M3 9h14', 'M3 13h10', 'M3 17h12']
  return <svg viewBox="0 0 20 20" aria-hidden="true">{paths.map((path) => <path d={path} key={path} />)}</svg>
}

export function TextAlignmentMenu({ disabled, horizontal, vertical, onHorizontalChange, onVerticalChange }: Props) {
  const horizontalOptions: Array<[NodeTextHorizontalAlignment, string]> = [['left', 'Left'], ['center', 'Centre'], ['right', 'Right']]
  const verticalOptions: Array<[NodeTextVerticalAlignment, string]> = [['top', 'Top'], ['middle', 'Middle'], ['bottom', 'Bottom']]
  return <ToolbarMenu label="Text alignment" panelLabel="Text alignment options" tooltip="Set horizontal and vertical text alignment" disabled={disabled} closeOnSelect={false} iconContent={<AlignmentIcon kind={horizontal || 'menu'} />}>
    <span className="selection-toolbar__menu-label">Horizontal</span>
    <div className="toolbar-alignment-options" role="group" aria-label="Horizontal text alignment">
      {horizontalOptions.map(([value, label]) => <button type="button" role="menuitemradio" aria-label={`Align text ${value}`} aria-checked={horizontal === value} key={value} onClick={() => onHorizontalChange(value)}><AlignmentIcon kind={value} /><span>{label}</span></button>)}
    </div>
    <span className="selection-toolbar__menu-label">Vertical</span>
    <div className="toolbar-alignment-options" role="group" aria-label="Vertical text alignment">
      {verticalOptions.map(([value, label]) => <button type="button" role="menuitemradio" aria-label={`Align text ${value}`} aria-checked={vertical === value} key={value} onClick={() => onVerticalChange(value)}><AlignmentIcon kind={value} /><span>{label}</span></button>)}
    </div>
  </ToolbarMenu>
}
