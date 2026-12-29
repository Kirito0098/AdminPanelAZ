@tailwind base;
@tailwind components;
@tailwind utilities;

/* Inter (SIL OFL 1.1), вариативный. Файлы свои: CSP не пускает внешние шрифты. */
@font-face {
  font-family: 'Inter';
  font-weight: 100 900;
  font-display: swap;
  src: url('./fonts/inter-latin.woff2') format('woff2');
  unicode-range: U+0000-03FF, U+2000-22FF;
}

@font-face {
  font-family: 'Inter';
  font-weight: 100 900;
  font-display: swap;
  src: url('./fonts/inter-cyrillic.woff2') format('woff2');
  unicode-range: U+0400-052F;
}

@layer base {
  :root {
    --background: 240 10% 97%;
    --foreground: 240 8% 11%;
    --card: 0 0% 100%;
    --card-foreground: 240 8% 11%;
    --popover: 0 0% 100%;
    --popover-foreground: 240 8% 11%;
    --primary: 20 90% 38%;
    --primary-foreground: 0 0% 100%;
    --secondary: 240 6% 93%;
    --secondary-foreground: 240 8% 11%;
    --muted: 240 6% 93%;
    --muted-foreground: 240 5% 39%;
    --accent: 24 70% 94%;
    --accent-foreground: 20 90% 33%;
    --destructive: 0 84% 48%;
    /* Красный текст отдельно от заливки кнопок: читается и на подложке 10 %. */
    --destructive-text: 0 78% 40%;
    --destructive-foreground: 0 0% 100%;
    /* Успех: текст на 12–15 % подложке того же цвета остаётся >= 4.5:1. */
    --success: 155 90% 22%;
    --border: 240 6% 87%;
    --input: 240 6% 84%;
    --ring: 20 90% 45%;
    --radius: 0.625rem;
    --scrollbar-size: 8px;
    --scrollbar-track: transparent;
    --scrollbar-thumb: 215 16% 47% / 0.28;
    --scrollbar-thumb-hover: 20 90% 45% / 0.55;
    --safe-top: env(safe-area-inset-top, 0px);
    --safe-bottom: env(safe-area-inset-bottom, 0px);
    /* Native widgets (date pickers, scrollbars) follow the panel theme. */
    color-scheme: light;
  }

  .dark {
    --background: 240 6% 6.5%;
    --foreground: 240 11% 95%;
    --card: 240 6% 10%;
    --card-foreground: 240 11% 95%;
    --popover: 240 6% 12.5%;
    --popover-foreground: 240 11% 95%;
    --primary: 22 100% 62%;
    --primary-foreground: 21 70% 7%;
    --secondary: 240 5% 16%;
    --secondary-foreground: 240 11% 95%;
    --muted: 240 5% 15%;
    --muted-foreground: 240 5% 66%;
    --accent: 240 5% 17%;
    --accent-foreground: 240 11% 97%;
    --destructive: 0 62% 50%;
    --destructive-text: 0 90% 71%;
    --destructive-foreground: 210 20% 96%;
    --success: 151 60% 62%;
    --border: 240 4% 19%;
    --input: 240 4% 23%;
    --ring: 22 100% 62%;
    --scrollbar-thumb: 240 5% 60% / 0.22;
    --scrollbar-thumb-hover: 22 100% 62% / 0.6;
    color-scheme: dark;
  }

  * {
    @apply border-border;
    scrollbar-width: thin;
    scrollbar-color: hsl(var(--scrollbar-thumb)) var(--scrollbar-track);
  }

  *::-webkit-scrollbar {
    width: var(--scrollbar-size);
    height: var(--scrollbar-size);
  }

  *::-webkit-scrollbar-track {
    background: var(--scrollbar-track);
  }

  *::-webkit-scrollbar-thumb {
    background-color: hsl(var(--scrollbar-thumb));
    border-radius: 999px;
    border: 2px solid transparent;
    background-clip: padding-box;
  }

  *::-webkit-scrollbar-thumb:hover {
    background-color: hsl(var(--scrollbar-thumb-hover));
  }

  *::-webkit-scrollbar-corner {
    background: transparent;
  }

  body {
    @apply bg-background text-foreground antialiased;
    font-family: Inter, system-ui, -apple-system, 'Segoe UI', Roboto, sans-serif;
    font-variant-numeric: tabular-nums;
    letter-spacing: -0.011em;
  }
}

@media (prefers-reduced-motion: reduce) {
  .animate-in,
  .animate-out,
  .animate-pulse,
  .animate-ping,
  .animate-bounce {
    animation-duration: 0.01ms !important;
    animation-iteration-count: 1 !important;
  }

  .animate-spin {
    animation-duration: 3s !important;
  }
}

@layer utilities {
  .mono {
    font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
  }

  .pt-safe {
    padding-top: var(--safe-top);
  }

  .pb-safe {
    padding-bottom: calc(1rem + var(--safe-bottom));
  }

}

@media (orientation: landscape) and (max-height: 500px) {
  .orientation-compact-tabs-list {
    height: 2rem;
    padding: 0.125rem;
  }

  .orientation-compact-tabs-trigger {
    padding-top: 0.25rem;
    padding-bottom: 0.25rem;
    font-size: 0.75rem;
    line-height: 1rem;
  }

  .orientation-compact-header {
    height: auto;
    min-height: 2.5rem;
    padding-top: calc(0.25rem + var(--safe-top));
    padding-bottom: 0.25rem;
  }

  .orientation-compact-header-subtitle {
    display: none;
  }

  .orientation-compact-settings-page {
    gap: 0.75rem;
  }

  .orientation-compact-settings-section {
    gap: 0.5rem;
  }



  /* Mobile/desktop sidebar: free vertical space for nav links */
  .orientation-compact-sidebar-header {
    padding-top: 0.5rem;
    padding-bottom: 0.5rem;
  }

  .orientation-compact-sidebar-brand-icon {
    height: 2rem;
    width: 2rem;
    border-radius: 0.5rem;
  }

  .orientation-compact-sidebar-brand-icon svg {
    width: 1rem;
    height: 1rem;
  }

  .orientation-compact-sidebar-brand-sub {
    display: none;
  }

  .orientation-compact-sidebar-nav {
    padding-top: 0.25rem;
    padding-bottom: 0.25rem;
  }

  .orientation-compact-sidebar-nav .orientation-compact-sidebar-group-label {
    padding-top: 0.35rem;
    padding-bottom: 0.15rem;
  }

  .orientation-compact-sidebar-link {
    gap: 0.5rem;
    padding-top: 0.25rem;
    padding-bottom: 0.25rem;
  }

  .orientation-compact-sidebar-link-icon {
    height: 1.75rem;
    width: 1.75rem;
  }

  .orientation-compact-sidebar-link-icon svg {
    width: 0.875rem;
    height: 0.875rem;
  }

  .orientation-compact-sidebar-footer {
    padding: 0.5rem;
    padding-bottom: calc(0.5rem + var(--safe-bottom));
  }

  .orientation-compact-sidebar-footer-stack {
    display: none;
  }

  .orientation-compact-sidebar-footer-inline {
    display: flex;
  }

  .orientation-compact-sidebar-sheet {
    width: min(20rem, 70vw) !important;
    max-width: min(20rem, 70vw) !important;
  }
}

/* Recharts hover: полоса/линия по времени и точки на сериях */
.recharts-tooltip-cursor {
  fill: hsl(var(--primary) / 0.08) !important;
  stroke: hsl(var(--muted-foreground) / 0.4) !important;
  stroke-width: 1 !important;
}

.recharts-active-dot {
  stroke: hsl(var(--background)) !important;
  stroke-width: 2 !important;
}

.recharts-default-tooltip {
  background-color: hsl(var(--popover)) !important;
  border: 1px solid hsl(var(--border)) !important;
  border-radius: 8px !important;
  box-shadow: 0 4px 12px rgb(0 0 0 / 0.25);
}

.recharts-default-tooltip .recharts-tooltip-label,
.recharts-default-tooltip .recharts-tooltip-item-name,
.recharts-default-tooltip .recharts-tooltip-item-value,
.recharts-default-tooltip .recharts-tooltip-item-separator {
  color: hsl(var(--popover-foreground)) !important;
  font-size: 12px;
}

.recharts-tooltip-wrapper {
  outline: none !important;
  z-index: 50;
}

.recharts-legend-wrapper {
  font-size: 12px;
}

/* Radix Select viewport scrollbar hide (mirrors runtime <style> when nonce is passed). */
[data-radix-select-viewport] {
  scrollbar-width: none;
  -ms-overflow-style: none;
  -webkit-overflow-scrolling: touch;
}

[data-radix-select-viewport]::-webkit-scrollbar {
  display: none;
}

.monitoring-chart-panel {
  min-height: 220px;
}


.chart-responsive[data-h='180'] {
  height: 180px;
}

.chart-responsive[data-h='220'] {
  height: 220px;
}

.chart-responsive[data-h='240'] {
  height: 240px;
}

.chart-responsive[data-h='260'] {
  height: 260px;
}

.chart-responsive[data-h='280'] {
  height: 280px;
}

.chart-responsive[data-h='300'] {
  height: 300px;
}

.monitoring-row-wg {
  background-color: rgb(209 67 67 / 0.05);
}
.monitoring-row-awg2 {
  background-color: rgb(79 127 191 / 0.05);
}

.monitoring-slice-dot-0 {
  background-color: hsl(187, 72%, 45%);
}

.monitoring-slice-dot-1 {
  background-color: hsl(142, 71%, 45%);
}

.monitoring-slice-dot-2 {
  background-color: hsl(217, 33%, 55%);
}

.monitoring-slice-dot-3 {
  background-color: hsl(38, 92%, 50%);
}

.monitoring-slice-dot-4 {
  background-color: hsl(280, 65%, 55%);
}

.monitoring-slice-dot-5 {
  background-color: hsl(0, 72%, 58%);
}

.monitoring-slice-dot-6 {
  background-color: hsl(210, 16%, 46%);
}
