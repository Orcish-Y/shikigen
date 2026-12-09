import * as stylex from '@stylexjs/stylex';
import type {StyleXStyles} from '@stylexjs/stylex';
import {theme} from '../../theme.stylex';

const styles=stylex.create({
  row:{display:'flex',alignItems:'center',justifyContent:'space-between',gap:8,fontSize:11,color:theme['--muted'],cursor:'pointer'},
  input:{appearance:'none',width:28,height:16,flexShrink:0,margin:0,borderRadius:999,
    backgroundColor:{default:theme['--muted'],':checked':theme['--accent']},cursor:'pointer',
    outline:{default:null,':focus-visible':`2px solid ${theme['--accent']}`},outlineOffset:2,
    '::before':{content:'""',display:'block',width:12,height:12,margin:2,borderRadius:'50%',backgroundColor:theme['--canvas']},
    ':checked::before':{transform:'translateX(12px)'}},
});

export const libraryFilterSwitchStyles=stylex.create({
  spacing:{marginTop:{default:10,'@media (max-width: 767px)':6}},
});

export function FilterSwitch({label,checked,onCheckedChange,xstyle,className}:{
  label:string;checked:boolean;onCheckedChange:(isChecked:boolean)=>void;xstyle?:StyleXStyles;className?:string;
}) {
  const rowStyles=stylex.props(styles.row,xstyle);
  return <label className={[rowStyles.className,className].filter(Boolean).join(' ')} style={rowStyles.style}>
    <span>{label}</span>
    <input type="checkbox" role="switch" {...stylex.props(styles.input)} checked={checked}
      onChange={event=>onCheckedChange(event.target.checked)}/>
  </label>;
}
