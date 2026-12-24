import { Component, type ErrorInfo, type ReactNode } from 'react';

type Props = {
  scope: string;
  onError?: (error: Error) => void;
  fallback?: ReactNode;
  children: ReactNode;
};

type State = { error: Error | null };

/**
 * Isolates rendering faults to a single panel, destination, or widget so a failing
 * extension or malformed payload can never blank out the Jaeger AI shell.
 */
export class ErrorBoundary extends Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidCatch(error: Error, _info: ErrorInfo): void {
    this.props.onError?.(error);
  }

  retry = (): void => {
    this.setState({ error: null });
  };

  render(): ReactNode {
    if (this.state.error) {
      if (this.props.fallback) return this.props.fallback;
      return (
        <div className="jg-error-boundary" role="alert">
          <strong>{this.props.scope} encountered an error</strong>
          <p>{this.state.error.message || 'An unexpected rendering failure occurred.'}</p>
          <button type="button" onClick={this.retry}>Retry view</button>
        </div>
      );
    }
    return this.props.children;
  }
}
