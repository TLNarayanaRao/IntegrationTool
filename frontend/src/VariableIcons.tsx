import { Briefcase, Layers, Share2, type LucideProps } from "lucide-react";

export { SlidersHorizontal as PropertiesIcon, Variable as TaskVariableIcon } from "lucide-react";

export function SharedVariableIcon({ scope, ...props }: LucideProps & { scope?: "job" | "application" }) {
  const Icon = scope === "job" ? Briefcase : scope === "application" ? Layers : Share2;
  return <Icon aria-hidden="true" {...props}/>;
}
