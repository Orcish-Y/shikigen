import * as stylex from '@stylexjs/stylex';
import {
  ADDITIONAL_PROPERTY_FLAG, buttonId, canExpand, descriptionId, errorId,
  getSubmitButtonOptions, getTemplate, getUiOptions, titleId,
  type ArrayFieldItemTemplateProps, type ArrayFieldTemplateProps, type ErrorListProps,
  type FieldErrorProps, type FieldTemplateProps, type IconButtonProps,
  type ObjectFieldTemplateProps, type OptionalDataControlsTemplateProps,
  type SubmitButtonProps, type WrapIfAdditionalTemplateProps,
} from '@rjsf/utils';
import { theme } from '../../theme.stylex';
import { Button } from '../ui/button';
import { Input } from '../ui/input';

const schemaStyles = stylex.create({
  field: { display: 'grid', gap: 8, minWidth: 0 },
  fieldset: { display: 'grid', gap: 12, minWidth: 0, margin: 0, padding: 0, borderWidth: 0 },
  label: { fontSize: 14, fontWeight: 500, lineHeight: 1.4 },
  description: { color: theme['--muted'], fontSize: 12, lineHeight: 1.6 },
  errors: { color: theme['--danger'], fontSize: 12, overflowWrap: 'anywhere', margin: 0, paddingLeft: 20 },
  arrayEntry: { display: 'grid', gap: 8, minWidth: 0, paddingBlock: 8, borderBottom: `1px solid ${theme['--border']}` },
  actions: { display: 'flex', flexWrap: 'wrap', justifyContent: 'flex-end', gap: 6 },
  additionalProperty: {
    display: 'grid', gap: 8, alignItems: 'end', minWidth: 0,
    gridTemplateColumns: { default: 'minmax(0, 1fr) minmax(0, 1fr) auto', '@media (max-width: 767px)': 'minmax(0, 1fr)' },
  },
});

function FieldTemplate(props: FieldTemplateProps) {
  const { id, label, displayLabel, hidden, required, description, children, errors, help, registry, uiSchema } = props;
  const WrapTemplate = getTemplate('WrapIfAdditionalTemplate', registry, getUiOptions(uiSchema));
  if (hidden) return <div hidden>{children}</div>;
  return <WrapTemplate {...props}><div {...stylex.props(schemaStyles.field)}>
    {displayLabel && <label htmlFor={id} {...stylex.props(schemaStyles.label)}>{label}{required && '*'}</label>}
    {children}
    {displayLabel && description && <div {...stylex.props(schemaStyles.description)}>{description}</div>}
    {errors}{help}
  </div></WrapTemplate>;
}

function WrapIfAdditionalTemplate(props: WrapIfAdditionalTemplateProps) {
  const { children, classNames, style, schema, id, label, required, disabled, readonly, registry, uiSchema,
    onKeyRenameBlur, onRemoveProperty } = props;
  if (!(ADDITIONAL_PROPERTY_FLAG in schema)) return <div className={classNames} style={style}>{children}</div>;
  const { RemoveButton } = registry.templates.ButtonTemplates;
  return <div className={classNames} style={style}><div {...stylex.props(schemaStyles.additionalProperty)}>
    <div {...stylex.props(schemaStyles.field)}><label htmlFor={`${id}-key`}>{label} Key</label>
      <Input key={label} id={`${id}-key`} defaultValue={label} required={required} disabled={disabled || readonly}
        onBlur={readonly ? undefined : onKeyRenameBlur}/></div>
    {children}
    <RemoveButton disabled={disabled || readonly} registry={registry} uiSchema={uiSchema}
      id={buttonId(id, 'remove')} onClick={onRemoveProperty} aria-label={`删除属性 ${label}`}/>
  </div></div>;
}

function ObjectFieldTemplate(props: ObjectFieldTemplateProps) {
  const { title, description, properties, schema, uiSchema, formData, fieldPathId,
    disabled, readonly, required, onAddProperty, optionalDataControl, registry } = props;
  if ((schema.oneOf || schema.anyOf) && !schema.properties && !properties.length) return null;
  const TitleTemplate = getTemplate('TitleFieldTemplate', registry, getUiOptions(uiSchema));
  const { AddButton } = registry.templates.ButtonTemplates;
  return <fieldset id={fieldPathId.$id} {...stylex.props(schemaStyles.fieldset)}>
    {title ? <TitleTemplate id={titleId(fieldPathId)} title={title} required={required} schema={schema}
      uiSchema={uiSchema} registry={registry} optionalDataControl={optionalDataControl}/> : optionalDataControl}
    {description && <div id={descriptionId(fieldPathId)} {...stylex.props(schemaStyles.description)}>{description}</div>}
    {properties.map(property => property.content)}
    {canExpand(schema, uiSchema, formData) && <AddButton registry={registry} uiSchema={uiSchema}
      id={buttonId(fieldPathId, 'add')} disabled={disabled || readonly} onClick={onAddProperty}/>}
  </fieldset>;
}

function ArrayFieldTemplate(props: ArrayFieldTemplateProps) {
  const { canAdd, disabled, readonly, fieldPathId, items, onAddClick, title, required,
    schema, uiSchema, registry, optionalDataControl } = props;
  const uiOptions = getUiOptions(uiSchema);
  const TitleTemplate = getTemplate('ArrayFieldTitleTemplate', registry, uiOptions);
  const DescriptionTemplate = getTemplate('ArrayFieldDescriptionTemplate', registry, uiOptions);
  const { AddButton } = registry.templates.ButtonTemplates;
  return <fieldset id={fieldPathId.$id} {...stylex.props(schemaStyles.fieldset)}>
    <TitleTemplate fieldPathId={fieldPathId} title={uiOptions.title || title} required={required}
      schema={schema} uiSchema={uiSchema} registry={registry} optionalDataControl={optionalDataControl}/>
    <DescriptionTemplate fieldPathId={fieldPathId} description={uiOptions.description || schema.description}
      schema={schema} uiSchema={uiSchema} registry={registry}/>
    {items}
    {canAdd && <AddButton id={buttonId(fieldPathId, 'add')} disabled={disabled || readonly}
      onClick={onAddClick} registry={registry} uiSchema={uiSchema}/>}
  </fieldset>;
}

function ArrayFieldItemTemplate({ children, hasToolbar, buttonsProps, registry, uiSchema }: ArrayFieldItemTemplateProps) {
  const ButtonsTemplate = getTemplate('ArrayFieldItemButtonsTemplate', registry, getUiOptions(uiSchema));
  return <div {...stylex.props(schemaStyles.arrayEntry)}>{children}
    {hasToolbar && <div {...stylex.props(schemaStyles.actions)}><ButtonsTemplate {...buttonsProps}/></div>}
  </div>;
}

function FieldErrorTemplate({ errors = [], fieldPathId }: FieldErrorProps) {
  return errors.length ? <ul id={errorId(fieldPathId)} role="alert" {...stylex.props(schemaStyles.errors)}>
    {errors.map((error, index) => <li key={index}>{error}</li>)}</ul> : null;
}

function ErrorListTemplate({ errors }: ErrorListProps) {
  return errors.length ? <ul role="alert" {...stylex.props(schemaStyles.errors)}>
    {errors.map((error, index) => <li key={index}>{error.stack}</li>)}</ul> : null;
}

function SchemaActionButton({ registry: _registry, uiSchema: _uiSchema, icon: _icon, iconType: _iconType,
  children, ...props }: IconButtonProps) {
  return <Button type="button" variant="outline" size="sm" {...props}>{children}</Button>;
}
function AddButton(props: IconButtonProps) { return <SchemaActionButton title="Add Item" {...props}>添加</SchemaActionButton>; }
function CopyButton(props: IconButtonProps) { return <SchemaActionButton title="Copy" {...props}>复制</SchemaActionButton>; }
function MoveUpButton(props: IconButtonProps) { return <SchemaActionButton title="Move up" {...props}>上移</SchemaActionButton>; }
function MoveDownButton(props: IconButtonProps) { return <SchemaActionButton title="Move down" {...props}>下移</SchemaActionButton>; }
function RemoveButton(props: IconButtonProps) { return <SchemaActionButton title="Remove" {...props}>删除</SchemaActionButton>; }
function ClearButton(props: IconButtonProps) { return <SchemaActionButton title="Clear" {...props}>清空</SchemaActionButton>; }

function SubmitButton({ uiSchema }: SubmitButtonProps) {
  const { norender, submitText, props } = getSubmitButtonOptions(uiSchema);
  return norender ? null : <Button type="submit" {...props}>{submitText}</Button>;
}

function OptionalDataControlsTemplate({ id, label, onAddClick, onRemoveClick }: OptionalDataControlsTemplateProps) {
  const onClick = onAddClick ?? onRemoveClick;
  return onClick ? <Button id={id} type="button" variant="outline" size="sm" title={label}
    onClick={onClick}>{label}</Button> : <em id={id}>{label}</em>;
}

export const schemaTemplates = {
  FieldTemplate, WrapIfAdditionalTemplate, ObjectFieldTemplate, ArrayFieldTemplate,
  ArrayFieldItemTemplate, FieldErrorTemplate, ErrorListTemplate, OptionalDataControlsTemplate,
  ButtonTemplates: { SubmitButton, AddButton, CopyButton, MoveUpButton, MoveDownButton, RemoveButton, ClearButton },
};
