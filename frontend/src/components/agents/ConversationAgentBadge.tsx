import * as stylex from '@stylexjs/stylex';
import type {ConversationAgent} from '../../agent-management';
import {theme} from '../../theme.stylex';

const styles=stylex.create({
  badge:{display:'inline-flex',alignItems:'center',gap:4,minWidth:0,maxWidth:160,paddingBlock:2,paddingInline:6,border:`1px solid ${theme['--border']}`,borderRadius:4,fontSize:11,color:theme['--secondary']},
  name:{overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'},
});

export function ConversationAgentBadge({agent}:{agent:ConversationAgent}) {
  return <span {...stylex.props(styles.badge)} aria-label={`所属智能体：${agent.name}`} title={`${agent.name}\n智能体 ID：${agent.id}`}>
    {agent.icon && <span aria-hidden="true">{agent.icon}</span>}<span {...stylex.props(styles.name)}>{agent.name}{agent.is_deleted ? '（已删除）' : ''}</span>
  </span>;
}
