/** @type {import('tailwindcss').Config} */
export default {
  content: ['./src/**/*.{astro,html,js,jsx,md,ts,tsx}'],
  theme: {
    extend: {
      colors: {
        // tokens from design/DESIGN_PLAN.md — every value was contrast-measured
        ink: '#14171C',
        sink: '#101317', // deeper than ink: the sidebar rail
        panel: '#1B1F26',
        rule: '#2A3038',
        clay: '#E6E9ED',
        mute: '#8A94A3',
        signal: '#D9964A',
        pass: '#6E9E86',
        fail: '#C4645A',
      },
      fontFamily: {
        sans: ['Archivo', 'Helvetica Neue', 'Arial', 'sans-serif'],
        mono: ['"Plex Mono"', 'SFMono-Regular', 'ui-monospace', 'monospace'],
      },
      // a fluid display scale, so the workspace has real hierarchy instead of one body size
      fontSize: {
        '3xs': ['10px', { lineHeight: '1.4' }],
        '2xs': ['11px', { lineHeight: '1.45' }],
        xs: ['12.5px', { lineHeight: '1.5' }],
        sm: ['14px', { lineHeight: '1.55' }],
        base: ['16px', { lineHeight: '1.5' }],
        title: ['clamp(18px, 1.6vw, 22px)', { lineHeight: '1.25', letterSpacing: '-0.02em' }],
        display: ['clamp(26px, 3.4vw, 44px)', { lineHeight: '1.06', letterSpacing: '-0.035em' }],
        huge: ['clamp(40px, 6vw, 76px)', { lineHeight: '0.95', letterSpacing: '-0.04em' }],
      },
      borderRadius: { xs: '2px', sm: '3px' },
      boxShadow: {
        // one elevation only: the whole app has a single raised surface
        rail: '0 1px 0 0 rgba(0,0,0,0.4), 0 12px 32px -18px rgba(0,0,0,0.8)',
      },
      transitionTimingFunction: { out: 'cubic-bezier(0.23, 1, 0.32, 1)' },
    },
  },
  plugins: [],
};
