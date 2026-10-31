// Adapted from shadcn/ui; provenance: frontend/component-libraries.md.
import type { ComponentProps } from 'react';
import * as stylex from '@stylexjs/stylex';
import type { StyleXStyles } from '@stylexjs/stylex';
import { theme } from '../../theme.stylex';

const buttonStyles = stylex.create({
  root: {
    display: 'inline-flex',
    flexShrink: 0,
    alignItems: 'center',
    justifyContent: 'center',
    gap: 6,
    borderWidth: 1,
    borderStyle: 'solid',
    borderColor: { default: 'transparent', ':is([aria-invalid="true"])': theme['--danger'] },
    borderRadius: theme['--radius'],
    fontSize: 14,
    fontWeight: 500,
    lineHeight: '20px',
    whiteSpace: 'nowrap',
    cursor: { default: 'pointer', ':disabled': 'not-allowed' },
    opacity: { default: 1, ':disabled': 0.5 },
    transitionProperty: 'background-color, color, border-color',
    transitionDuration: '150ms',
    outline: { default: null, ':focus-visible': `2px solid ${theme['--accent']}` },
    outlineOffset: { default: null, ':focus-visible': 3 },
  },
  primary: {
    backgroundColor: { default: theme['--accent'], ':hover': '#4338ca' },
    color: theme['--canvas'],
  },
  destructive: {
    backgroundColor: { default: theme['--danger'], ':hover': '#991b1b' },
    color: theme['--canvas'],
  },
  outline: {
    borderColor: theme['--border'],
    backgroundColor: { default: theme['--canvas'], ':hover': theme['--hover'] },
    color: theme['--text-primary'],
  },
  secondary: {
    backgroundColor: { default: theme['--sidebar'], ':hover': theme['--hover'] },
    color: theme['--secondary'],
  },
  ghost: {
    backgroundColor: { default: 'transparent', ':hover': theme['--hover'] },
    color: theme['--text-primary'],
  },
  link: {
    backgroundColor: 'transparent',
    color: theme['--accent'],
    textUnderlineOffset: 4,
    textDecorationLine: { default: 'none', ':hover': 'underline' },
  },
});

const buttonSizes = stylex.create({
  default: { height: 36, paddingInline: 12, paddingBlock: 8 },
  xs: { height: 24, gap: 4, paddingInline: 8, paddingBlock: 0, fontSize: 12, '--button-icon-size': '12px' },
  sm: { height: 32, paddingInline: 12, paddingBlock: 0, fontSize: 12 },
  lg: { height: 40, paddingInline: 24, paddingBlock: 8 },
  icon: { width: 36, height: 36, padding: 0 },
  'icon-xs': { width: 24, height: 24, padding: 0, '--button-icon-size': '12px' },
  'icon-sm': { width: 32, height: 32, padding: 0 },
  'icon-lg': { width: 40, height: 40, padding: 0 },
});

type ButtonVariant = 'default' | 'destructive' | 'outline' | 'secondary' | 'ghost' | 'link';
type ButtonProps = ComponentProps<'button'> & {
  variant?: ButtonVariant;
  size?: keyof typeof buttonSizes;
  xstyle?: StyleXStyles;
};

export function Button({ className, variant = 'default', size = 'default', xstyle, ...props }: ButtonProps) {
  const buttonProps = stylex.props(buttonStyles.root,
    buttonStyles[variant === 'default' ? 'primary' : variant], buttonSizes[size], xstyle);
  return <button data-slot="button" data-variant={variant} data-size={size} {...props} {...buttonProps}
    className={[buttonProps.className, className].filter(Boolean).join(' ')} />;
}
