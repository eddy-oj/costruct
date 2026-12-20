import units from './data/controlUnits.json'
import currencies from './data/controlCurrencies.json'

export const CONTROL_UNITS = [{ code: 'currency', name: 'Currency', symbol: '' }, ...units.units]
export const CONTROL_CURRENCIES = currencies.currencies
