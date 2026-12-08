import * as stylex from '@stylexjs/stylex';

// Stable names also serve existing document and third-party content styles.
export const theme = stylex.defineVars({
  '--canvas': '#fff',
  '--sidebar': '#f8fafc',
  '--hover': '#f1f5f9',
  '--border': '#e2e8f0',
  '--text-primary': '#0f172a',
  '--secondary': '#475569',
  '--muted': '#64748b',
  '--accent': '#4f46e5',
  '--accent-soft': '#eef2ff',
  '--danger': '#b91c1c',
  '--radius': '6px',
  '--panel-shadow': '-8px 0 24px #0002',
});
