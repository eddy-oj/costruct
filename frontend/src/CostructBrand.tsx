import {
  COSTRUCT_MARK_BONE,
  COSTRUCT_MARK_C_PATH,
  COSTRUCT_MARK_COBALT,
  COSTRUCT_MARK_COLON_PATH,
  COSTRUCT_MARK_O_PATH,
  COSTRUCT_MARK_VIEW_BOX,
} from './brandMark'

export function CostructMark({ size = 32 }: { size?: number }) {
  return <svg className="costruct-mark" width={size} height={size} viewBox={COSTRUCT_MARK_VIEW_BOX} fill="none" xmlns="http://www.w3.org/2000/svg" aria-hidden="true" focusable="false">
    <path d={COSTRUCT_MARK_C_PATH} fill={COSTRUCT_MARK_BONE} />
    <path d={COSTRUCT_MARK_O_PATH} fill={COSTRUCT_MARK_BONE} fillRule="evenodd" clipRule="evenodd" />
    <path d={COSTRUCT_MARK_COLON_PATH} fill={COSTRUCT_MARK_COBALT} />
  </svg>
}

export function CostructBrand({ compact = false }: { compact?: boolean }) {
  return <span className={`costruct-brand${compact ? ' costruct-brand--compact' : ''}`} aria-label="co:struct">
    <span>co<i>:</i>struct</span>
  </span>
}

export function CostructWordmark() {
  return <span className="costruct-wordmark" aria-label="co:struct">co<i>:</i>struct</span>
}
