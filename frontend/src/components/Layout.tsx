import { Clock, ListChecks, Moon, ScanLine, Sun } from "lucide-react";
import type { ReactNode } from "react";
import type { Theme } from "../hooks/useTheme";
import type { HealthResponse, ScanSummary } from "../types/api";

export type NavTab = "scan" | "wishlists" | "history";

interface LayoutProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  theme: Theme;
  onToggleTheme: () => void;
  health: HealthResponse | null;
  wantedTotal: number;
  scanCount: number;
  activeScans: ScanSummary[];
  onJumpToActiveScan: (scanId: string) => void;
  children: ReactNode;
}

export function Layout({
  activeTab,
  onSelectTab,
  theme,
  onToggleTheme,
  health,
  wantedTotal,
  scanCount,
  activeScans,
  onJumpToActiveScan,
  children,
}: LayoutProps) {
  const primaryActive = activeScans[0];

  const navItems: { id: NavTab; label: string; count?: number; icon: typeof ScanLine }[] = [
    { id: "scan", label: "Scan", icon: ScanLine },
    { id: "wishlists", label: "Wishlists", count: wantedTotal, icon: ListChecks },
    { id: "history", label: "History", count: scanCount, icon: Clock },
  ];

  return (
    <div className="min-h-screen flex flex-col bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
      <header className="sticky top-0 z-30 h-14 border-b border-[var(--border-hairline)] bg-[var(--bg-surface)]/95 backdrop-blur-sm">
        <div className="mx-auto flex h-full max-w-[1440px] items-center justify-between px-4 sm:px-6">
          {/* Brand mark */}
          <button
            type="button"
            onClick={() => onSelectTab("scan")}
            className="flex items-center gap-2.5 text-left focus:outline-none group"
          >
            <span className="flex h-7 w-7 items-center justify-center border border-[var(--border-strong)] bg-[var(--accent-ink)] text-[var(--accent-ink-fg)]">
              <span className="h-2.5 w-2.5 border border-current" />
            </span>
            <span className="flex items-baseline gap-2">
              <span className="text-sm font-semibold tracking-[0.14em]">SMAC</span>
              <span className="hidden sm:inline font-mono-tabular text-[11px] uppercase tracking-[0.1em] text-[var(--ink-muted)]">
                Bottle Vision
              </span>
            </span>
          </button>

          {/* Architectural hairline tabs */}
          <nav className="flex h-full items-stretch gap-1 sm:gap-2" aria-label="Primary">
            {navItems.map((item) => {
              const Icon = item.icon;
              const isActive = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelectTab(item.id)}
                  className={`relative flex items-center gap-2 px-3 sm:px-4 text-xs sm:text-[13px] font-medium transition-colors ${
                    isActive
                      ? "text-[var(--ink-primary)]"
                      : "text-[var(--ink-muted)] hover:text-[var(--ink-primary)]"
                  }`}
                >
                  <Icon className="h-3.5 w-3.5 stroke-[1.75]" />
                  <span>{item.label}</span>
                  {typeof item.count === "number" && item.count > 0 && (
                    <span className="font-mono-tabular text-[11px] text-[var(--ink-muted)]">
                      {item.count}
                    </span>
                  )}
                  {isActive && (
                    <span className="absolute inset-x-0 bottom-0 h-[2px] bg-[var(--ink-primary)]" />
                  )}
                </button>
              );
            })}
          </nav>

          {/* Right status controls */}
          <div className="flex items-center gap-2.5">
            {primaryActive && (
              <button
                type="button"
                onClick={() => onJumpToActiveScan(primaryActive.id)}
                className="relative overflow-hidden flex items-center gap-2 border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-2.5 py-1 text-xs hover:border-[var(--border-strong)] transition-colors"
                title={primaryActive.progress_message}
              >
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--match-likely)] animate-pulse" />
                <span className="hidden md:inline text-[var(--ink-secondary)]">
                  {activeScans.length > 1
                    ? `${activeScans.length} scanning`
                    : primaryActive.status === "refining"
                      ? "Reading curved labels"
                      : primaryActive.status === "matching"
                        ? "Matching"
                        : "Scanning"}
                </span>
                <span className="font-mono-tabular text-[11px] text-[var(--ink-primary)]">
                  {primaryActive.progress_pct}%
                </span>
                <span className="absolute inset-x-0 bottom-0 h-[1.5px] bg-[var(--border-hairline)]">
                  <span
                    className="block h-full bg-[var(--ink-primary)] transition-all duration-300"
                    style={{ width: `${Math.max(8, primaryActive.progress_pct)}%` }}
                  />
                </span>
              </button>
            )}

            {health && (
              <div
                className="hidden lg:flex items-center gap-1.5 border border-[var(--border-hairline)] px-2.5 py-1 text-[11px] font-mono-tabular text-[var(--ink-secondary)]"
                title={
                  health.gemini_configured
                    ? `Gemini API connected (${health.model})`
                    : "GEMINI_API_KEY not set in backend/.env"
                }
              >
                <span
                  className={`h-1.5 w-1.5 rounded-full ${
                    health.gemini_configured ? "bg-[var(--match-exact)]" : "bg-[var(--match-likely)]"
                  }`}
                />
                <span>{health.gemini_configured ? health.model : "API key needed"}</span>
              </div>
            )}

            <button
              type="button"
              onClick={onToggleTheme}
              className="flex h-8 w-8 items-center justify-center border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] hover:border-[var(--border-strong)] hover:text-[var(--ink-primary)] transition-colors"
              aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
              title={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
            >
              {theme === "light" ? (
                <Moon className="h-3.5 w-3.5 stroke-[1.75]" />
              ) : (
                <Sun className="h-3.5 w-3.5 stroke-[1.75]" />
              )}
            </button>
          </div>
        </div>
      </header>

      <main className="flex-1">{children}</main>
    </div>
  );
}
