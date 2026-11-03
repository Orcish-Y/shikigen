# 前端组件与样式

前端使用 StyleX；Vite 通过官方 `@stylexjs/unplugin` 在开发和生产编译样式。
`src/theme.stylex.ts` 的 `defineVars` 是主题唯一来源，稳定 CSS 变量名同时服务现有页面 CSS。
接入说明：[官方 Vite 文档](https://stylexjs.com/docs/learn/installation/vite/)、[变量规则](https://stylexjs.com/docs/learn/theming/defining-variables/)。

## 本地控件

`components/ui/button.tsx`、`input.tsx`、`textarea.tsx` 使用 `stylex.create` 和 `stylex.props`。
Input/Textarea 和 Schema 选择框共用 `control-styles.ts`，统一边框、字号、禁用、错误和键盘焦点。
控件通过 `xstyle: StyleXStyles` 接受组合，传入顺序为基础、变体/尺寸、调用方样式。
现有 `className` 接口供页面 CSS 和测试定位使用；新增组件样式使用 StyleX。
组件部位按职责命名，如 `additionalProperty`、`arrayEntry`，避免把工具类重写成样式字典。

`src/styles.css` 保留显式 reset、现有页面布局和 Markdown/第三方 DOM 样式，`src/tools.css` 保留工具工作台现有布局。
修改具体页面时逐步把组件拥有的样式迁移至 StyleX；主题值仍统一从 `theme.stylex.ts` 读取。
StyleX 的静态样式在模块顶层定义，动态值使用动态样式函数。

## 动态表单

`SchemaForm` 直接使用 `@rjsf/core`，本地 `schema-templates.tsx` 提供字段、对象、数组、附加属性、错误和按钮模板。
基础输入复用本地控件；字段隐藏用原生 hidden，错误保持 aria-describedby 对应 ID。
数组的增删/排序、附加属性的重命名/删除及只读/禁用行为由 RJSF 回调驱动。
业务层传入的 templates/widgets/fields 继续覆盖本地默认值。
JSON Schema 字段保留对象结构和无效原文；业务表单沿用原有默认值与 format 策略。

`@rjsf/core`、`@rjsf/utils`、`@rjsf/validator-ajv8` 仍固定 6.11.0；AJV 方言选择见 `src/schema-validation.ts`。
Tailwind、`@rjsf/shadcn`、CVA、clsx、tailwind-merge 及 shadcn CLI 配置已移除。

## 来源与许可证

基础控件最初改编自 shadcn/ui new-york-v4，现已用本地 StyleX 重写样式。
保留 [shadcn MIT 副本](licenses/shadcn-ui-MIT.txt)。
Collapsible 继续使用 Radix 的可访问展开 primitive，Reasoning 使用其可控状态工具。

本地 AI Elements Message、Reasoning 与 Tool 来源固定为 Vercel 提交
[`6a9d5b1822ffb10bba4bd97175f01edd7d8651cd`](https://github.com/vercel/ai-elements/tree/6a9d5b1822ffb10bba4bd97175f01edd7d8651cd/packages/elements/src)。
保留 [AI Elements 授权](licenses/ai-elements-LICENSE.txt)和 [Apache-2.0](licenses/Apache-2.0.txt)。
本地适配使用 Phosphor 图标与项目自己的消息、运行和工具状态。
对话思考内容保持展开，不显示折叠入口；不根据流式状态自动折叠或推断思考用时。
工具详情仍由用户独立展开/收起。折叠内容保持挂载并显式 hidden，保留原始详情、复制反馈与子控件状态。

### 对话组件适配

`components/ai-elements/message.tsx` 提供 Message、MessageContent、MessageResponse、MessageActions、MessageAction。
Conversation 使用语义化 article 与现有头像、消息身份及阅读锚点，MessageContent 承载消息内容。
正文和思考通过 MessageResponse 使用同一套 Markdown 插件及资源策略；消息原文始终由项目事实提供。
操作组件复用本地 Button，复制保留精确原文、失败反馈和预览范围。样式使用 StyleX，并通过 xstyle 扩展。

与上游的明确差异：本地 MessageResponse 使用已有 react-markdown 内核，不使用 Streamdown。
核对的 Streamdown 2.7.1 正式依赖包含 clsx 和 tailwind-merge；本次遵循项目不引入类名合并库的约定，不新增这些依赖。
本地接口基于 react-markdown 的 plugins/components 等配置，不是 Streamdown 完整 API 的兼容层，也不提供其未完成 Markdown 自动补齐能力。
因此原有 HTML 文本化、文件/图片/外链处理、代码原文和脚注隔离策略保持一致。

ToolCard 使用同目录的 Tool、ToolHeader、ToolContent，并把项目自己的工具及运行状态作为标题内容。
工具测试消费者继续传入 ToolTest 状态，不把等待工具结果自动解释为正在执行。
上游文档：[Message](https://elements.ai-sdk.dev/components/message)、[Reasoning](https://elements.ai-sdk.dev/components/reasoning)、[Tool](https://elements.ai-sdk.dev/components/tool)。
本轮规格和验证入口见[对话组件接入](../.scratch/ai-elements-conversation/PRD.md)。

## 验证入口

工作目录 `frontend/`：

```powershell
pnpm test
pnpm build
```

Node 测试入口注册 `tests/helpers/register-stylex.mjs`，用与构建相同的 Babel 编译器处理真实 StyleX。
定向测试同样要加载该入口：

```powershell
node --import ./tests/helpers/register-stylex.mjs --import tsx --test tests/tool-management-dom.test.mjs
```

DOM 回归覆盖消息草稿、思考展开、工具折叠、工具/MCP/OpenAPI 表单；jsdom 不提供真实布局、原生 WebView 或 OS 输入法证明。
本次迁移验收记录位于 [迁移任务](../.scratch/frontend-stylex/issues/01-stylex-migration.md)。
原生验收入口仍为 `src-tauri/tests/`；历史组件接入结论见 [旧验证报告](../.scratch/frontend-component-libraries/verification/report.md)，不能作为本次迁移结果。
