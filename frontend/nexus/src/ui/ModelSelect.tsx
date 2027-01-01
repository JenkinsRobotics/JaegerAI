import type { ModelInfo } from '../gateway/types.ts';
import { providerName, selectable } from '../gateway/modelCatalog.ts';

type Props = {
  label: string; models: ModelInfo[]; value: string; change: (id: string) => void;
  disabled?: boolean; inherit?: string;
};

export function ModelSelect({ label, models, value, change, disabled, inherit }: Props) {
  const groups = new Map<string, ModelInfo[]>();
  for (const m of models.filter(selectable)) {
    const name = providerName(m);
    if (!groups.has(name)) groups.set(name, []);
    groups.get(name)!.push(m);
  }
  const current = models.find(m => m.id === value);
  return <select aria-label={label} disabled={disabled || (!groups.size && !inherit)} value={value}
    style={{maxWidth:'100%', minWidth:0}} onChange={e => change(e.target.value)}>
    <option value="" disabled={!inherit}>{inherit || 'Choose model'}</option>
    {value && (!current || !selectable(current)) &&
      <option value={value} disabled>{current?.label || value} · Unavailable</option>}
    {[...groups].map(([name, rows]) => <optgroup key={name} label={name}>
      {rows.map(m => <option key={m.id} value={m.id}>{m.label}</option>)}
    </optgroup>)}
  </select>;
}
