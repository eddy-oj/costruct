import { CONTROL_CURRENCIES, CONTROL_UNITS } from './controlCatalogues'
import { useId, useState } from 'react'
import type { ControlParameterRule, ControlValueType } from '../types'
import { CONTROL_OPERATORS, operatorsFor, type ControlErrors } from './controlDefinitions'

type UnitOption = { key: string; label: string; name: string; search: string; unitCode: string; currencyCode: string | null }

const unitLabel = (unit: (typeof CONTROL_UNITS)[number]) => `${unit.name}${unit.symbol ? ` (${unit.symbol})` : ''} — ${unit.code}`
const UNIT_OPTIONS: UnitOption[] = [
  ...CONTROL_CURRENCIES.map((currency) => ({
    key: `currency:${currency.code}`,
    label: `${currency.code} — ${currency.name}`,
    name: currency.name,
    search: `${currency.code} ${currency.name} currency`.toLowerCase(),
    unitCode: 'currency',
    currencyCode: currency.code,
  })),
  ...CONTROL_UNITS.filter((unit) => unit.code !== 'currency').map((unit) => ({
    key: `unit:${unit.code}`,
    label: unitLabel(unit),
    name: unit.name,
    search: `${unit.name} ${unit.code} ${unit.symbol}`.toLowerCase(),
    unitCode: unit.code,
    currencyCode: null,
  })),
]

export function ControlParameterEditor({ row, index, disabled, errors, onChange, onRemove, structureLocked = false, valueLabel = 'Threshold value' }: {
  row: ControlParameterRule; index: number; disabled: boolean; errors: ControlErrors
  onChange: (row: ControlParameterRule) => void; onRemove?: () => void
  structureLocked?: boolean; valueLabel?: string
}) {
  const id = useId()
  const selectedUnit = UNIT_OPTIONS.find((option) => option.unitCode === row.unitCode && option.currencyCode === row.currencyCode)
  const [unitSearch, setUnitSearch] = useState(() => selectedUnit?.label || '')
  const [unitOpen, setUnitOpen] = useState(false)
  const error = (field: string) => errors[`parameters.${row.id}.${field}`]
  const attributes = (field: string, structure = false) => ({ id: `${id}-${field}`, disabled: disabled || (structureLocked && structure), 'aria-invalid': !!error(field), 'aria-describedby': error(field) ? `${id}-${field}-error` : undefined })
  const message = (field: string) => error(field) ? <span id={`${id}-${field}-error`} className="control-field-error">{error(field)}</span> : null
  const changeType = (valueType: ControlValueType) => {
    onChange({ ...row, valueType, operator: operatorsFor(valueType).includes(row.operator) ? row.operator : operatorsFor(valueType)[0], value: valueType === 'boolean' ? null : valueType === 'list' ? [] : '', unitCode: null, currencyCode: null })
    setUnitSearch('')
  }
  const unitQuery = unitSearch.trim().toLowerCase()
  const visibleUnits = UNIT_OPTIONS.filter((option) => !unitQuery || option.search.includes(unitQuery) || option.label.toLowerCase().includes(unitQuery)).sort((left, right) => {
    const rank = (option: UnitOption) => option.key.split(':')[1].toLowerCase() === unitQuery || option.name.toLowerCase() === unitQuery ? 0 : option.name.toLowerCase().startsWith(unitQuery) ? 1 : option.name.toLowerCase().includes(unitQuery) ? 2 : 3
    return rank(left) - rank(right) || left.label.localeCompare(right.label)
  }).slice(0, 40)
  const chooseUnit = (option: UnitOption) => {
    setUnitSearch(option.label)
    setUnitOpen(false)
    onChange({ ...row, unitCode: option.unitCode, currencyCode: option.currencyCode })
  }
  const updateUnitSearch = (value: string) => {
    const exact = UNIT_OPTIONS.find((option) => option.label.toLowerCase() === value.trim().toLowerCase() || option.key.split(':')[1].toLowerCase() === value.trim().toLowerCase())
    if (exact) { chooseUnit(exact); return }
    setUnitSearch(value)
    setUnitOpen(true)
    if (row.unitCode !== null || row.currencyCode !== null) onChange({ ...row, unitCode: null, currencyCode: null })
  }
  return <fieldset className="control-parameter-row" disabled={disabled}>
    <legend>Parameter {index + 1}</legend>
    <div className="control-parameter-grid">
      <label htmlFor={`${id}-name`}>Parameter name<input {...attributes('name', true)} value={row.name} onChange={event => onChange({ ...row, name: event.target.value })} />{message('name')}</label>
      <label htmlFor={`${id}-valueType`}>Value type<select {...attributes('valueType', true)} value={row.valueType} onChange={event => changeType(event.target.value as ControlValueType)}><option value="number">Number</option><option value="text">Text</option><option value="date">Date</option><option value="boolean">Yes / No</option><option value="list">Allowed-value list</option></select></label>
      <label htmlFor={`${id}-operator`}>Rule type<select {...attributes('operator', true)} value={row.operator} onChange={event => onChange({ ...row, operator: event.target.value as ControlParameterRule['operator'] })}>{operatorsFor(row.valueType).map(operator => <option key={operator} value={operator}>{CONTROL_OPERATORS[operator]}</option>)}</select>{message('operator')}</label>
      <label htmlFor={`${id}-value`}>{valueLabel}
        {row.valueType === 'boolean' ? <select {...attributes('value')} value={row.value === null ? '' : String(row.value)} onChange={event => onChange({ ...row, value: event.target.value === '' ? null : event.target.value === 'true' })}><option value="">Select a value</option><option value="true">Yes</option><option value="false">No</option></select>
          : row.valueType === 'list' ? <textarea {...attributes('value')} rows={3} placeholder="One value per line" value={Array.isArray(row.value) ? row.value.join('\n') : ''} onChange={event => onChange({ ...row, value: event.target.value.split('\n') })} />
          : <input {...attributes('value')} type={row.valueType === 'date' ? 'date' : 'text'} inputMode={row.valueType === 'number' ? 'decimal' : undefined} value={typeof row.value === 'string' ? row.value : ''} onChange={event => onChange({ ...row, value: event.target.value })} />}
        {message('value')}
      </label>
      {row.valueType === 'number' && <>
        <div className="control-unit-picker"><label htmlFor={`${id}-unitCode`}>Unit of measure<input {...attributes('unitCode')} role="combobox" aria-autocomplete="list" aria-expanded={unitOpen} aria-controls={`${id}-unit-options`} placeholder="Search units or currencies" value={unitSearch} onFocus={() => setUnitOpen(true)} onChange={event => updateUnitSearch(event.target.value)} onKeyDown={event => { if (event.key === 'Enter' && unitOpen && visibleUnits[0]) { event.preventDefault(); chooseUnit(visibleUnits[0]) } else if (event.key === 'Escape') setUnitOpen(false) }} onBlur={() => window.setTimeout(() => { setUnitOpen(false); setUnitSearch(UNIT_OPTIONS.find((option) => option.unitCode === row.unitCode && option.currencyCode === row.currencyCode)?.label || '') }, 0)} /></label>
          {unitOpen && visibleUnits.length > 0 && <div id={`${id}-unit-options`} className="control-unit-options" role="listbox" aria-label="Unit suggestions">{visibleUnits.map((option) => <button type="button" role="option" aria-selected={option.key === selectedUnit?.key} key={option.key} onMouseDown={(event) => { event.preventDefault(); chooseUnit(option) }}>{option.label}</button>)}</div>}
          {unitOpen && unitQuery && visibleUnits.length === 0 && <div className="control-unit-options control-unit-options--empty">No matching units or currencies</div>}
          {message('unitCode')}{message('currencyCode')}
        </div>
      </>}
    </div>
    {onRemove && <button type="button" disabled={disabled} aria-label={`Remove parameter ${index + 1}`} onClick={onRemove}>Remove parameter</button>}
  </fieldset>
}
