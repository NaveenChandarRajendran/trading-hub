// Catches a render error in one page so the rest of the app (sidebar, header) stays usable, and shows what broke
// instead of a blank screen. App.tsx wraps each page and keys it by the URL, so moving to another page resets it.
import { Component, type ErrorInfo, type ReactNode } from 'react';

interface State { error: Error | null }

export class ErrorBoundary extends Component<{ children: ReactNode; name?: string }, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error(`${this.props.name ?? 'Page'} crashed:`, error, info.componentStack);
  }

  render() {
    const { error } = this.state;
    if (!error) return this.props.children;
    return (
      <div className="ds">
        <div className="alert error" role="alert">
          <b>{this.props.name ?? 'This page'} hit an error and could not be shown.</b>
          <div className="muted">{error.message}</div>
          <p>
            <button type="button" className="btn" onClick={() => this.setState({ error: null })}>Try again</button>{' '}
            <button type="button" className="btn ghost" onClick={() => window.location.reload()}>Reload</button>
          </p>
        </div>
      </div>
    );
  }
}
