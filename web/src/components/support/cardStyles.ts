/** The type sizes and colours of the assistant's operation cards. */
import type { Theme } from '@mui/material';

export const text = { fontSize: 12.5 } as const;
export const soft = { fontSize: 12, color: 'var(--text-2)' } as const;
export const warn = { fontSize: 12, color: (theme: Theme) => (theme.palette.mode === 'light' ? '#b45309' : '#f59e0b') } as const;
export const button = { textTransform: 'none', fontSize: 13 } as const;
