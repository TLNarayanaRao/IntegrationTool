// The review as a page to send or print, and as CSV to track the work.
import { csvText } from "./csvDownload";
import { reviewGroups, reviewLevels, reviewSize, reviewVerdict, type Review, type ReviewFinding } from "./projectReview";

const escape = (value: string) => value.replace(/[&<>"']/g, character => `&#${character.charCodeAt(0)};`);

export function reviewHtml(name: string, review: Review, findings: ReviewFinding[], when: string): string {
  const part = findings.length === review.findings.length ? "" : ` This report lists ${findings.length} of ${review.findings.length} findings.`;
  const sections = reviewGroups(findings).map(group => `<section class="${group.level}"><h2>${escape(group.title)} <small>${reviewLevels[group.level]} · ${escape(group.area)} · ${group.findings.length}</small></h2>
<ul>${group.findings.map(item => `<li><strong>${escape(item.message)}</strong><br>${escape(item.remedy)}<br><small>${escape(item.where)}</small></li>`).join("\n")}</ul></section>`);
  return `<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>MINA Review · ${escape(name)}</title>
<style>body{font:15px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;color:#17212b;background:#fff}h1{margin-bottom:0}h2{font-size:1.1rem;margin:0}small{color:#52606d;font-weight:400}
section{margin:1rem 0;padding:.75rem 1rem;border:1px solid #cbd5df;border-left:6px solid #5b7c99;break-inside:avoid-page}.fix{border-left-color:#c62f3b}.check{border-left-color:#c98500}ul{margin:.5rem 0 0;padding-left:1.2rem}li{margin:.5rem 0;overflow-wrap:anywhere}</style></head>
<body><h1>MINA Review</h1><p>${escape(name)} · ${escape(when)} · ${reviewSize(review)}</p>
<p><strong>${escape(reviewVerdict(review.findings))}</strong>${part}</p>
${sections.join("\n") || "<p>No findings.</p>"}
</body></html>
`;
}

export const reviewCsv = (findings: ReviewFinding[]) => csvText([["Level", "Area", "Topic", "Where", "Finding", "What to do"],
  ...findings.map(item => [reviewLevels[item.level], item.area, item.title, item.where, item.message, item.remedy])]);
