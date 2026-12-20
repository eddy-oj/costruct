import { forwardRef, useEffect, useImperativeHandle, useRef } from 'react'
import Editor, { loader, type OnMount } from '@monaco-editor/react'
import * as monaco from 'monaco-editor/esm/vs/editor/editor.api'
import 'monaco-editor/esm/vs/editor/contrib/comment/browser/comment'
import 'monaco-editor/esm/vs/editor/contrib/find/browser/findController'
import 'monaco-editor/esm/vs/editor/contrib/folding/browser/folding'
import 'monaco-editor/esm/vs/editor/contrib/hover/browser/hoverContribution'
import 'monaco-editor/esm/vs/editor/contrib/indentation/browser/indentation'
import 'monaco-editor/esm/vs/editor/standalone/browser/quickAccess/standaloneCommandsQuickAccess'
import 'monaco-editor/esm/vs/editor/standalone/browser/quickAccess/standaloneGotoLineQuickAccess'
import 'monaco-editor/esm/vs/editor/standalone/browser/quickAccess/standaloneHelpQuickAccess'
import type { DbmlSourceDiagnostic, DbmlTabSelection } from './tabs'

loader.config({ monaco })

let languageRegistered = false

function registerDbmlLanguage() {
  if (languageRegistered) return
  languageRegistered = true
  monaco.languages.register({ id: 'dbml' })
  monaco.languages.setMonarchTokensProvider('dbml', {
    ignoreCase: true,
    tokenizer: {
      root: [
        [/\/\/.*$/, 'comment'],
        [/'''/, { token: 'string.quote', next: '@multilineString' }],
        [/'(?:\\.|[^'])*'/, 'string'],
        [/`(?:\\.|[^`])*`/, 'string'],
        [/\b(?:Project|Table|TablePartial|TableGroup|Enum|Ref|Refactor|Note|indexes|Index)\b/, 'keyword'],
        [/\b(?:pk|primary key|not null|null|unique|increment|default|note|ref|delete|update|color|headercolor|type)\b/, 'attribute.name'],
        [/#(?:[0-9a-f]{3}|[0-9a-f]{6})\b/, 'number.hex'],
        [/\b\d+(?:\.\d+)?\b/, 'number'],
        [/[{}[\](),:<>~-]/, 'delimiter'],
        [/[A-Za-z_][\w$]*/, 'identifier'],
      ],
      multilineString: [
        [/.*?'''/, { token: 'string.quote', next: '@pop' }],
        [/.+/, 'string'],
      ],
    },
  })
  monaco.languages.setLanguageConfiguration('dbml', {
    comments: { lineComment: '//' },
    brackets: [['{', '}'], ['[', ']'], ['(', ')']],
    autoClosingPairs: [
      { open: '{', close: '}' },
      { open: '[', close: ']' },
      { open: '(', close: ')' },
      { open: "'", close: "'" },
      { open: '`', close: '`' },
    ],
    surroundingPairs: [
      { open: '{', close: '}' },
      { open: '[', close: ']' },
      { open: '(', close: ')' },
      { open: "'", close: "'" },
      { open: '`', close: '`' },
    ],
  })
}

registerDbmlLanguage()

export interface DbmlMonacoEditorHandle {
  selection: () => DbmlTabSelection | null
  position: () => { lineNumber: number; column: number } | null
  reveal: (lineNumber: number, column?: number) => void
  focus: () => void
}

interface Props {
  value: string
  readOnly: boolean
  diagnostics: DbmlSourceDiagnostic[]
  onChange: (value: string) => void
  onRevealCanvasObject?: (lineNumber: number, column: number) => void
  onReady?: () => void
}

export const DbmlMonacoEditor = forwardRef<DbmlMonacoEditorHandle, Props>(function DbmlMonacoEditor({ value, readOnly, diagnostics, onChange, onRevealCanvasObject, onReady }, forwardedRef) {
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null)
  const revealCallbackRef = useRef(onRevealCanvasObject)
  revealCallbackRef.current = onRevealCanvasObject

  useEffect(() => {
    const editor = editorRef.current
    const model = editor?.getModel()
    if (!model) return
    monaco.editor.setModelMarkers(model, 'dbml', diagnostics.map((diagnostic) => ({
      severity: monaco.MarkerSeverity.Error,
      message: diagnostic.message,
      startLineNumber: diagnostic.startLineNumber,
      startColumn: diagnostic.startColumn || 1,
      endLineNumber: diagnostic.endLineNumber || diagnostic.startLineNumber,
      endColumn: diagnostic.endColumn || Math.max(2, (diagnostic.startColumn || 1) + 1),
    })))
  }, [diagnostics])

  useImperativeHandle(forwardedRef, () => ({
    selection: () => {
      const selection = editorRef.current?.getSelection()
      return selection ? {
        startLineNumber: selection.startLineNumber,
        startColumn: selection.startColumn,
        endLineNumber: selection.endLineNumber,
        endColumn: selection.endColumn,
      } : null
    },
    position: () => editorRef.current?.getPosition() || null,
    reveal: (lineNumber, column = 1) => {
      const editor = editorRef.current
      if (!editor) return
      editor.setPosition({ lineNumber, column })
      editor.revealPositionInCenter({ lineNumber, column })
      editor.focus()
    },
    focus: () => editorRef.current?.focus(),
  }), [])

  const onMount: OnMount = (editor) => {
    editorRef.current = editor
    editor.addAction({
      id: 'dbml-reveal-canvas-object',
      label: 'Reveal DBML object on canvas',
      keybindings: [monaco.KeyMod.CtrlCmd | monaco.KeyCode.F12],
      run: () => {
        const position = editor.getPosition()
        if (position) revealCallbackRef.current?.(position.lineNumber, position.column)
      },
    })
    onReady?.()
  }

  return <Editor
    height="100%"
    language="dbml"
    theme="vs-dark"
    value={value}
    onChange={(next) => onChange(next ?? '')}
    onMount={onMount}
    options={{
      readOnly,
      automaticLayout: true,
      fontFamily: 'ui-monospace, SFMono-Regular, Consolas, monospace',
      fontSize: 12,
      lineHeight: 19,
      minimap: { enabled: true },
      folding: true,
      glyphMargin: true,
      scrollBeyondLastLine: false,
      smoothScrolling: true,
      tabSize: 2,
      wordWrap: 'on',
      wrappingIndent: 'indent',
      wrappingStrategy: 'advanced',
      padding: { top: 12, bottom: 12 },
      renderValidationDecorations: 'on',
      ariaLabel: 'DBML source',
    }}
  />
})
