/** What to write instead of an operator the condition language does not have, or "".
 *  The same rules as `condition_mistake` in backend/app/mapper.py, which stops the run. */
const SYMBOLS: Record<string, string> = { "===": "=", "!==": "!=", "<>": "!=", "=>": ">=", "=<": "<=" };
const WORDS: Record<string, string> = { eq: "=", ne: "!=", gt: ">", ge: ">=", lt: "<", le: "<=" };
const COMPARISON = /!=|>=|<=|==|=|>|</;

export function conditionMistake(source: string): string {
  const text = source.trim(), literals: string[] = [], groups: string[] = [];
  let plain = "";
  for (let index = 0; index < text.length; index++) {
    const char = text[index];
    let end = index;
    if (char === '"' || char === "'") {
      end++;
      while (end < text.length && text[end] !== char) end += text[end] === "\\" ? 2 : 1;
      if (end >= text.length) return "";
      literals.push(text.slice(index + 1, end)); plain += "\x03";
    } else if (text.startsWith("${", index)) {
      end = text.indexOf("}", index);
      if (end < 0) return "";
      plain += "\x02";
    } else if (char === "(" || char === "[") {
      let depth = 1, quote = "";
      for (end++; end < text.length; end++) {
        const inner = text[end];
        if (quote) { if (inner === "\\") end++; else if (inner === quote) quote = ""; }
        else if (inner === '"' || inner === "'") quote = inner;
        else if (inner === "(" || inner === "[") depth++;
        else if ((inner === ")" || inner === "]") && !--depth) break;
      }
      if (end >= text.length) return "";
      const call = /[\w-]+$/.exec(text.slice(0, index))?.[0].toLowerCase();
      if (char === "(" && (!call || ["not", "and", "or", "any-item"].includes(call))) groups.push(text.slice(index + 1, end));
      plain += "(\x04)";
    } else plain += char;
    index = end;
  }
  const found = /===|!==|<>|=>|=<(?![A-Za-z/?!])/.exec(plain)?.[0];
  if (found) return `use ${SYMBOLS[found]} instead of ${found}`;
  for (const raw of plain.split(/\s(?:and|or)\s/i)) {
    const part = raw.trim().replace(/^not\s+/i, "");
    if (/^!(?!=)\s*(?:\x02|[\w-]*\()/.test(part)) return "use not(...) instead of !";
    const sides = part.split(COMPARISON);
    for (const [symbol, word] of [["&&", "and"], ["||", "or"]]) {
      if (!part.includes(symbol) || literals.some(literal => literal.includes(symbol))) continue;
      const pieces = part.split(symbol);
      // One comparison of two texts built the same way, ${a}||${b} = ${c}||${d}, is a composite key.
      if (sides.length === 2 && sides[0].split(symbol).length === sides[1].split(symbol).length) continue;
      const spaced = pieces.some((piece, at) => at > 0 && /\s$/.test(pieces[at - 1]) && /^\s/.test(piece) && /[\x02(]/.test(pieces.slice(at).join(symbol)));
      if (spaced || pieces.filter(piece => COMPARISON.test(piece)).length > 1) return `use ${word} instead of ${symbol}`;
    }
    if (sides.length > 1) continue;
    const words = /^(?:\x02|\x03|[\w.-]+(?:\(\x04\))?)\s+(eq|ne|gt|ge|lt|le)\s+(?:\x02|\x03|[\w.-]+(?:\(\x04\))?)$/.exec(part);
    if (words && /[\x02(]/.test(part)) return `use ${WORDS[words[1]]} instead of ${words[1]}`;
    const missing = /^(?:\x02|[\w-]+\(\x04\))\s+is\s+(not\s+)?(null|empty)$/i.exec(part);
    if (missing) {
      const kind = missing[2].toLowerCase();
      return `use ${missing[1] ? "!=" : "="} ${kind === "null" ? "null" : '""'} instead of is ${missing[1] ? "not " : ""}${kind}`;
    }
    if (/^(?:\x02|[\w-]+\(\x04\))\s+(?:not\s+)?in\s+\(\x04\)$/i.test(part)) return "compare with each value and join the comparisons with or, instead of in (...)";
  }
  return groups.map(conditionMistake).find(Boolean) || "";
}
