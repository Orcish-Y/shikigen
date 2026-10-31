// shadcn/ui new-york-v4; source and local adaptations: frontend/component-libraries.md.
import type { ComponentProps } from "react";
import * as stylex from '@stylexjs/stylex';
import type { StyleXStyles } from '@stylexjs/stylex';
import { controlStyles } from './control-styles';

function Input({ className, type, xstyle, ...props }: ComponentProps<"input"> & { xstyle?: StyleXStyles }) {
  const fieldProps = stylex.props(controlStyles.field, controlStyles.input, xstyle);
  return (
    <input type={type} data-slot="input" {...props} {...fieldProps}
      className={[fieldProps.className, className].filter(Boolean).join(' ')} />
  );
}

export { Input };
