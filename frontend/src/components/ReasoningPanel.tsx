import type { ReactNode } from 'react';
import { Brain } from '@phosphor-icons/react';
import * as stylex from '@stylexjs/stylex';
import { ContentBlock, CopyContent } from './ContentViewer';
import type { ContentView } from './MessageBody';
import { Reasoning, ReasoningContent } from '@/components/ai-elements/reasoning';
import { MessageActions, MessageAction } from './ai-elements/message';
import { theme } from '../theme.stylex';

const reasoningStyles = stylex.create({
  panel: {
    marginBlock: 8, paddingBlock: 8, paddingInline: 12, minWidth: 0,
    borderLeftWidth: 2, borderLeftStyle: 'solid', borderLeftColor: theme['--border'],
    color: theme['--secondary'],
  },
  heading: {display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 6, minHeight: 32},
  title: {fontSize: 12, fontWeight: 500},
  status: {fontSize: 11, color: theme['--muted']},
  body: {minWidth: 0, paddingTop: 4},
  text: {fontSize: 13, lineHeight: 1.75, color: theme['--secondary']},
  actions: {marginTop: 8},
});

/** Only explicit, readable reasoning blocks become prose; other blocks stay raw. */
export function readReasoningText(block: Record<string, unknown>): string | null {
  if (block.type === 'thinking' && typeof block.thinking === 'string') return block.thinking;
  if (block.type !== 'reasoning') return null;
  if (typeof block.reasoning === 'string') return block.reasoning;
  if (Array.isArray(block.summary) && block.summary.length > 0
    && block.summary.every(part => part && typeof part === 'object' && !Array.isArray(part)
      && part.type === 'summary_text' && typeof part.text === 'string')) {
    return block.summary.map(part => part.text).join('\n\n');
  }
  return null;
}

export function ReasoningPanel({text, source, preview, generating, onView, children}: ContentView & {
  source: Record<string, unknown>; onView:(view:ContentView) => void; children:ReactNode;
}) {
  const presentation = stylex.props(reasoningStyles.panel);
  const textPresentation = stylex.props(reasoningStyles.text);
  return <Reasoning asChild open
    isStreaming={Boolean(preview && generating !== false)}>
    <section {...presentation} className={[presentation.className, 'reasoning-panel'].join(' ')} aria-label="思考链路">
    <div {...stylex.props(reasoningStyles.heading)}>
        <Brain size={16} aria-hidden="true" />
        <span {...stylex.props(reasoningStyles.title)}>思考链路</span>
        {preview && <span {...stylex.props(reasoningStyles.status)} data-reasoning-status>{generating === false ? '预览' : '生成中'}</span>}
    </div>
    <ReasoningContent {...stylex.props(reasoningStyles.body)}>
      <div {...textPresentation} className={[textPresentation.className, 'message-text'].join(' ')}>{text.trim() ? children : <p>未提供思考文本。</p>}</div>
      <MessageActions xstyle={reasoningStyles.actions}>
        <MessageAction onClick={() => onView({title:'完整思考内容', text, preview, generating})}>查看完整思考</MessageAction>
        <CopyContent text={text} label={preview ? '复制当前思考片段' : '复制思考内容'} />
      </MessageActions>
      <details className="raw-content">
        <summary>查看原始思考块</summary>
        <ContentBlock title="原始思考块 JSON" text={JSON.stringify(source, null, 2)}
          preview={preview} generating={generating} onView={onView} />
      </details>
    </ReasoningContent>
  </section>
  </Reasoning>;
}
