// Adapted from Vercel AI Elements, Apache-2.0, Copyright 2023 Vercel, Inc.
// Source: 6a9d5b1822ffb10bba4bd97175f01edd7d8651cd/packages/elements/src/message.tsx.
// Local changes: StyleX, semantic article, existing avatar layout, and the project's
// Markdown engine instead of Streamdown. See frontend/component-libraries.md.
import { createContext, memo, useContext, type ComponentProps } from 'react';
import Markdown from 'react-markdown';
import * as stylex from '@stylexjs/stylex';
import type { StyleXStyles } from '@stylexjs/stylex';
import { Button } from '../ui/button';
import { theme } from '../../theme.stylex';

const messageStyles = stylex.create({
  message: {
    display: 'flex', alignItems: 'flex-start', gap: 12, width: '100%',
    minWidth: 0, marginBottom: {default: 24, ':last-child': 0},
  },
  content: {flex: 1, minWidth: 0, maxWidth: '100%'},
  response: {minWidth: 0, overflowWrap: 'anywhere'},
  actions: {display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: 4},
  action: {
    minHeight: 44, height: 'auto', paddingBlock: 4, paddingInline: 6,
    fontWeight: 400, color: theme['--muted'], whiteSpace: 'normal',
  },
});

type StyledProps<Tag extends 'article' | 'div'> = ComponentProps<Tag> & {xstyle?: StyleXStyles};
export type MessageRole = 'user' | 'assistant' | 'tool' | 'system';
const MessageRoleContext = createContext<MessageRole>('assistant');

export type MessageProps = StyledProps<'article'> & {from: MessageRole};
export function Message({from, className, xstyle, ...props}: MessageProps) {
  const presentation = stylex.props(messageStyles.message, xstyle);
  return <MessageRoleContext.Provider value={from}>
    <article {...props} {...presentation} data-slot="message" data-role={from}
      className={[presentation.className, 'message', from, className].filter(Boolean).join(' ')} />
  </MessageRoleContext.Provider>;
}

export type MessageContentProps = StyledProps<'div'>;
export function MessageContent({className, xstyle, ...props}: MessageContentProps) {
  const from = useContext(MessageRoleContext);
  const presentation = stylex.props(messageStyles.content, xstyle);
  return <div {...props} {...presentation} data-slot="message-content" data-role={from}
    className={[presentation.className, className].filter(Boolean).join(' ')} />;
}

export type MessageResponseProps = ComponentProps<typeof Markdown> & {className?: string; xstyle?: StyleXStyles};
export const MessageResponse = memo(function MessageResponse({className, xstyle, ...props}: MessageResponseProps) {
  const presentation = stylex.props(messageStyles.response, xstyle);
  return <div {...presentation} className={[presentation.className, className].filter(Boolean).join(' ')} data-slot="message-response">
    <Markdown {...props} />
  </div>;
});

export type MessageActionsProps = StyledProps<'div'>;
export function MessageActions({className, xstyle, ...props}: MessageActionsProps) {
  const presentation = stylex.props(messageStyles.actions, xstyle);
  return <div {...props} {...presentation} data-slot="message-actions"
    className={[presentation.className, className].filter(Boolean).join(' ')} />;
}

export type MessageActionProps = ComponentProps<typeof Button> & {label?: string; tooltip?: string};
export function MessageAction({label, tooltip, xstyle, variant = 'ghost', size = 'sm', ...props}: MessageActionProps) {
  return <Button type="button" variant={variant} size={size} aria-label={label ?? tooltip}
    title={tooltip} {...props} xstyle={[messageStyles.action, xstyle]} />;
}
