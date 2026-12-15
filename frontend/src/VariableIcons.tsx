import { Blocks, createLucideIcon, Timer, type LucideProps } from "lucide-react";

export { SlidersHorizontal as PropertiesIcon, SquareCode as TaskVariableIcon } from "lucide-react";

const SharedValueIcon = createLucideIcon("SharedVariable", [
  ["rect", { x: "7", y: "7", width: "10", height: "10", rx: "2", key: "value" }],
  ["path", { d: "M10 12h4M4 12h3m10 0h3M3 9v6m18-6v6", key: "connections" }],
]);

export function SharedVariableIcon({ scope, ...props }: LucideProps & { scope?: "job" | "application" }) {
  const Icon = scope === "job" ? Timer : scope === "application" ? Blocks : SharedValueIcon;
  return <Icon aria-hidden="true" {...props}/>;
}
