import { Clock, ListChecks, Moon, Plus, ScanLine, Sun } from "lucide-react";
import type { ReactNode } from "react";
import type { Theme } from "../hooks/useTheme";
import type { ScanSummary } from "../types/api";

export type NavTab = "scan" | "wishlists" | "history";

interface LayoutProps {
  activeTab: NavTab;
  onSelectTab: (tab: NavTab) => void;
  theme: Theme;
  onToggleTheme: () => void;
  wantedTotal: number;
  scanCount: number;
  activeScans: ScanSummary[];
  showNewScanButton?: boolean;
  onNewScan?: () => void;
  onJumpToActiveScan: (scanId: string) => void;
  children: ReactNode;
}

export function Layout({
  activeTab,
  onSelectTab,
  theme,
  onToggleTheme,
  wantedTotal,
  scanCount,
  activeScans,
  showNewScanButton = false,
  onNewScan,
  onJumpToActiveScan,
  children,
}: LayoutProps) {
  const primaryActive = activeScans[0];

  const navItems: { id: NavTab; label: string; count?: number; icon: typeof ScanLine }[] = [
    { id: "scan", label: "Scan", icon: ScanLine },
    { id: "wishlists", label: "Wishlists", count: wantedTotal, icon: ListChecks },
    { id: "history", label: "History", count: scanCount, icon: Clock },
  ];

  const handleBrandClick = () => {
    if (onNewScan) {
      onNewScan();
    } else {
      onSelectTab("scan");
    }
  };

  return (
    <div className="min-h-dvh flex flex-col bg-[var(--bg-canvas)] text-[var(--ink-primary)]">
      <header className="sticky top-0 z-30 h-14 shrink-0 border-b border-[var(--border-hairline)] bg-[var(--bg-deep)]">
        <div className="flex h-full w-full items-center justify-between gap-4 px-4 sm:px-6">
          {/* Left: Flat rangefinder mark + SMAC wordmark */}
          <button
            type="button"
            onClick={handleBrandClick}
            className="flex h-8 items-center gap-2 rounded-lg px-2 -ml-2 text-left text-[var(--ink-primary)] transition-colors duration-150 ease-unslop hover:bg-[var(--bg-elevated)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] cursor-pointer"
            title="Start a new shelf scan"
          >
            <svg
              aria-hidden="true"
              viewBox="0 0 16 16"
              fill="none"
              className="h-4 w-4 shrink-0 text-[var(--ink-primary)]"
            >
              <path
                d="M2 5.5V2h3.5M10.5 2H14v3.5M14 10.5V14h-3.5M5.5 14H2v-3.5"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="square"
              />
              <circle cx="8" cy="8" r="1.5" fill="var(--accent-brass)" />
            </svg>
            <span className="text-base font-semibold tracking-[-0.01em] leading-none">
              SMAC
            </span>
          </button>

          {/* Center: Quiet segmented control navigation */}
          <nav
            className="flex items-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] p-0.5 gap-0.5"
            aria-label="Primary"
          >
            {navItems.map((item) => {
              const Icon = item.icon;
              const isActive = activeTab === item.id;
              return (
                <button
                  key={item.id}
                  type="button"
                  onClick={() => onSelectTab(item.id)}
                  aria-current={isActive ? "page" : undefined}
                  className={`flex h-8 items-center gap-2 rounded-[6px] px-3 text-sm transition-colors duration-150 ease-unslop cursor-pointer focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] ${
                    isActive
                      ? "bg-[var(--bg-elevated)] font-medium text-[var(--ink-primary)] shadow-[var(--highlight-top)]"
                      : "font-normal text-[var(--ink-secondary)] hover:text-[var(--ink-primary)]"
                  }`}
                >
                  <Icon
                    strokeWidth={1.5}
                    className={`h-4 w-4 shrink-0 ${
                      isActive ? "text-[var(--ink-secondary)]" : "text-[var(--ink-muted)]"
                    }`}
                  />
                  <span>{item.label}</span>
                  {typeof item.count === "number" && item.count > 0 && (
                    <span className="font-mono text-xs leading-none text-[var(--ink-muted)]">
                      {item.count}
                    </span>
                  )}
                </button>
              );
            })}
          </nav>

          {/* Right: Live scan indicator, New scan action, theme toggle */}
          <div className="flex items-center gap-2">
            {primaryActive && (
              <button
                type="button"
                onClick={() => onJumpToActiveScan(primaryActive.id)}
                className="flex h-8 items-center gap-2 rounded-lg border border-[var(--accent-brass-border)] bg-[var(--accent-brass-soft)] px-3 text-xs font-medium text-[var(--ink-primary)] transition-colors duration-150 ease-unslop hover:bg-[var(--bg-elevated)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] cursor-pointer"
                title={primaryActive.progress_message}
              >
                <span className="h-2 w-2 rounded-full bg-[var(--accent-brass)] animate-cellar-breathe" />
                <span className="hidden sm:inline">
                  {activeScans.length > 1 ? `${activeScans.length} scanning` : "Scanning"}
                </span>
                <span className="font-mono text-xs text-[var(--accent-brass)]">
                  {primaryActive.progress_pct}%
                </span>
              </button>
            )}

            {showNewScanButton && onNewScan && (
              <button
                type="button"
                onClick={onNewScan}
                aria-label="New scan"
                title="New scan"
                className="flex h-8 items-center gap-2 rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] px-3 text-xs font-medium text-[var(--ink-primary)] transition-[background-color,border-color,color,transform] duration-150 ease-unslop hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)] active:scale-[0.98] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] cursor-pointer"
              >
                <Plus strokeWidth={1.5} className="h-4 w-4 shrink-0 text-[var(--ink-secondary)]" />
                <span className="hidden sm:inline">New scan</span>
              </button>
            )}

            <button
              type="button"
              onClick={onToggleTheme}
              className="flex h-8 w-8 items-center justify-center rounded-lg border border-[var(--border-hairline)] bg-[var(--bg-surface)] text-[var(--ink-secondary)] transition-colors duration-150 ease-unslop hover:border-[var(--border-strong)] hover:bg-[var(--bg-elevated)] hover:text-[var(--ink-primary)] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--ink-secondary)] cursor-pointer"
              aria-label={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
              title={`Switch to ${theme === "light" ? "dark" : "light"} theme`}
            >
              {theme === "light" ? (
                <Moon strokeWidth={1.5} className="h-4 w-4" />
              ) : (
                <Sun strokeWidth={1.5} className="h-4 w-4" />
              )}
            </button>
          </div>
        </div>
      </header>

      <main className="flex-1 flex flex-col min-h-0">{children}</main>
    </div>
  );
}
