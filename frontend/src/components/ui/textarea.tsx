// shadcn/ui new-york-v4; source and local adaptations: frontend/component-libraries.md.
import type { ComponentProps } from "react";
import * as stylex from '@stylexjs/stylex';
import type { StyleXStyles } from '@stylexjs/stylex';
import { controlStyles } from './control-styles';

function Textarea({ className, xstyle, ...props }: ComponentProps<"textarea"> & { xstyle?: StyleXStyles }) {
  const fieldProps = stylex.props(controlStyles.field, controlStyles.textarea, xstyle);
  return (
    <textarea data-slot="textarea" {...props} {...fieldProps}
      className={[fieldProps.className, className].filter(Boolean).join(' ')} />
  );
}

export { Textarea };
