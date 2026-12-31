import { Component, type ErrorInfo, type ReactNode } from "react";

interface ErrorBoundaryState {
  hasError: boolean;
  message: string;
}

/**
 * Top-level React error boundary preventing blank white screens on corrupt state or render faults.
 */
export class ErrorBoundary extends Component<{ children: ReactNode }, ErrorBoundaryState> {
  state: ErrorBoundaryState = { hasError: false, message: "" };

  static getDerivedStateFromError(error: Error): ErrorBoundaryState {
    return {
      hasError: true,
      message: error.message || "Непредвиденная ошибка интерфейса.",
    };
  }

  componentDidCatch(_error: Error, _info: ErrorInfo): void {
    // Error details stay client-side; zero external telemetry/CDN calls.
  }

  private handleReload = (): void => {
    window.location.reload();
  };

  private handleResetAndReload = (): void => {
    try {
      window.localStorage.removeItem("anomalydesk.sandbox.v1");
    } catch {
      // Ignore storage access restrictions
    }
    window.location.reload();
  };

  render(): ReactNode {
    if (!this.state.hasError) {
      return this.props.children;
    }

    return (
      <main className="flex min-h-screen items-center justify-center bg-[#F4F3EF] px-4 py-8 text-[#141413]">
        <div className="w-full max-w-md border border-[#C9C6BC] bg-white p-6 space-y-4">
          <div className="space-y-1">
            <p className="ml-kicker text-[#B42318]">Сбой отображения</p>
            <h1 className="text-[18px] font-bold leading-snug text-[#141413]">
              Не удалось отрисовать интерфейс AnomalyDesk
            </h1>
          </div>
          <p className="text-[13px] leading-relaxed text-[#52504A]">
            Попробуйте обновить страницу. Если проблема возникла из-за повреждённого локального
            состояния песочницы, сбросьте его и начните заново — серверные данные не затронуты.
          </p>
          {this.state.message && (
            <p className="border border-[#E2E0D8] bg-[#F8F7F3] px-3 py-2 font-mono text-[11px] text-[#52504A] break-words">
              {this.state.message}
            </p>
          )}
          <div className="flex flex-wrap items-center gap-2 pt-1">
            <button type="button" onClick={this.handleReload} className="ml-btn ml-btn-primary">
              Обновить страницу
            </button>
            <button
              type="button"
              onClick={this.handleResetAndReload}
              className="ml-btn ml-btn-ghost"
            >
              Сбросить локальную сессию
            </button>
          </div>
        </div>
      </main>
    );
  }
}
