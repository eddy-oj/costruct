import { Component, type ErrorInfo, type ReactNode } from 'react'

export class ErrorBoundary extends Component<{ children: ReactNode }, { error: Error | null }> {
  state = { error: null as Error | null }

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Application render failure', error, info)
  }

  render() {
    if (!this.state.error) return this.props.children
    return <main className="error-screen"><div><h1>Costruct needs to restart</h1><p>Your committed work is safe. Reload to reconnect to this board.</p><button className="primary-button" onClick={() => location.reload()}>Reload application</button></div></main>
  }
}
