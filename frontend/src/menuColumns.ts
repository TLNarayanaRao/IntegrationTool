/** Longest menu shown in one column. */
export const SINGLE_COLUMN = 10;

/** Split a long menu in two near its middle, at a section heading when it has one there. */
export function menuColumns<T extends { section?: string }>(commands: readonly T[]): T[][] {
  if (commands.length <= SINGLE_COLUMN) return [[...commands]];
  const middle = Math.ceil(commands.length / 2);
  const headings = commands.flatMap((command, index) => index && command.section ? [index] : []);
  const nearest = headings.sort((left, right) => Math.abs(left - middle) - Math.abs(right - middle))[0];
  const split = nearest !== undefined && Math.abs(nearest - middle) <= 3 ? nearest : middle;
  return [commands.slice(0, split), commands.slice(split)];
}
