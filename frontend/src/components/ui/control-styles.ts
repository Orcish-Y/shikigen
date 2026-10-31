import * as stylex from '@stylexjs/stylex';
import { theme } from '../../theme.stylex';

export const controlStyles = stylex.create({
  field: {
    width: '100%',
    minWidth: 0,
    borderWidth: 1,
    borderStyle: 'solid',
    borderColor: { default: theme['--border'], ':is([aria-invalid="true"])': theme['--danger'] },
    borderRadius: theme['--radius'],
    backgroundColor: theme['--canvas'],
    color: theme['--text-primary'],
    paddingInline: 12,
    fontSize: 14,
    lineHeight: '20px',
    cursor: { default: null, ':disabled': 'not-allowed' },
    opacity: { default: null, ':disabled': 0.5 },
    outline: { default: null, ':focus-visible': `2px solid ${theme['--accent']}` },
    outlineOffset: { default: null, ':focus-visible': 3 },
    '::placeholder': { color: theme['--muted'] },
  },
  input: { height: 36, paddingBlock: 4 },
  textarea: { display: 'block', minHeight: 48, paddingBlock: 8 },
  select: { minHeight: 34, paddingBlock: 4 },
});
