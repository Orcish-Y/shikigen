import assert from 'node:assert/strict';
import test, { afterEach } from 'node:test';
import { JSDOM } from 'jsdom';

const browser = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' });
for (const name of ['window', 'document', 'navigator', 'HTMLElement', 'Element', 'Node', 'MutationObserver', 'Event']) {
  Object.defineProperty(globalThis, name, { configurable: true,
    value: name === 'window' ? browser.window : browser.window[name] });
}
globalThis.getComputedStyle = browser.window.getComputedStyle.bind(browser.window);
globalThis.IS_REACT_ACT_ENVIRONMENT = true;
const React = await import('react');
const { render, screen, cleanup, waitFor } = await import('@testing-library/react');
const { default: userEvent } = await import('@testing-library/user-event');
const { SchemaForm } = await import('../src/components/tools/SchemaForm.tsx');
afterEach(cleanup);

test('字段错误保留可访问关联，隐藏字段不进入阅读及键盘顺序', async () => {
  const user = userEvent.setup({ document: browser.window.document, delay: null });
  render(React.createElement(SchemaForm, {
    schema: { type: 'object', required: ['query'], properties: {
      query: { type: 'string', title: '检索词', description: '输入完整检索词' },
      secret: { type: 'string', title: '内部字段' },
    } },
    formData: { secret: 'preserved' },
    uiSchema: { secret: { 'ui:widget': 'hidden' } },
    onError: () => {},
  }, React.createElement('button', { type: 'submit' }, '校验')));
  assert.equal(screen.queryByRole('textbox', { name: '内部字段' }), null);
  const hiddenInput = document.querySelector('input[type="hidden"]');
  assert.equal(hiddenInput.value, 'preserved');
  assert.ok(hiddenInput.closest('[hidden]'));
  await user.click(screen.getByRole('button', { name: '校验' }));
  const query = screen.getByRole('textbox', { name: '检索词*' });
  await waitFor(() => assert.equal(query.getAttribute('aria-invalid'), 'true'));
  const descriptionIds = query.getAttribute('aria-describedby').split(' ');
  assert.ok(descriptionIds.some(id => document.getElementById(id)?.getAttribute('role') === 'alert'));
  assert.match(screen.getByText('输入完整检索词').textContent, /检索词/);
});

test('嵌套数组可添加、排序、删除，切换只读后停止编辑', async () => {
  const user = userEvent.setup({ document: browser.window.document, delay: null });
  const schema = { type: 'object', properties: { steps: { type: 'array', title: '执行步骤', items: {
    type: 'object', properties: { command: { type: 'string', title: '指令' } },
  } } } };
  let formSnapshot = {};
  const props = { schema, onChange: event => { formSnapshot = event.formData; } };
  const form = render(React.createElement(SchemaForm, props));
  await user.click(screen.getByTitle('Add Item'));
  await user.click(screen.getByTitle('Add Item'));
  const commands = screen.getAllByRole('textbox', { name: '指令' });
  await user.type(commands[0], 'first');
  await user.type(commands[1], 'second');
  await user.click(screen.getAllByTitle('Move down')[0]);
  assert.deepEqual(formSnapshot.steps.map(step => step.command), ['second', 'first']);
  await user.click(screen.getAllByTitle('Remove')[0]);
  assert.deepEqual(formSnapshot.steps.map(step => step.command), ['first']);
  form.rerender(React.createElement(SchemaForm, { ...props, formData: formSnapshot, readonly: true }));
  assert.equal(screen.getByRole('textbox', { name: '指令' }).readOnly, true);
  assert.equal(screen.getByTitle('Add Item').disabled, true);
  assert.equal(screen.getByTitle('Remove').disabled, true);
});

test('附加属性保持原值，支持重命名与删除，禁用时拒绝编辑', async () => {
  const user = userEvent.setup({ document: browser.window.document, delay: null });
  const schema = { type: 'object', additionalProperties: { type: 'string' } };
  let formSnapshot = {};
  const props = { schema, onChange: event => { formSnapshot = event.formData; } };
  const form = render(React.createElement(SchemaForm, props));
  await user.click(screen.getByTitle('Add Item'));
  const propertyName = screen.getByRole('textbox', { name: 'newKey Key' });
  const propertyValue = screen.getAllByRole('textbox').find(input => input !== propertyName);
  await user.clear(propertyValue);
  await user.type(propertyValue, 'kept');
  await user.clear(propertyName);
  await user.type(propertyName, 'header');
  await user.tab();
  assert.deepEqual(formSnapshot, { header: 'kept' });
  form.rerender(React.createElement(SchemaForm, { ...props, formData: formSnapshot, disabled: true }));
  assert.equal(screen.getByRole('textbox', { name: 'header Key' }).disabled, true);
  assert.equal(screen.getByRole('button', { name: '删除属性 header' }).disabled, true);
  form.rerender(React.createElement(SchemaForm, { ...props, formData: formSnapshot }));
  await user.click(screen.getByRole('button', { name: '删除属性 header' }));
  assert.deepEqual(formSnapshot, {});
});

test('调用方可单独覆盖一个按钮模板，其余按钮保留本地主题', async () => {
  const user = userEvent.setup({ document: browser.window.document, delay: null });
  const AddStepButton = ({ onClick, disabled }) => React.createElement('button', {
    type: 'button', onClick, disabled,
  }, '新增步骤');
  render(React.createElement(SchemaForm, {
    schema: { type: 'object', properties: { steps: { type: 'array', title: '步骤', items: { type: 'string' } } } },
    templates: { ButtonTemplates: { AddButton: AddStepButton } },
  }));
  await user.click(screen.getByRole('button', { name: '新增步骤' }));
  assert.equal(screen.getByTitle('Remove').textContent, '删除');
});
