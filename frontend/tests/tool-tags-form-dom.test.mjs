import assert from 'node:assert/strict';
import test, {afterEach} from 'node:test';
import {JSDOM} from 'jsdom';

const browser=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for (const name of ['window','document','navigator','Window','HTMLElement','Element','Node','Text','MutationObserver','Event','KeyboardEvent','MouseEvent']) {
  Object.defineProperty(globalThis,name,{configurable:true,value:name==='window' ? browser.window : browser.window[name]});
}
globalThis.IS_REACT_ACT_ENVIRONMENT=true;
const React=await import('react');
const {render,cleanup,screen,within,fireEvent}=await import('@testing-library/react');
const {ToolDefinitionForm}=await import('../src/components/tools/ToolDefinitionForm.tsx');
afterEach(cleanup);

test('工具表单可以添加和清空业务标签，保存仍使用独立执行类型',()=> {
  const saved=[];
  const schema={type:'object',required:['name','display_name'],properties:{
    kind:{type:'string',const:'http'},name:{type:'string'},display_name:{type:'string'},
    tags:{type:'array',title:'业务标签',items:{type:'string',minLength:1}},
  }};
  const view=render(React.createElement(ToolDefinitionForm,{schema,
    initial:{kind:'http',name:'search',display_name:'搜索工具',tags:[]},onSave:definition=>saved.push(definition)}));
  const tagFields=screen.getByText('业务标签').closest('fieldset');
  assert.ok(tagFields);
  fireEvent.click(within(tagFields).getByRole('button',{name:'添加'}));
  fireEvent.change(within(tagFields).getByRole('textbox'),{target:{value:'mcp'}});
  fireEvent.submit(view.container.querySelector('form'));
  assert.equal(saved.at(-1).kind,'http');
  assert.deepEqual(saved.at(-1).tags,['mcp']);
  fireEvent.click(within(tagFields).getByRole('button',{name:'删除'}));
  fireEvent.submit(view.container.querySelector('form'));
  assert.deepEqual(saved.at(-1).tags,[]);
});
