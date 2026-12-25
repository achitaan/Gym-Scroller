import { Component, type ReactNode } from "react";
import { Button, Notice } from "./index";

/** One broken screen must not take the app down. Remount by changing the key (the route). */
export class ErrorBoundary extends Component<{ children: ReactNode }, { failed: boolean }> {
  state = { failed: false };
  static getDerivedStateFromError() {
    return { failed: true };
  }
  render() {
    if (!this.state.failed) return this.props.children;
    return (
      <div className="page">
        <Notice tone="error" title="This screen stopped working" actions={<Button size="sm" onClick={() => location.reload()}>Reload</Button>}>
          Nothing you saved is lost. Reload to carry on.
        </Notice>
      </div>
    );
  }
}
