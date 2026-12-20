import { createContext, type ReactNode, useCallback, useContext, useLayoutEffect, useMemo, useState } from 'react'
import { createAppTheme, COSTRUCT_PALETTES, DEFAULT_APP_THEME, DEFAULT_BOARD_APPEARANCE, DEFAULT_THEME_PRIMARY, type AppTheme, type BoardAppearance, type ThemeMode, type ThemePrimary } from './costructTheme'

export const THEME_STORAGE_KEY = 'costruct-primary-theme'
export const THEME_MODE_STORAGE_KEY = 'costruct-theme-mode'
export const BOARD_APPEARANCE_STORAGE_KEY = 'costruct-board-appearance'

interface ThemeContextValue {
  primary: ThemePrimary
  setPrimary: (primary: ThemePrimary) => void
  mode: ThemeMode
  setMode: (mode: ThemeMode) => void
  boardAppearance: BoardAppearance
  setBoardAppearance: (appearance: BoardAppearance) => void
  theme: AppTheme
}

const ThemeContext = createContext<ThemeContextValue>({
  primary: DEFAULT_THEME_PRIMARY,
  setPrimary: () => undefined,
  mode: 'dark',
  setMode: () => undefined,
  boardAppearance: DEFAULT_BOARD_APPEARANCE.dark,
  setBoardAppearance: () => undefined,
  theme: DEFAULT_APP_THEME,
})

const storedPrimary = (): ThemePrimary => {
  try {
    const value = localStorage.getItem(THEME_STORAGE_KEY)
    return value && value in COSTRUCT_PALETTES ? value as ThemePrimary : DEFAULT_THEME_PRIMARY
  } catch {
    return DEFAULT_THEME_PRIMARY
  }
}

const storedMode = (): ThemeMode => {
  try { return localStorage.getItem(THEME_MODE_STORAGE_KEY) === 'light' ? 'light' : 'dark' }
  catch { return 'dark' }
}

const normalizeColour = (value: unknown, fallback: string) => typeof value === 'string' && /^#[0-9a-f]{6}$/i.test(value) ? value.toUpperCase() : fallback

const storedBoardAppearance = (mode: ThemeMode): BoardAppearance => {
  const fallback = DEFAULT_BOARD_APPEARANCE[mode]
  try {
    const value = JSON.parse(localStorage.getItem(BOARD_APPEARANCE_STORAGE_KEY) || '{}') as Partial<BoardAppearance>
    const storedEdgeHighlightColor = normalizeColour(value.edgeHighlightColor, fallback.edgeHighlightColor)
    return {
      background: normalizeColour(value.background, fallback.background),
      glow: typeof value.glow === 'boolean' ? value.glow : fallback.glow,
      glowColor: normalizeColour(value.glowColor, fallback.glowColor),
      edgeHighlightColor: ['#37D6FF', '#078EBA'].includes(storedEdgeHighlightColor) ? fallback.edgeHighlightColor : storedEdgeHighlightColor,
    }
  } catch { return fallback }
}

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [primary, setPrimary] = useState<ThemePrimary>(storedPrimary)
  const [mode, setModeState] = useState<ThemeMode>(storedMode)
  const [boardAppearance, setBoardAppearance] = useState<BoardAppearance>(() => storedBoardAppearance(storedMode()))
  const setMode = useCallback((nextMode: ThemeMode) => {
    setBoardAppearance((current) => {
      const currentDefaults = DEFAULT_BOARD_APPEARANCE[mode]
      const nextDefaults = DEFAULT_BOARD_APPEARANCE[nextMode]
      return {
        ...current,
        background: current.background.toUpperCase() === currentDefaults.background.toUpperCase() ? nextDefaults.background : current.background,
        glowColor: current.glowColor.toUpperCase() === currentDefaults.glowColor.toUpperCase() ? nextDefaults.glowColor : current.glowColor,
        edgeHighlightColor: current.edgeHighlightColor.toUpperCase() === currentDefaults.edgeHighlightColor.toUpperCase() ? nextDefaults.edgeHighlightColor : current.edgeHighlightColor,
      }
    })
    setModeState(nextMode)
  }, [mode])
  const theme = useMemo(() => createAppTheme(primary, mode, boardAppearance), [primary, mode, boardAppearance])

  useLayoutEffect(() => {
    const root = document.documentElement
    root.dataset.themePrimary = theme.key
    root.dataset.themeMode = theme.mode
    root.style.colorScheme = theme.mode
    for (const [property, value] of Object.entries(theme.cssVariables)) root.style.setProperty(property, value)
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme.key)
      localStorage.setItem(THEME_MODE_STORAGE_KEY, theme.mode)
      localStorage.setItem(BOARD_APPEARANCE_STORAGE_KEY, JSON.stringify(boardAppearance))
    } catch { /* Preferences remain in-memory when storage is unavailable. */ }
  }, [boardAppearance, theme])

  const value = useMemo(() => ({ primary, setPrimary, mode, setMode, boardAppearance, setBoardAppearance, theme }), [primary, mode, setMode, boardAppearance, theme])
  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>
}

export const useTheme = () => useContext(ThemeContext)
