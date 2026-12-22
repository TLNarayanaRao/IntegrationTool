// Choose which source schema field each rule reads, then rebuild and re-run the generated tests.
import { useState } from "react";
import { WandSparkles } from "lucide-react";

export type AIRuleField = { field: string; path?: string; known: boolean };
type Props = {
  fields: AIRuleField[];
  /** Fields of the attached source schema. */
  choices: string[];
  /** Close matches, listed first. */
  suggested?: string[];
  disabled?: boolean;
  onApply: (chosen: Record<string, string>) => void;
};

export default function AIRuleFields({ fields, choices, suggested = [], disabled, onApply }: Props) {
  const [chosen, setChosen] = useState<Record<string, string>>({});
  if (!fields.length || !choices.length) return null;
  const current = (item: AIRuleField) => chosen[item.field] ?? (item.known ? item.path ?? "" : "");
  const changed = fields.filter(item => chosen[item.field] && chosen[item.field] !== (item.known ? item.path : ""));
  const firstOpen = fields.find(item => !item.known) ?? fields[0];
  const others = choices.filter(choice => !suggested.includes(choice));
  return <fieldset className="ai-rule-fields">
    <legend>Fields used by the rules</legend>
    <p>Choose the source field each rule reads, then rebuild. Your requirement text stays as it is.</p>
    {fields.map(item => <label key={item.field} className={item.known ? undefined : "ai-rule-field-open"}>
      <span><b>{item.field}</b>{!item.known && <small>Not found in the source schema</small>}</span>
      <select value={current(item)} disabled={disabled} data-ai-fix={item === firstOpen ? "" : undefined}
        onChange={event => setChosen(previous => ({ ...previous, [item.field]: event.target.value }))}>
        <option value="" disabled>Choose a schema field…</option>
        {item.known && item.path && !choices.includes(item.path) && <option value={item.path}>{item.path}</option>}
        {suggested.length > 0 && <optgroup label="Closest matches">{suggested.map(choice => <option key={choice} value={choice}>{choice}</option>)}</optgroup>}
        {suggested.length > 0
          ? <optgroup label="All fields">{others.map(choice => <option key={choice} value={choice}>{choice}</option>)}</optgroup>
          : others.map(choice => <option key={choice} value={choice}>{choice}</option>)}
      </select>
    </label>)}
    <button type="button" className="primary" disabled={disabled || !changed.length}
      onClick={() => onApply(Object.fromEntries(changed.map(item => [item.field, chosen[item.field]])))}>
      <WandSparkles size={15}/> Use these fields and test again</button>
  </fieldset>;
}
