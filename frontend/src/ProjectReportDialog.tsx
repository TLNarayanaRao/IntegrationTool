import type { ComponentProps } from "react";
import ExternalSystemsDialog from "./ExternalSystemsDialog";
import FailureHandlingDialog from "./FailureHandlingDialog";

/** The read-only reports of the Insights menu, loaded together when the first one opens. */
export default function ProjectReportDialog({ report, ...props }: ComponentProps<typeof ExternalSystemsDialog> & ComponentProps<typeof FailureHandlingDialog> & { report: string }) {
  return report === "failures" ? <FailureHandlingDialog {...props}/> : <ExternalSystemsDialog {...props}/>;
}
