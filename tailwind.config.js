/** @type {import('tailwindcss').Config} */
module.exports = {
  content: [
    "./app/templates/**/*.html",
    "./app/static/js/**/*.js"
  ],
  theme: {
    extend: {
      colors: {
        'ivory':            '#F7F3EC',
        'pine':             '#16302B',
        'pine-dark':        '#0E201C',
        'charcoal':         '#2B2A28',
        'charcoal-light':   '#4A4844',
        'terracotta':       '#C85A32',
        'terracotta-hover': '#B04C28',
        'sage':             '#6B8F71',
        'sage-light':       '#EBF2EC',
        'stone':            '#DCD3C4',
        'surface':          '#FFFFFF',
        // Legacy aliases remapped to palette
        'deodar':           '#16302B',
        'deodar-light':     '#1E433C',
        'rust':             '#C85A32',
        'rust-light':       '#B04C28',
        'marigold':         '#C85A32',
        'marigold-light':   '#B04C28',
        'aipan':            '#C85A32',
        'slate-ink':        '#2B2A28',
        'mist':             '#F7F3EC',
        'mist-dark':        '#DCD3C4',
        'alpine':           '#6B8F71',
      },
      fontFamily: {
        serif: ['Fraunces', 'Georgia', 'serif'],
        sans:  ['Manrope', 'Inter', 'system-ui', 'sans-serif'],
      },
      boxShadow: {
        'card':       '0 2px 16px rgba(22, 48, 43, 0.06)',
        'card-hover': '0 8px 30px rgba(22, 48, 43, 0.12)',
        'hero':       '0 24px 60px rgba(22, 48, 43, 0.25)',
      },
      borderRadius: {
        'card': '16px',
      },
      animation: {
        'fade-up': 'fadeUp 0.6s ease-out forwards',
        'fade-in': 'fadeIn 0.35s ease-out forwards',
        'slide-right': 'slideRight 0.45s ease-out forwards',
      },
      keyframes: {
        fadeUp: {
          '0%': { opacity: '0', transform: 'translateY(24px)' },
          '100%': { opacity: '1', transform: 'translateY(0)' },
        },
        fadeIn: {
          '0%': { opacity: '0' },
          '100%': { opacity: '1' },
        },
        slideRight: {
          '0%': { opacity: '0', transform: 'translateX(-20px)' },
          '100%': { opacity: '1', transform: 'translateX(0)' },
        },
      },
    },
  },
  plugins: [],
};
