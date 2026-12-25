// A cell that starts like a formula would run when a spreadsheet opens the file.
const quote = (value: string | number) => `"${String(value).replace(/^([=+\-@\t\r])/, "'$1").replace(/"/g, '""')}"`;

export const csvText = (lines: (string | number)[][]) => lines.map(line => line.map(quote).join(",")).join("\r\n") + "\r\n";

export function downloadCsv(project: string, name: string, text: string) {
  const url = URL.createObjectURL(new Blob(["\ufeff", text], { type: "text/csv;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = `${project.replace(/[^\w.-]+/g, "-") || "project"}-${name}.csv`;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
