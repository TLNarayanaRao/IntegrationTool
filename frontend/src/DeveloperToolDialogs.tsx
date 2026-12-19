import RecordPreview from "./RecordPreview";
import FileUtilities from "./FileUtilities";
import ScheduleLab from "./ScheduleLab";
import PayloadBudget from "./PayloadBudget";
import PayloadMasking from "./PayloadMasking";
import EventFixtureLab from "./EventFixtureLab";
import EncodingLab from "./EncodingLab";
import RetryPlanner from "./RetryPlanner";
import { CsvPreview, UrlInspector } from "./DailyTools";
import { ChecksumTool, QueryStringBuilder, UuidGenerator } from "./IntegrationUtilities";
import { JsonPointerInspector, LineEndingConverter } from "./PayloadInspectionTools";
import TcpPortCheck from "./TcpPortCheck";
import TimestampConverter from "./TimestampConverter";
import JsonLinesValidator from "./JsonLinesValidator";
import PasswordTool from "./PasswordTool";
import DeveloperToolsDialog from "./DeveloperToolsDialog";
import type { DeveloperTool, ToolSample } from "./toolSamples";

export default function DeveloperToolDialogs({ tool, example, onClose, onDownload }: {
  tool: DeveloperTool;
  example?: ToolSample;
  onClose: () => void;
  onDownload: (blob: Blob, name: string) => void;
}) {
  const input = example?.input;
  switch (tool) {
    case "record-join":
    case "record-diff":
      return <RecordPreview tool={tool} initial={input} onClose={onClose}/>;
    case "xml":
    case "json":
      return <FileUtilities initialMode={tool} onClose={onClose}
        sample={example ? { name: "sample-order." + tool, text: example.input } : undefined}/>;
    case "compare":
      return <FileUtilities initialMode={tool} onClose={onClose} comparison={example?.tool === tool ? example.files : undefined}/>;
    case "text":
      return <FileUtilities initialMode={tool} onClose={onClose}
        sample={example?.tool === tool ? example.files[0] : undefined} search={input}/>;
    case "url":
      return <UrlInspector onClose={onClose} initialInput={input}/>;
    case "csv":
      return <CsvPreview onClose={onClose} initialInput={input}/>;
    case "json-pointer":
      return <JsonPointerInspector onClose={onClose} initial={example?.tool === tool ? example : undefined}/>;
    case "line-endings":
      return <LineEndingConverter onClose={onClose} onDownload={onDownload}
        initialFile={example?.tool === tool ? example.files[0] : undefined}/>;
    case "tcp-port": {
      const { hostname, port } = window.location;
      const local = ["localhost", "127.0.0.1", "[::1]"].includes(hostname);
      return <TcpPortCheck onClose={onClose}
        initial={example ? { host: local ? hostname.replace(/^\[|\]$/g, "") : "127.0.0.1", port: (local && port) || "8787" } : undefined}/>;
    }
    case "query":
      return <QueryStringBuilder onClose={onClose} initial={example?.tool === tool ? example.parameters : undefined}/>;
    case "checksum":
      return <ChecksumTool onClose={onClose} initial={example?.tool === tool ? example : undefined}/>;
    case "uuid":
      return <UuidGenerator onClose={onClose} initialCount={example?.tool === tool ? example.count : undefined}/>;
    case "schedule":
      return <ScheduleLab onClose={onClose} onDownload={onDownload} initial={example?.tool === tool ? example : undefined}/>;
    case "budget":
      return <PayloadBudget onClose={onClose} initial={example?.tool === tool ? example : undefined}/>;
    case "mask":
      return <PayloadMasking onClose={onClose} onDownload={onDownload} initial={example?.tool === tool ? example : undefined}/>;
    case "event":
      return <EventFixtureLab onClose={onClose} onDownload={onDownload} initialInput={input}/>;
    case "encoding":
      return <EncodingLab onClose={onClose} initialInput={input}/>;
    case "retry":
      return <RetryPlanner onClose={onClose} initial={example?.tool === tool ? example.retry : undefined}/>;
    case "timestamp":
      return <TimestampConverter onClose={onClose} initialInput={input}/>;
    case "toolkit":
      return <DeveloperToolsDialog onClose={onClose} initialInput={input}/>;
    case "json-lines":
      return <JsonLinesValidator onClose={onClose} onDownload={onDownload} initialInput={input}/>;
    case "password":
      return <PasswordTool onClose={onClose} initialInput={input}/>;
  }
}
