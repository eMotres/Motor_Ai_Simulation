import { createTheme, type Theme, type PaletteMode } from '@mui/material';

/* Design tokens shared with the aerostator.com (eMotres) site.
   Light values mirror eMotres/src/app/globals.css; dark values are the
   app's original palette.  Keep in sync with the CSS vars in index.css. */
const TOKENS = {
  light: {
    brand: '#2563eb',
    brandDark: '#1d4ed8',
    appBg: '#f7f6f3',
    panel: '#ffffff',
    line: '#e2e0dc',
    text0: '#0d0d0d',
    text2: '#44443f',
  },
  dark: {
    brand: '#3b82f6',
    brandDark: '#2563eb',
    // NOTE: real hex, NOT var(--...) — MUI computes alpha/contrast from these.
    appBg: '#0f172a',
    panel: '#1e293b',
    line: '#334155',
    text0: '#f1f5f9',
    text2: '#94a3b8',
  },
} as const;

export type AppMode = PaletteMode;

/** THE input style of the application (owner 2026-11-30: «окошки для ввода … должны быть одинаковый везде», the model is the min / max / step fields of the
 *  sweep-range cards).  One setting here styles every MUI TextField / Select / OutlinedInput in both themes: a low field (12 px text, 4 px x 8 px
 *  padding), the small label on the border, the theme's radius and focus ring.  A screen does NOT restyle a field (no `fontSize` / `padding` / `size="medium"`
 *  on it - web/src/lib/__tests__/fieldStyle.test.mjs fails the production, admin and take screens that do); it only sets a width. */
export const FIELD_STYLE = {
  fontSize: 12,            // px of the text in the box; the label on the border keeps the theme's 12 px (0.75 x 16)
  paddingY: 4,             // px
  paddingX: 8,             // px
  selectPaddingRight: 24,  // px, room for the arrow (a value is shown in full: give the select a width, not a smaller font)
  menuFontSize: 12,        // px of the items of a select's list
  menuItemMinHeight: 28,   // px
} as const;

const MODE_KEY = 'app.themeMode';

export function loadThemeMode(): AppMode {
  try {
    const v = localStorage.getItem(MODE_KEY);
    if (v === 'light' || v === 'dark') return v;
  } catch { /* default */ }
  return 'light';
}

export function saveThemeMode(mode: AppMode) {
  try { localStorage.setItem(MODE_KEY, mode); } catch { /* non-fatal */ }
  // CSS vars in index.css key off this attribute — flip it with the theme.
  document.documentElement.dataset.theme = mode;
}

export function buildAppTheme(mode: AppMode): Theme {
  const t = TOKENS[mode];
  return createTheme({
    palette: {
      mode,
      primary: { main: t.brand, dark: t.brandDark },
      secondary: { main: '#10b981' },
      background: { default: t.appBg, paper: t.panel },
      divider: t.line,
      ...(mode === 'light'
        ? {
            text: { primary: t.text0, secondary: t.text2 },
          }
        : {}),
    },
    typography: {
      fontFamily: '"Inter", "Roboto", "Helvetica", "Arial", "PingFang SC", "Microsoft YaHei", "Noto Sans SC", sans-serif',
    },
    shape: { borderRadius: 8 },
    components: {
      MuiTextField: { defaultProps: { variant: 'outlined', size: 'small' } },
      // The ONE input style (FIELD_STYLE).  The font size is set on the input element and NOT on the root, so the notch of the outline keeps matching the
      // label (the notch is sized from the root font).
      MuiOutlinedInput: {
        styleOverrides: {
          input: { fontSize: FIELD_STYLE.fontSize, padding: `${FIELD_STYLE.paddingY}px ${FIELD_STYLE.paddingX}px` },
          inputMultiline: { padding: 0 },
          multiline: { padding: `${FIELD_STYLE.paddingY}px ${FIELD_STYLE.paddingX}px` },
          adornedStart: { paddingLeft: FIELD_STYLE.paddingX },
          adornedEnd: { paddingRight: FIELD_STYLE.paddingX },
        },
      },
      MuiInputLabel: {
        styleOverrides: {
          // a label that is not on the border yet (an empty field) is as small as the text it sits in
          root: {
            '&.MuiInputLabel-outlined.MuiInputLabel-sizeSmall:not(.MuiInputLabel-shrink)': {
              fontSize: FIELD_STYLE.fontSize, transform: `translate(${FIELD_STYLE.paddingX + 1}px, ${FIELD_STYLE.paddingY + 3}px) scale(1)`,
            },
          },
        },
      },
      MuiSelect: {
        defaultProps: { size: 'small', MenuProps: { slotProps: { list: { dense: true } } } },
        styleOverrides: {
          select: { fontSize: FIELD_STYLE.fontSize, padding: `${FIELD_STYLE.paddingY}px ${FIELD_STYLE.selectPaddingRight}px ${FIELD_STYLE.paddingY}px ${FIELD_STYLE.paddingX}px`,
                    '&.MuiSelect-select': { paddingRight: FIELD_STYLE.selectPaddingRight } },
          icon: { fontSize: 18, right: 4 },
        },
      },
      MuiMenuItem: { styleOverrides: { root: { '[role="listbox"] &, .MuiMenu-list.MuiList-dense &': { fontSize: FIELD_STYLE.menuFontSize, minHeight: FIELD_STYLE.menuItemMinHeight } } } },
      MuiSlider: { styleOverrides: { root: { color: t.brand } } },
      MuiAppBar: {
        styleOverrides: {
          root: {
            backgroundColor: t.panel,
            color: t.text0,
            borderBottom: `1px solid ${t.line}`,
            boxShadow: 'none',
          },
        },
      },
      MuiPaper: {
        styleOverrides: {
          root: mode === 'light'
            ? { border: `1px solid ${t.line}`, boxShadow: 'none' }
            : {},
        },
      },
    },
  });
}
