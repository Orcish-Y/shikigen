import test,{afterEach} from 'node:test';
import assert from 'node:assert/strict';
import {JSDOM} from 'jsdom';
const browser=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const name of ['window','document','navigator','HTMLElement','Element','Node','Text','MutationObserver','Event'])Object.defineProperty(globalThis,name,{configurable:true,value:name==='window'?browser.window:browser.window[name]});
globalThis.IS_REACT_ACT_ENVIRONMENT=true;
const React=await import('react');
const {render,cleanup,screen,fireEvent,within}=await import('@testing-library/react');
const {ApprovalCard}=await import('../src/components/ApprovalCard.tsx');
const {RunFailure}=await import('../src/components/RunFailure.tsx');
afterEach(cleanup);
const checkpoint={configurable:{thread_id:'t',checkpoint_ns:'',checkpoint_id:'exact'}};
const request={status:'required',checkpoint,interrupts:[{id:'original',namespace:'',value:{
  action_requests:[{name:'write_file',args:{path:'old.txt',content:'原参数'}}],
  review_configs:[{action_name:'write_file',allowed_decisions:['approve','reject']}],
}}]};

test('配置不兼容显示真实失效原因与失败详情，原动作只读保留',()=>{
  let submissions=0;
  render(React.createElement(React.Fragment,null,
    React.createElement(ApprovalCard,{
      record:{identity:'old',runId:'r',seq:3,request,resolution:{status:'invalidated',checkpoint,
        interrupt_ids:['original'],reason:'configuration_changed'}},
      draft:null,isCurrent:false,canEdit:false,canSubmit:false,canCancel:false,canVerify:true,
      isPending:false,isAccepted:false,isActiveRun:true,hasEnded:true,
      onChoose:()=>{},onSubmit:()=>submissions++,onCancel:()=>{},onVerify:()=>{},onView:()=>{},
    }),
    React.createElement(RunFailure,{run:{thread_id:'t',run_id:'r',status:'error',
      error_code:'configuration_incompatible',error:'所选工具已移除，原动作未继续'},onView:()=>{}}),
  ));
  assert.ok(screen.getByRole('heading',{name:'配置已变化，审批失效'}));
  assert.ok(screen.getByText('所选工具已移除，原动作未继续'));
  assert.equal(screen.queryByRole('button',{name:'提交决策'}),null);
  assert.equal(screen.queryByRole('radio'),null);
  const parameters=screen.getByText('查看参数').closest('details');
  fireEvent.click(within(parameters).getByText('查看参数'));
  assert.ok(within(parameters).getByText(/原参数/));
  assert.equal(submissions,0);
});

test('checkpoint 异常与主动取消分别显示原因',()=>{
  for(const [reason,title] of [['checkpoint_corrupt','恢复状态异常，审批失效'],['run_cancelled','运行已取消，审批失效']]){
    const view=render(React.createElement(ApprovalCard,{
      record:{identity:'old',runId:'r',seq:3,request,resolution:{status:'invalidated',checkpoint,
        interrupt_ids:['original'],reason}},draft:null,isCurrent:false,canEdit:false,canSubmit:false,
      canCancel:false,canVerify:false,isPending:false,isAccepted:false,isActiveRun:true,hasEnded:true,
      onChoose:()=>{},onSubmit:()=>{},onCancel:()=>{},onVerify:()=>{},onView:()=>{},
    }));
    assert.ok(screen.getByRole('heading',{name:title}));view.unmount();
  }
});
