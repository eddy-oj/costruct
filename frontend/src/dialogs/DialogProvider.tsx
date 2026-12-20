import { createContext, type FormEvent, type ReactNode, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { shouldAutoFocusModalInput } from '../modalInputFocus'

export interface DialogField {
  name: string
  label: string
  type?: 'text' | 'date' | 'email' | 'number' | 'select' | 'autocomplete'
  value?: string
  placeholder?: string
  required?: boolean
  options?: Array<{ value: string; label: string }>
}

export interface DialogDetailSection {
  heading?: string
  lines: string[]
}

interface DialogOptions {
  title: string
  message?: string
  /** Itemised lists shown under the message, e.g. what a delete will remove. */
  details?: DialogDetailSection[]
  confirmLabel?: string
  cancelLabel?: string
  hideCancel?: boolean
  tone?: 'default' | 'danger' | 'info'
}

export interface DialogChoice {
  value: string
  label: string
  description?: string
  tone?: 'default' | 'primary' | 'danger'
}

interface ChoiceOptions extends DialogOptions { choices: DialogChoice[] }

interface FormOptions extends DialogOptions { fields: DialogField[] }
interface PromptOptions extends DialogOptions { label: string; value?: string; placeholder?: string; type?: DialogField['type']; required?: boolean }

export interface DialogApi {
  alert: (message: string | DialogOptions) => Promise<void>
  confirm: (options: DialogOptions) => Promise<boolean>
  prompt: (options: PromptOptions) => Promise<string | null>
  form: (options: FormOptions) => Promise<Record<string, string> | null>
  choose: <T extends string>(options: Omit<ChoiceOptions, 'choices'> & { choices: Array<DialogChoice & { value: T }> }) => Promise<T | null>
}

type DialogKind = 'alert' | 'confirm' | 'form' | 'choice'
type DialogResult = void | boolean | string | Record<string, string> | null
interface PendingDialog extends DialogOptions {
  id: number
  kind: DialogKind
  fields?: DialogField[]
  choices?: DialogChoice[]
  resolve: (value: DialogResult) => void
}

const DialogContext = createContext<DialogApi | null>(null)

const AUTOCOMPLETE_RESULT_LIMIT = 20

function AutocompleteField({ field, value, inputRef, onChange }: {
  field: DialogField
  value: string
  inputRef?: (element: HTMLInputElement | null) => void
  onChange: (value: string) => void
}) {
  const options = field.options || []
  const [query, setQuery] = useState(() => options.find((option) => option.value === value)?.label || '')
  const [open, setOpen] = useState(false)
  const [activeIndex, setActiveIndex] = useState(0)
  const normalizedQuery = query.trim().toLocaleLowerCase()
  const matches = useMemo(() => options.filter((option) => !normalizedQuery || option.label.toLocaleLowerCase().includes(normalizedQuery)), [normalizedQuery, options])
  const visibleMatches = matches.slice(0, AUTOCOMPLETE_RESULT_LIMIT)
  const listId = `react-dialog-autocomplete-${field.name}`

  const choose = (option: { value: string; label: string }) => {
    setQuery(option.label)
    onChange(option.value)
    setOpen(false)
  }

  return <div className="react-dialog__autocomplete" onBlur={(event) => {
    if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false)
  }}>
    <input
      ref={inputRef}
      role="combobox"
      aria-label={field.label}
      aria-autocomplete="list"
      aria-expanded={open}
      aria-controls={listId}
      aria-activedescendant={open && visibleMatches[activeIndex] ? `${listId}-${activeIndex}` : undefined}
      value={query}
      placeholder={field.placeholder || 'Search…'}
      required={field.required}
      autoComplete="off"
      onFocus={() => setOpen(true)}
      onChange={(event) => {
        setQuery(event.target.value)
        onChange('')
        setActiveIndex(0)
        setOpen(true)
      }}
      onKeyDown={(event) => {
        if (event.key === 'ArrowDown') {
          event.preventDefault()
          setOpen(true)
          setActiveIndex((current) => Math.min(current + 1, Math.max(visibleMatches.length - 1, 0)))
        } else if (event.key === 'ArrowUp') {
          event.preventDefault()
          setOpen(true)
          setActiveIndex((current) => Math.max(current - 1, 0))
        } else if (event.key === 'Enter' && open && visibleMatches[activeIndex]) {
          event.preventDefault()
          choose(visibleMatches[activeIndex])
        } else if (event.key === 'Escape' && open) {
          event.preventDefault()
          event.stopPropagation()
          setOpen(false)
        }
      }}
    />
    {open && <div className="react-dialog__autocomplete-popover">
      <div id={listId} className="react-dialog__autocomplete-list" role="listbox">
        {visibleMatches.map((option, index) => <div
          id={`${listId}-${index}`}
          key={option.value}
          role="option"
          tabIndex={-1}
          aria-selected={value === option.value}
          className={index === activeIndex ? 'active' : undefined}
          onMouseDown={(event) => event.preventDefault()}
          onMouseEnter={() => setActiveIndex(index)}
          onClick={() => choose(option)}
        >{option.label}</div>)}
        {!visibleMatches.length && <p>No matching items</p>}
      </div>
      {!!matches.length && <small>{matches.length > AUTOCOMPLETE_RESULT_LIMIT ? `Showing ${AUTOCOMPLETE_RESULT_LIMIT} of ${matches.length} matches — keep typing to narrow the list.` : `${matches.length} matching item${matches.length === 1 ? '' : 's'}`}</small>}
    </div>}
  </div>
}

function DialogPanel({ dialog, finish }: { dialog: PendingDialog; finish: (value: DialogResult) => void }) {
  const [values, setValues] = useState<Record<string, string>>(() => Object.fromEntries((dialog.fields || []).map((field) => [field.name, field.value || ''])))
  const [error, setError] = useState('')
  const [openChoiceDescription, setOpenChoiceDescription] = useState<string | null>(null)
  const firstField = useRef<HTMLInputElement | HTMLSelectElement | null>(null)
  const firstAction = useRef<HTMLButtonElement | null>(null)
  const cancellable = dialog.kind !== 'alert'

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && cancellable) finish(dialog.kind === 'confirm' ? false : null)
    }
    window.addEventListener('keydown', onKey)
    if (firstField.current && shouldAutoFocusModalInput()) firstField.current.focus()
    else firstAction.current?.focus()
    return () => window.removeEventListener('keydown', onKey)
  }, [cancellable, dialog.kind, finish])

  const submit = (event: FormEvent) => {
    event.preventDefault()
    if (dialog.kind === 'alert') return finish(undefined)
    if (dialog.kind === 'confirm') return finish(true)
    if (dialog.kind === 'choice') return
    const missing = (dialog.fields || []).find((field) => field.required && !values[field.name]?.trim())
    if (missing) {
      setError(`${missing.label} is required.`)
      return
    }
    finish(values)
  }

  return <div className="react-dialog-backdrop" role="presentation" onMouseDown={(event) => {
    if (event.target === event.currentTarget && cancellable) finish(dialog.kind === 'confirm' ? false : null)
  }}>
    <form className={`react-dialog react-dialog--${dialog.tone || 'default'}`} role={dialog.kind === 'alert' ? 'alertdialog' : 'dialog'} aria-modal="true" aria-labelledby={`react-dialog-title-${dialog.id}`} onSubmit={submit}>
      <header className="react-dialog__header">
        <span className="react-dialog__mark" aria-hidden="true">{dialog.tone === 'danger' ? '!' : dialog.kind === 'confirm' ? '?' : '◆'}</span>
        <div><h2 id={`react-dialog-title-${dialog.id}`}>{dialog.title}</h2>{dialog.message && <p>{dialog.message}</p>}</div>
      </header>
      {!!dialog.details?.length && <div className="react-dialog__details">
        {dialog.details.map((section, index) => <section key={index}>
          {section.heading && <h3>{section.heading}</h3>}
          <ul>{section.lines.map((line, lineIndex) => <li key={lineIndex}>{line}</li>)}</ul>
        </section>)}
      </div>}
      {!!dialog.fields?.length && <div className="react-dialog__fields">
        {dialog.fields.map((field, index) => <label key={field.name}>{field.label}
          {field.type === 'select' ? <select ref={index === 0 ? (element) => { firstField.current = element } : undefined} value={values[field.name]} required={field.required} onChange={(event) => setValues((current) => ({ ...current, [field.name]: event.target.value }))}>{field.options?.map((option) => <option key={option.value} value={option.value}>{option.label}</option>)}</select>
            : field.type === 'autocomplete' ? <AutocompleteField field={field} value={values[field.name]} inputRef={index === 0 ? (element) => { firstField.current = element } : undefined} onChange={(value) => setValues((current) => ({ ...current, [field.name]: value }))} />
            : <input ref={index === 0 ? (element) => { firstField.current = element } : undefined} type={field.type || 'text'} value={values[field.name]} placeholder={field.placeholder} required={field.required} onChange={(event) => setValues((current) => ({ ...current, [field.name]: event.target.value }))} />}
        </label>)}
      </div>}
      {error && <p className="react-dialog__error" role="alert">{error}</p>}
      <footer className={dialog.kind === 'choice' && dialog.choices?.some((choice) => choice.description) ? 'react-dialog__choice-footer' : undefined}>
        {dialog.kind === 'choice' ? <>
          {!dialog.hideCancel && <button ref={firstAction} type="button" onClick={() => finish(null)}>{dialog.cancelLabel || 'Cancel'}</button>}
          {dialog.choices?.map((choice, index) => choice.description ? <span className="react-dialog__choice" key={choice.value}>
            <button ref={dialog.hideCancel && index === 0 ? firstAction : undefined} type="button" className={choice.tone === 'danger' ? 'react-dialog__confirm danger' : choice.tone === 'primary' ? 'react-dialog__confirm confirm-action' : ''} onClick={() => finish(choice.value)}>{choice.label}</button>
            <button
              type="button"
              className="react-dialog__choice-info"
              aria-label={`About ${choice.label}`}
              aria-describedby={`react-dialog-choice-description-${dialog.id}-${choice.value}`}
              aria-expanded={openChoiceDescription === choice.value}
              onClick={(event) => {
                event.preventDefault()
                event.stopPropagation()
                setOpenChoiceDescription((current) => current === choice.value ? null : choice.value)
              }}
            >i</button>
            <span
              id={`react-dialog-choice-description-${dialog.id}-${choice.value}`}
              className="react-dialog__choice-tooltip"
              role="tooltip"
              data-open={openChoiceDescription === choice.value || undefined}
            >{choice.description}</span>
          </span> : <button ref={dialog.hideCancel && index === 0 ? firstAction : undefined} key={choice.value} type="button" className={choice.tone === 'danger' ? 'react-dialog__confirm danger' : choice.tone === 'primary' ? 'react-dialog__confirm confirm-action' : ''} onClick={() => finish(choice.value)}>{choice.label}</button>)}
        </> : <>
          {cancellable && <button ref={firstAction} type="button" onClick={() => finish(dialog.kind === 'confirm' ? false : null)}>{dialog.cancelLabel || 'Cancel'}</button>}
          <button ref={!cancellable ? firstAction : undefined} className={`react-dialog__confirm${dialog.tone === 'danger' ? ' danger' : dialog.kind === 'confirm' ? ' confirm-action' : ''}`}>{dialog.confirmLabel || (dialog.kind === 'alert' ? 'Close' : 'Continue')}</button>
        </>}
      </footer>
    </form>
  </div>
}

export function DialogProvider({ children }: { children: ReactNode }) {
  const [active, setActive] = useState<PendingDialog | null>(null)
  const activeRef = useRef<PendingDialog | null>(null)
  const queue = useRef<PendingDialog[]>([])
  const nextId = useRef(1)

  const open = useCallback((kind: DialogKind, options: DialogOptions, fields?: DialogField[], choices?: DialogChoice[]) => new Promise<DialogResult>((resolve) => {
    const pending: PendingDialog = { ...options, id: nextId.current++, kind, fields, choices, resolve }
    if (activeRef.current) queue.current.push(pending)
    else { activeRef.current = pending; setActive(pending) }
  }), [])

  const finish = useCallback((id: number, value: DialogResult) => {
    const current = activeRef.current
    if (!current || current.id !== id) return
    current.resolve(value)
    const next = queue.current.shift() || null
    activeRef.current = next
    setActive(next)
  }, [])

  const api = useMemo<DialogApi>(() => ({
    alert: async (input) => { await open('alert', typeof input === 'string' ? { title: 'Something went wrong', message: input, tone: 'danger', confirmLabel: 'Close' } : input) },
    confirm: async (options) => Boolean(await open('confirm', options)),
    prompt: async (options) => {
      const result = await open('form', options, [{ name: 'value', label: options.label, value: options.value, placeholder: options.placeholder, type: options.type, required: options.required ?? true }])
      return result && typeof result === 'object' ? result.value : null
    },
    form: async (options) => {
      const result = await open('form', options, options.fields)
      return result && typeof result === 'object' ? result : null
    },
    choose: async <T extends string>(options: Omit<ChoiceOptions, 'choices'> & { choices: Array<DialogChoice & { value: T }> }) => {
      const result = await open('choice', options, undefined, options.choices)
      return typeof result === 'string' ? result as T : null
    },
  }), [open])

  return <DialogContext.Provider value={api}>{children}{active && createPortal(<DialogPanel key={active.id} dialog={active} finish={(value) => finish(active.id, value)} />, document.body)}</DialogContext.Provider>
}

export function useDialogs(): DialogApi {
  const value = useContext(DialogContext)
  if (!value) throw new Error('useDialogs must be used within DialogProvider')
  return value
}
