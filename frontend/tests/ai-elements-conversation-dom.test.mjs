import assert from 'node:assert/strict';
import test, {afterEach} from 'node:test';
import {JSDOM} from 'jsdom';

const browser = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/'});
for (const name of ['window', 'document', 'navigator', 'HTMLElement', 'Element', 'MutationObserver', 'Event', 'KeyboardEvent', 'MouseEvent']) {
  Object.defineProperty(globalThis, name, {configurable:true, value:name === 'window' ? browser.window : browser.window[name]});
}
globalThis.ResizeObserver = class { observe() {} disconnect() {} };
globalThis.getComputedStyle = browser.window.getComputedStyle.bind(browser.window);
globalThis.requestAnimationFrame = callback => setTimeout(callback, 0);
globalThis.cancelAnimationFrame = clearTimeout;
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const React = await import('react');
const {render, cleanup, screen, within} = await import('@testing-library/react');
const {default:userEvent} = await import('@testing-library/user-event');
const {Conversation} = await import('../src/components/Conversation.tsx');
const {MessageResponse, MessageAction} = await import('../src/components/ai-elements/message.tsx');
const {presentMessage} = await import('../src/message-presentation.ts');
afterEach(cleanup);

test('MessageResponse 同文更新 renderer 时使用最新 props，消息操作支持键盘且不会提交表单', async () => {
  const views = [];
  const user = userEvent.setup({document:browser.window.document, delay:null});
  const renderer = label => ({p:() => React.createElement('button', {onClick:() => views.push(label)}, label)});
  const workspace = render(React.createElement(MessageResponse, {components:renderer('旧引用')}, '同一段正文'));
  workspace.rerender(React.createElement(MessageResponse, {components:renderer('新引用')}, '同一段正文'));
  await user.click(screen.getByRole('button', {name:'新引用'}));
  assert.deepEqual(views, ['新引用']);
  assert.equal(screen.queryByRole('button', {name:'旧引用'}), null);
  let submissionCount = 0;
  workspace.rerender(React.createElement('form', {onSubmit:event => {event.preventDefault(); submissionCount++;}},
    React.createElement(MessageAction, {label:'查看原文', onClick:() => views.push('原文')}, '查看')));
  screen.getByRole('button', {name:'查看原文'}).focus();
  await user.keyboard('{Enter}');
  assert.deepEqual(views, ['新引用', '原文']);
  assert.equal(submissionCount, 0);
});

test('对话保留角色、消息顺序、思考原文和失败工具；工具折叠后保留详情及键盘焦点', async () => {
  const user = userEvent.setup({document:browser.window.document, delay:null});
  const views = [];
  const sources = [
    {type:'human', message_id:'question', content:'**用户原文**'},
    {type:'ai', message_id:'invocation', content:[{type:'reasoning', reasoning:'**思考原文**'}],
      tool_calls:[{id:'read-1', name:'read_file', args:{path:'missing.txt'}}]},
    {type:'tool', message_id:'result', tool_call_id:'read-1', content:'文件不存在', status:'error'},
    {type:'ai', message_id:'answer', content:'**最终回答**'},
  ];
  const messages = sources.map((content, index) => presentMessage({thread_id:'thread', run_id:'run', seq:index + 1, content}));
  render(React.createElement(Conversation, {session:{id:'thread', title:'组件迁移', group:'今天', summary:'',
    runStatuses:{run:'completed'}, messages}, onSuggestion:() => {}, onView:view => views.push(view)}));
  const articles = screen.getAllByRole('article');
  assert.equal(articles.length, 3);
  assert.match(articles[0].textContent, /\*\*用户原文\*\*/);
  assert.ok(within(articles[2]).getByText('最终回答').closest('strong'));
  assert.equal(new Set(articles.map(article => article.dataset.readingAnchor)).size, 3);
  const reasoning = screen.getByRole('region', {name:'思考链路'});
  assert.ok(within(reasoning).getByText('思考原文').closest('strong'));
  assert.equal(reasoning.querySelector('[hidden]'), null);
  await user.click(within(reasoning).getByRole('button', {name:'复制思考内容'}));
  assert.equal(await navigator.clipboard.readText(), '**思考原文**');
  await user.click(within(reasoning).getByRole('button', {name:'查看完整思考'}));
  assert.equal(views.at(-1).text, '**思考原文**');
  const toolToggle = screen.getByRole('button', {name:/read_file.*工具失败/});
  const toolBody = document.getElementById(toolToggle.getAttribute('aria-controls'));
  assert.equal(toolToggle.getAttribute('aria-expanded'), 'true');
  const rawToggle = within(toolBody).getByRole('button', {name:/原始记录/});
  await user.click(rawToggle);
  const rawRecord = within(toolBody).getByLabelText('调用记录 JSON');
  await user.click(toolToggle);
  assert.equal(toolToggle.getAttribute('aria-expanded'), 'false');
  assert.equal(toolBody.hidden, true);
  assert.equal(rawRecord.isConnected, true);
  await user.keyboard('{Enter}');
  assert.equal(toolToggle.getAttribute('aria-expanded'), 'true');
  assert.equal(toolBody.hidden, false);
  assert.equal(document.activeElement, toolToggle);
  assert.equal(rawToggle.getAttribute('aria-expanded'), 'true');
  assert.equal(within(toolBody).getByLabelText('调用记录 JSON'), rawRecord);
});
