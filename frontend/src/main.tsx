import "./studioFetch";
import { savedArchiveFormat, archiveName } from "./archiveFormats";
import { conditionMistake } from "./conditionSyntax";
import { readTextFile } from "./textFile";
import { deleteGroup, groupsWithinSelection, pasteGroups, pruneGroupMembers } from "./groupEditing";
import { connectionInstalled, groupInstalled, installedPacks, installedPaletteGroups, missingActivityGroup, paletteGroupsUserManaged, sampleInstalled, TRANSPORT_PALETTE_GROUPS } from "./installedGroups";
import { aiDraftChanges, historyLabel, loadAiHistory, rememberAiRequirement } from "./aiBuildHistory";
import { DEFAULT_JBOSS_PROVIDER } from "./jbossMq";
import TransportsDialog from "./TransportsDialog";
import { securityActivityIssues } from "./securityActivities";
import ExecutionDock from "./ExecutionDock";
import ConfigDock from "./ConfigDock";
import "./execution-history.css";
import { debugShortcut, debugShortcuts } from "./debugShortcuts";
import ExecutionLogView, { type ExecutionLogEntry } from "./ExecutionLogView";
import ExecutionEndpoints from "./ExecutionEndpoints";
import RuntimeStatus from "./RuntimeStatus";
import ModalLayer from "./ModalLayer";
import { knownTimeZone } from "./TimerSchedule";
import "./mypyunit-editor.css";
import "./resilience-lab.css";
import type { MypyUnitDraft } from "./MypyUnitDialog";
import {remapSuiteActivities, type ProjectTestSuites} from "./mypyUnitProjectSuites";
import TaskVariablesDialog, { type SharedVariable, type TaskVariable } from "./TaskVariablesDialog";
import type { TrackedField } from "./trackedFields";
import TrackedFieldChips from "./TrackedFieldChips";
import { PropertiesIcon, TaskVariableIcon } from "./VariableIcons";
import { bindSharedVariableConfig, isSharedVariableActivity, literalVariableBinding, sharedVariableForConfig, sharedVariableKey } from "./sharedVariableResources";
import StudioDiagnosticsDialog from "./StudioDiagnosticsDialog";
import { recordStudioDiagnostic } from "./studioDiagnostics";
import StudioMenu, { MenuCommands, StudioSubMenu } from "./StudioMenu";
import FileMenu from "./FileMenu";
import ViewportMenu from "./ViewportMenu";
import { aiApplyBlockers, jumpToAIStep } from "./aiApplyBlockers";
import AIRuleFields, { type AIRuleField } from "./AIRuleFields";
import { projectTabCloseTargets, type TabCloseMode } from "./projectTabClose";
import "./workspace-tabs.css";
import type { ProjectSource } from "./ProjectSourceDialog";
import { pathAfterRemoval, removePackage } from "./packageRemoval";
import { askToDelete } from "./deletePrompt";
import { pickLocalFiles, projectFileExtensions, projectPickerTypes } from "./projectFiles";
import ExplorerFiles, { type FilesDialog } from "./ExplorerFiles";
import { fileBytes, fileFolders, type ProjectFile } from "./resourceFiles";
import IntegrationLibraries, { type LibraryDialogMode, type LibraryOrigin, type LibraryPin } from "./IntegrationLibraries";
import { followRenamedActivities, toggleBreakpointRules, type DebugBreakpointPhase, type DebugBreakpointRule } from "./debugBreakpoints";
import { liveRules, loadDebugProfile, saveDebugProfile } from "./debugProfileStore";
import { rewriteReferences } from "./activitySnippets";
import ActivityPalette from "./ActivityPalette";
import { defaultActivityConfig } from "./activityDefaults";
import { planActivityRename } from "./activityRename";
import { defaultCallTarget, recursiveCalls, taskCallers } from "./taskCalls";
import { duplicateHttpRoutes, listenerPortConflicts, sapListenerConflicts } from "./httpRoutes";
import { explorerMatcher, moveExplorerItem, pasteInto, pasteSource, relinkPasted, type PasteSource } from "./explorerItems";
import { ExplorerFilter, carriesExplorerItem, droppedExplorerItem, explorerKeyDown, startExplorerDrag } from "./ExplorerTools";
import { activityIconUrl } from "./activityIconUrl";
import { freeActivityPosition, insideCanvas, pasteOffset, separateStackedActivities } from "./activityPlacement";
import "./debug-input-cases.css";
import ExecutionSetupDialog from "./ExecutionSetupDialog";
import type { SavedLaunchInputs } from "./launchInputs";
import { insertNextStep } from "./stepInsertion";
import { executedActivities, executedTransitions, failedActivities } from "./runFailures";
import { declaredProperties, fillProperties, propertyReferences } from "./propertyNames";
import { type LaunchOptions, type SetupMode, type SubtaskInputFormat, type TaskLaunch } from "./executionSetup";
import "./api-blueprint.css";
import JiraStoryDialog, { jiraInsertionTransitions, type JiraProjectSeed, type JiraStoryChange } from "./JiraStoryDialog";
import { validateAiDraftIds, appendAiDraftTasks, mergeAiSuites, reuseAiDraftSchemas, rebindAiAssets } from "./aiDraftTasks";
import { closeTaskEditors, discardedActivityNames, discardTaskChanges, projectContent, rememberClosedTaskEditors, taskTabsAfterRestore, trackTaskChanges, unsavedTaskIds, type ActivityRename, type CloseEditorsMode } from "./taskEditors";
import { arrowStep, connectedActivities, joinLoop, loopAt, movedTogether, toggledSelection } from "./activitySelection";
import { errorText } from "./apiError";
import { openProjectLock, ProjectLockedError, ProjectLockKeeper, releaseProjectLocks, USER_NAME, userName, type LockedProject } from "./projectLocks";
import { ProjectHistory } from "./projectHistory";
import { DelayedWrite, ProjectWriter } from "./projectWriter";
import StudioCommands, { type StudioCommand } from "./StudioCommands";
import { isEventActivity, mcpToolTasks, starterMode, taskEntryActivities, taskEntryMode } from "./taskEntry";
import { configureRouterSample, routerTemplateFile } from "./routerSample";
import TaskEntryIcon from "./TaskEntryIcon";
import ActivityIcon from "./ActivityIcon";
import { activityIconAsset, builtInActivityLabel, connectionIconUrl } from "./studioIcons";
import { mapMcpTools, pinTaskCalls, studioEnvironmentEnabled, newStudioId, resolveWorkspaceSubtask, schemaObjectName, studioNameKey, studioObjectName, workspaceNameConflict } from "./studioObjectName";
import { isTaskSelectionChange, locationKey, navigationIndex, recentNavigationEntries, rememberLocation, type StudioLocation, type StudioNavigation } from "./studioNavigation";
import { ClipboardCheck, GitCompare, History as HistoryIcon, Pencil, Replace, SquareFunction, TextSearch, Unlink, FlaskConical } from "lucide-react";
import { ArrowLeft, ArrowRight, Binary, CalendarClock, Clock, Fingerprint, Focus, Hash, Link2, Maximize, Ruler, Server, Wrench } from "lucide-react";
import { RecentLocations } from "./EditorNavigation";
import "./project-search.css";
import { describeGroupWiring, groupCatalog, groupCategories, groupTypes, type GroupType } from "./groupDesigner";
import type { InputTargetRequest } from "./InputTargetSearch";
import type { InputTarget } from "./inputTargetNavigation";
import ValidationReview, { type ValidationIssue } from "./ValidationReview";
import { WorkspaceFront } from "./workspaceFront";
import AttentionCenter, { type AttentionLaunch } from "./AttentionCenter";
import type { AssetReferenceTarget, SearchLocation } from "./projectSearch";
import type { DeleteReference } from "./deleteReferences";
import "./execution-analytics.css";
import { transitionLanes } from "./transitionIndex";
import { PropertyContext } from "./PropertyField";
import LookupResources, {LookupContext, resolvedTables, type Resources as LookupTables} from "./LookupResources";
import {Blocks, ImageDown, ListTree, Map as MapIcon, Palette, StickyNote, Table2, Tags} from "lucide-react";
import React, { Component, ErrorInfo, useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import AboutMina from "./AboutMina";
import { FontControl, useFontPreferences } from "./FontControls";
import { flushSync } from "react-dom";
import { createRoot } from "react-dom/client";
import {
  Activity,
  AlignHorizontalSpaceAround,
  AlignVerticalSpaceAround,
  AlertTriangle,
  ArrowDown,
  ArrowUp,
  BookOpen,
  Boxes,
  Bug,
  Cable,
  CheckCircle2,
  ChevronDown,
  ChevronRight,
  PanelBottomClose,
  PanelTopClose,
  PanelTopOpen,
  PencilRuler,
  PanelBottomOpen,
  CirclePlay,
  ClipboardCopy,
  ClipboardPaste,
  Cloud,
  CodeXml,
  Database,
  Download,
  Folder,
  FolderOpen,
  Globe,
  HardDrive,
  MessageSquare,
  LoaderCircle,
  Maximize2,
  Minimize2,
  Monitor,
  Network,
  Package,
  Pause,
  Plus,
  Radio,
  Save,
  Search,
  Scissors,
  Settings2,
  Shield,
  ShieldCheck,
  ShieldAlert,
  SkipForward,
  Sparkles,
  Square,
  Ticket,
  Trash2,
  Undo2,
  Upload,
  Redo2,
  Workflow,
  WandSparkles,
  Zap,
} from "lucide-react";
import SchemaStudio, { SchemaDoc } from "./SchemaStudio";
import { prepareSampleContractRefresh, relinkRenamedSchema } from "./sampleContractRefresh";
import { sampleMappingImpact } from "./sampleMappingImpact";
import { inheritedIdocDefinition, isIdocParser, usesJidocLibrary } from "./idocParser";
import ActivityEditor, { activityContract, activityReferenceName, activityMappingIssues, activityInputMappingTypes, activityGroupVariables, boundaryFields, possibleTaskExceptions, DataSourcePane, upstreamActivitySources } from "./ActivityEditor";
import TransitionConditionEditor from "./TransitionConditionEditor";
import { GENERAL_FAULT, handledExceptionTypes, planExceptionHandlers } from "./catchAIHandlers";
import { aiRequestError, readJsonBody } from "./aiRequestErrors";
import AIDeveloperPanel from "./AIDeveloperPanel";
import { activityCircuitDefaults, supportsActivityCircuit, supportsOutboundRetry } from "./activityResilience";
import HttpEndpointSetup, { HttpEndpointFields, endpointConfig, isHttpEndpoint, newEndpointDraft, type EndpointConfig } from "./HttpEndpointSetup";
import type { ConnectionKind, CreateConnection, SharedConnection } from "./SharedConnectionSelect";
import { DEFAULT_PACKAGE, PackageDialog as ObjectPackageDialog, PackageTree, packagePath, packagePaths, renamedPackagePath, type PackageCatalog, type PackageCategory } from "./ProjectPackages";
import HomeRoutes from "./HomeRoutes";
import { themeOptions } from "./themeOptions";
import ThemeBackdrop, { hasThemeMotion, isDynamicTheme, isStillTheme, themeScene } from "./ThemeBackdrop";
import ActivityPicker from "./ActivityPicker";
import CanvasMagnifier from "./CanvasMagnifier";
import { centeredCanvasScroll, fitCanvasView, focusCanvasView, MAX_CANVAS_ZOOM, MIN_MANUAL_CANVAS_ZOOM, wheelZoomView, type CanvasPoint } from "./canvasViewport";
import type { CurlRequest } from "./curlCommand";
import type { SavedProject } from "./savedProjects";
import { StudioNotice } from "./StudioNotice";
import { activityWireGeometry, arrowProblem, idleTransitions, transitionEndProblem } from "./canvasWires";
import DataNodeIcon from "./DataNodeIcon";
import DebugJobData from "./DebugJobData";
import { copyTask } from "./copyTask";
import { addNote, changeNote, freeNotePlace, normalizeNotes, notesFull, removeNote, type TaskNote } from "./taskNotes";
import { repairCopiedTask } from "./repairCopiedTask";
import "./developer-tools.css";
import "./file-utilities.css";
import "./file-utilities-layout.css";
import type { DeveloperTool, ToolSample } from "./toolSamples";
import "./styles.css";
import "./designer.css";
import "./properties.css";
import "./transition-fix.css";
import "./canvas-selection.css";
import "./activity-packs.css";
import "./studio-shell.css";
import "./schema-studio.css";
import "./task-runtime.css";
import "./debug-tools.css";
import "./themes.css";
import "./seasonal-themes.css";
import "./activity-editor.css";
import "./explorer-enhancements.css";
import "./mapper-studio.css";
import "./popup-enhancements.css";
import "./mapping-fixes.css";
import "./messaging-enhancements.css";
import "./studio-ribbon.css";
import ResponsiveRibbon from "./ResponsiveRibbon";
import "./packaging-target.css";
import "./home-screen.css";
import "./groups.css";
import "./plain-themes.css";
import "./workspace-themes.css";
import "./dynamic-themes.css";
import "./studio-themes-2026.css";
import "./configuration-layout.css";
import "./primary-actions.css";
import { deferredDialog } from "./deferredDialog";
import ResourceVendorIcon from "./ResourceVendorIcon";
import SampleGallery from "./SampleGallery";
import ResourceFolders, { type ResourceTarget } from "./ResourceFolders";
import ProjectTests, { copyTestSuite, removeTestSuite } from "./ProjectTests";
import { folderClick, TreeBox, TreeLevel, TreeNode } from "./ExplorerTree";
import "./explorer-tree.css";
import "./compact-bars.css";
import "./control-feel.css";
import { canJoinLoop, leaveLoop, loopSetupProblem, loopSummary, loopWiringProblems, loopFrames, loopsForDrop, moveIntoLoops } from "./loopCanvas";
import ConnectionConfig from "./ConnectionConfig";

const TaskDetailsDialog = deferredDialog(() => import("./TaskDetailsDialog"));
const SharedConnectionDialog = deferredDialog<any>(() => import("./SharedConnectionDialog"));

const PackageDialog = deferredDialog(() => import("./PackageDialog"));
const DebugToolsDialog = deferredDialog(() => import("./DebugToolsDialog"));
const ExecutionHistory = deferredDialog(() => import("./ExecutionHistory"));
const ProjectVersionsDialog = deferredDialog(() => import("./ProjectVersionsDialog"));
const SnippetsDialog = deferredDialog(() => import("./SnippetsDialog"));
const TrackedFieldsDialog = deferredDialog(() => import("./TrackedFieldsDialog"));
const MypyUnitDialog = deferredDialog(() => import("./MypyUnitDialog"));
const EnvironmentCompareDialog = deferredDialog(() => import("./EnvironmentCompareDialog"));
const ProjectReportDialog = deferredDialog(() => import("./ProjectReportDialog"));
const ProjectReviewDialog = deferredDialog(() => import("./ProjectReviewDialog"));
const CallMapDialog = deferredDialog(() => import("./CallMapDialog"));
const FunctionReferenceDialog = deferredDialog(() => import("./FunctionReferenceDialog"));
const ConnectionTestDialog = deferredDialog(() => import("./ConnectionTestDialog"));
const DeploymentExplorer = deferredDialog(() => import("./DeploymentExplorer"));
const DebugTraceDialog = deferredDialog(() => import("./DebugTraceDialog"));
const EventContracts = deferredDialog(() => import("./EventContracts"));
const ApiBlueprint = deferredDialog(() => import("./ApiBlueprint"));
const AIRequirementGallery = deferredDialog(() => import("./AIRequirementGallery"));
const CanvasNotes = React.lazy(() => import("./CanvasNotes"));
const CanvasOverview = React.lazy(() => import("./CanvasOverview"));
const SavedProjectList = React.lazy(() => import("./SavedProjectList"));
const CurlRequestDialog = deferredDialog(() => import("./CurlRequestDialog"));
const AIUnderstandingPanel = React.lazy(() => import("./AIUnderstandingPanel"));
const AIInsightsDialog = deferredDialog(() => import("./AIInsightsDialog"));

// Optimistic concurrency: the runtime returns the stored project revision on
// every project read and write; writes send it back as If-Match so a project
// changed elsewhere is never overwritten silently.
const projectRevisions = new Map<string, string>();
function rememberProjectRevision(id: unknown, response: Response) {
  const tag = response.headers.get("X-MINA-Project-Revision") || response.headers.get("ETag")?.replace(/^W\//, "").replace(/^"|"$/g, "");
  if (typeof id === "string" && id && tag) projectRevisions.set(id.toLowerCase(), tag);
}
function putProjectRequest(id: string, body: string, options: { autosave?: boolean; revision?: string } = {}) {
  const revision = options.revision ?? projectRevisions.get(id.toLowerCase());
  return fetch(`/api/projects/${id}`, {
    method: "PUT",
    headers: { "content-type": "application/json", ...(options.autosave ? { "x-mina-autosave": "true" } : {}),
      ...(revision ? { "If-Match": `"${revision}"` } : {}) },
    body,
  }).then(response => { if (response.ok) rememberProjectRevision(id, response); return response; });
}
/** The stored revision when a write was rejected because the project changed elsewhere. */
async function projectRevisionConflict(response: Response): Promise<string | null> {
  if (response.status !== 409) return null;
  const detail = (await response.clone().json().catch(() => null))?.detail;
  return detail?.code === "project_revision_conflict" ? String(detail.currentRevision ?? "") : null;
}
const cancelledOperation = (message: string) => Object.assign(new Error(message), { name: "AbortError" });
type StudioChoice = { title: string; message: string; actions: Array<{ id: string; label: string; primary?: boolean }>; resolve: (choice: string) => void };
function StudioChoiceDialog({ choice, onChoose }: { choice: StudioChoice; onChoose: (id: string) => void }) {
  return <ModalLayer><section className="runtime-modal studio-choice-dialog" role="alertdialog" aria-modal="true" aria-labelledby="studio-choice-title"
    onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onChoose("cancel"); } }}>
    <header><b id="studio-choice-title">{choice.title}</b><button type="button" aria-label="Cancel" onClick={() => onChoose("cancel")}>×</button></header>
    <main><p style={{ whiteSpace: "pre-line", overflowWrap: "anywhere" }}>{choice.message}</p></main>
    <footer><button type="button" onClick={() => onChoose("cancel")}>{choice.actions.length ? "Cancel" : "Close"}</button>
      {choice.actions.map(action => <button type="button" key={action.id} className={action.primary ? "primary" : undefined} onClick={() => onChoose(action.id)}>{action.label}</button>)}</footer>
  </section></ModalLayer>;
}

/** Stable function that always calls the latest render's callback (for window listeners). */
function useLatestCallback<Args extends unknown[], Result>(callback: (...args: Args) => Result) {
  const latest = useRef(callback);
  useLayoutEffect(() => { latest.current = callback; });
  return React.useCallback((...args: Args) => latest.current(...args), []);
}
const LostProjectDialog = deferredDialog(() => import("./LostProjectDialog"));
const ExecutionAnalytics = deferredDialog(() => import("./ExecutionAnalytics"));
const DeveloperToolDialogs = deferredDialog(() => import("./DeveloperToolDialogs"));
const ProjectSearch = deferredDialog(() => import("./ProjectSearchDialog"));
const PropertyEditor = deferredDialog(() => import("./PropertyEditorDialog"));

const Braces = DataNodeIcon;
const EDITABLE_CONTROL_SELECTOR =
  'input:not([disabled]), textarea:not([disabled]), select:not([disabled]), [contenteditable="true"], [role="textbox"], [data-keyboard-input="true"]';

function editableControlFromEvent(event: Event): HTMLElement | null {
  for (const item of event.composedPath?.() || []) {
    if (item instanceof HTMLElement && item.matches(EDITABLE_CONTROL_SELECTOR)) return item;
  }
  const target = event.target;
  return target instanceof Element ? target.closest<HTMLElement>(EDITABLE_CONTROL_SELECTOR) : null;
}

function eventBelongsToEditableControl(event: Event) {
  return editableControlFromEvent(event) !== null;
}
type Kind =
  | "start"
  | "timer"
  | "call_task"
  | "http"
  | "http_listener"
  | "http_response"
  | "rest"
  | "soap"
  | "file"
  | "ftp"
  | "sftp"
  | "jdbc"
  | "snowflake"
  | "amqp"
  | "excel"
  | "xml"
  | "json"
  | "flat"
  | "avro"
  | "mapper"
  | "script_transform"
  | "transform"
  | "ai_transform"
  | "log"
  | "confirm"
  | "catch"
  | "throw"
  | "rethrow"
  | "ems"
  | "jms"
  | "kafka"
  | "pubsub"
  | "sap"
  | "java"
  | "python"
  | "basic"
  | "end";
type Node = {
  id: string;
  type: Kind;
  name: string;
  position: { x: number; y: number };
  config: Record<string, any>;
};
export type Edge = {
  id: string;
  source: string;
  target: string;
  label?: string;
  type?: "success" | "success_condition" | "success_no_match" | "error";
  condition?: string;
  bw_xpath?: { version: string; variables: Record<string, string>; namespaces: Record<string, string> } | null;
  color?: string;
};
export type Task = {
  id: string;
  name: string;
  kind: "starter" | "subtask";
  description?: string;
  package_path?: string;
  activities: Node[];
  transitions: Edge[];
  input_schema?: Record<string, any>;
  output_schema?: Record<string, any>;
  task_variables?: TaskVariable[];
  tracked_fields?: TrackedField[];
  notes?: TaskNote[];
  library_contract?: {input: string | Record<string, any>; output: string | Record<string, any>};
  groups?: GroupDefinition[];
  library_origin?: LibraryOrigin | null;
};
type GroupDefinition = { id: string; type: GroupType; name: string; member_activity_ids: string[]; config: Record<string, any>; position: { x: number; y: number }; size?: { width: number; height: number }; parent_group_id?: string | null };

function taskVariableReferenceOwners(task: Task, name: string): string[] {
  const reference = new RegExp(`\\$\\{vars\\.${name}(?=[.\\[}])`);
  const uses = (value: unknown): boolean => {
    if (typeof value === "string") return !value.startsWith("__mina_constant__:") && reference.test(value);
    return !!value && typeof value === "object" && Object.values(value).some(uses);
  };
  return [...new Set([
    ...task.activities.filter(activity => {
      const config = activity.config || {};
      return (activity.type === "basic" && ["assign", "get_process_variable"].includes(config.operation) &&
        (config.variable === name || literalVariableBinding(config.inputMappings?.variable) === name)) || uses(config);
    }).map(activity => activity.name),
    ...(task.groups || []).filter(group => uses(group.config)).map(group => group.name),
    ...task.transitions.filter(edge => uses(edge.condition)).map(edge => edge.label || edge.id),
  ])];
}

type Resource = SharedConnection;
type Property = {
  key: string;
  value: any;
  data_type:
    | "string"
    | "integer"
    | "long"
    | "number"
    | "boolean"
    | "dateTime"
    | "password"
    | "json";
};
export type Project = {
  id: string;
  name: string;
  description: string;
  resources: Resource[];
  packaging: Record<string, any>;
  schemas: SchemaDoc[];
  lookup_tables?: LookupTables;
  shared_variables?: SharedVariable[];
  object_packages?: PackageCatalog;
  custom_functions: Array<{ id: string; name: string; parameters: string[]; expression: string; description?: string }>;
  properties: Record<string, Property[]>;
  active_environment: string;
  tasks: Task[];
  active_task_id: string;
  process?: any;
  libraries?: LibraryPin[];
  test_suites?: ProjectTestSuites;
  /** Resources > Files and the user's own folders beside it. */
  files?: ProjectFile[];
  file_folders?: string[];
};

class StudioErrorBoundary extends Component<React.PropsWithChildren, { error: Error | null }> {
  state: { error: Error | null } = { error: null };

  static getDerivedStateFromError(error: Error) {
    return { error };
  }

  componentDidCatch(error: Error, info: ErrorInfo) {
    recordStudioDiagnostic("studio.render_error");
    console.error("MINA Studio render failure", error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <main style={{ minHeight: "100vh", display: "grid", placeItems: "center", padding: 32, background: "#08131f", color: "#d9efff", fontFamily: "system-ui, sans-serif" }}>
        <section style={{ maxWidth: 680, width: "100%", padding: 28, border: "1px solid #d35c68", borderRadius: 14, background: "#102333", boxShadow: "0 18px 60px #0008" }}>
          <h1 style={{ marginTop: 0 }}>Studio recovered from a screen error</h1>
          <p>The editor stopped rendering, but the saved project remains in the local runtime. Reload the Studio and use Project → Refresh or Open to continue.</p>
          <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere", color: "#ffb7bd" }}>{this.state.error.message}</pre>
          <button type="button" onClick={() => window.location.reload()} style={{ padding: "10px 16px", borderRadius: 8, cursor: "pointer" }}>Reload Studio</button>
        </section>
      </main>
    );
  }
}
/** variant: a provider preset of a shared activity type, e.g. "jboss" for JBoss MQ activities that run as JMS. */
type Def = { type: Kind; operation?: string; label: string; asset: string; variant?: string };
type ActivityPlacement = { x: number; y: number; connectFrom?: string; insertNext?: boolean };
const normalizeTaskKinds = (tasks: Task[]): Task[] => {
  if (!tasks.some(task => task.kind === "starter" && taskEntryMode(task) === "subtask")) return tasks;
  return tasks.map(task => task.kind === "starter" && taskEntryMode(task) === "subtask"
    ? { ...task, kind: "subtask" } : task);
};
const ai = (asset: string) => (
  <ActivityIcon asset={asset} />
);
function IntegrationApplicationIcon(props: React.SVGProps<SVGSVGElement>) {
  return (
    <svg {...props} aria-hidden="true" viewBox="0 0 24 24" width="24" height="24"
      fill="none" stroke="currentColor" strokeWidth="1.65" strokeLinecap="round" strokeLinejoin="round">
      <path d="M3.5 20h17a1.5 1.5 0 0 0 1.5-1.5v-11A1.5 1.5 0 0 0 20.5 6H11L8.5 3.5h-5A1.5 1.5 0 0 0 2 5v13.5A1.5 1.5 0 0 0 3.5 20Z"/>
      <path d="M9.5 13h3m0 0v-3h2m-2 3v3h2"/>
      <circle cx="8" cy="13" r="1.5"/>
      <circle cx="16" cy="10" r="1.5"/>
      <circle cx="16" cy="16" r="1.5"/>
    </svg>
  );
}
const packs: { name: string; icon: any; items: Def[] }[] = [
  {
    name: "Starters & Tasks",
    icon: Workflow,
    items: [
      {
        type: "start",
        operation: "start",
        label: "Start",
        asset: "start-play",
      },
      {
        type: "timer",
        operation: "schedule",
        label: "Scheduler",
        asset: "scheduler.svg",
      },
      {
        type: "call_task",
        operation: "call",
        label: "Call Sub Task",
        asset: "call-sub-task.svg",
      },
      {
        type: "end",
        operation: "end",
        label: "End",
        asset: "end-stop.svg",
      },
    ],
  },
  {
    name: "File",
    icon: HardDrive,
    items: [
      ["read", "Read File", "FileRead"],
      ["read_batch_delimited", "Read Delimited File Batches", "FileRead"],
      ["read_batch_text", "Read Flat File Batches", "FileRead"],
      ["read_batch_xml", "Read XML File Batches", "xml-parse.svg"],
      ["read_batch_json", "Read JSON File Batches", "json-parse.svg"],
      ["write", "Write File", "FileWrite"],
      ["list", "List Files", "file-list"],
      ["delete", "Delete File", "file-delete"],
      ["rename", "Rename File", "file-rename"],
      ["copy", "Copy File", "file-copy"],
      ["checksum", "File Checksum", "file-list"],
      ["compare_content", "Compare File Content", "file-list"],
      ["mkdir", "Create Directory", "file-tools"],
      ["exists", "File Exists", "file-list"],
      ["path_parts", "File Path Parts", "file-tools"],
      ["wait", "Wait for File", "file-poller"],
      ["poll", "File Poller", "file-poller"],
    ].map(
      ([operation, label, asset]) =>
        ({ type: "file", operation, label, asset }) as Def,
    ),
  },
  {
    name: "FTP",
    icon: Globe,
    items: [
      ["get", "FTP Get", "ftp-get"],
      ["put", "FTP Put", "ftp-put"],
      ["delete", "FTP Delete", "ftp-delete"],
      ["dir", "FTP Directory", "ftp-dir"],
      ["change_dir", "FTP Change Directory", "ftp-change-dir"],
    ].map(
      ([operation, label, asset]) =>
        ({ type: "ftp", operation, label, asset }) as Def,
    ),
  },
  {
    name: "SFTP",
    icon: Globe,
    items: [
      ["get", "SFTP Get", "sftp-get"],
      ["put", "SFTP Put", "sftp-put"],
      ["delete", "SFTP Delete", "sftp-delete"],
      ["dir", "SFTP Directory", "sftp-dir"],
      ["change_dir", "SFTP Change Directory", "sftp-change-dir"],
    ].map(
      ([operation, label, asset]) =>
        ({ type: "sftp", operation, label, asset }) as Def,
    ),
  },
  {
    name: "HTTP & APIs",
    icon: Globe,
    items: [
      {
        type: "http_listener",
        operation: "listen",
        label: "HTTP Listener",
        asset: "http-listener.svg",
      },
      {
        type: "http",
        operation: "request",
        label: "HTTP Request",
        asset: "http-request.svg",
      },
      { type: "http", operation: "sse_read", label: "Read Server-Sent Events", asset: "http-request.svg" },
      { type: "http", operation: "websocket_exchange", label: "WebSocket Exchange", asset: "http-request.svg" },
      { type: "http", operation: "write_precondition", label: "HTTP Write Preconditions", asset: "http-response.svg" },
      { type: "basic", operation: "graphql_invoke", label: "GraphQL Invoke", asset: "graphql.svg" },
      { type: "basic", operation: "grpc_invoke", label: "gRPC Invoke", asset: "http-request.svg" },
      { type: "basic", operation: "odata_query", label: "OData Query", asset: "odata-query.svg" },
      { type: "basic", operation: "mcp_server", label: "MCP Server", asset: "mcp-server.svg" },
      {
        type: "http_response",
        operation: "response",
        label: "HTTP Response",
        asset: "http-response.svg",
      },
      {
        type: "rest",
        operation: "receiver",
        label: "REST API Receiver",
        asset: "rest-receiver.svg",
      },
      {
        type: "rest",
        operation: "invoke",
        label: "REST API Invoke",
        asset: "rest-invoke.svg",
      },
      {
        type: "soap",
        operation: "service",
        label: "SOAP Service",
        asset: "soap-service.svg",
      },
      {
        type: "soap",
        operation: "request_reply",
        label: "SOAP Request Reply",
        asset: "soap-request-reply.svg",
      },
    ],
  },
  {
    name: "EMS",
    icon: MessageSquare,
    items: [
      ["queue_receiver", "EMS Queue Receiver", "ems-queue-receiver.svg"],
      ["topic_subscriber", "EMS Topic Subscriber", "ems-topic-subscriber.svg"],
      ["send", "EMS Queue Sender", "ems-queue-sender.svg"],
      ["publish", "EMS Topic Publisher", "ems-topic-publisher.svg"],
      ["request_reply", "EMS Request Reply", "ems-request-reply.svg"],
      ["reply", "EMS Reply", "ems-reply.svg"],
    ].map(
      ([operation, label, asset]) =>
        ({ type: "ems", operation, label, asset }) as Def,
    ),
  },
  {
    name: "JMS",
    icon: MessageSquare,
    items: [
      ["get_queue_message", "Get JMS Queue Message", "jms-get.svg"],
      ["receive_message", "JMS Receive Message", "jms-receive.svg"],
      ["request_reply", "JMS Request Reply", "jms-request-reply.svg"],
      ["send_message", "JMS Send Message", "jms-send.svg"],
      ["reply_message", "Reply to JMS Message", "jms-reply.svg"],
      ["wait_request", "Wait for JMS Request", "jms-wait.svg"],
    ].map(([operation, label, asset]) => ({ type: "jms", operation, label, asset }) as Def),
  },
  {
    // JBoss MQ runs on the JMS engine with a JBoss connection (JNDI presets for
    // WildFly/EAP Artemis, EAP 6 HornetQ and JBoss AS JBoss MQ).
    name: "JBoss MQ",
    icon: MessageSquare,
    items: [
      ["receive_message", "JBoss MQ Receive Message", "jboss-receive.svg"],
      ["get_queue_message", "JBoss MQ Get Queue Message", "jboss-get.svg"],
      ["send_message", "JBoss MQ Send Message", "jboss-send.svg"],
      ["request_reply", "JBoss MQ Request Reply", "jboss-request-reply.svg"],
      ["reply_message", "JBoss MQ Reply", "jboss-reply.svg"],
      ["wait_request", "JBoss MQ Wait for Request", "jboss-wait.svg"],
    ].map(([operation, label, asset]) => ({ type: "jms", operation, label, asset, variant: "jboss" }) as Def),
  },
  {
    name: "Kafka",
    icon: Radio,
    items: [
      ["receive", "Kafka Receive Message", "kafka-receive.svg"],
      ["send", "Kafka Send Message", "kafka-send.svg"],
      ["get", "Kafka Get Messages", "kafka-get.svg"],
    ].map(
      ([operation, label, asset]) =>
        ({ type: "kafka", operation, label, asset }) as Def,
    ),
  },
  {
    name: "GCP Pub/Sub",
    icon: Cloud,
    items: [
      ["subscribe", "Pub/Sub Subscriber", "pubsub-subscriber.svg"],
      ["publish", "Pub/Sub Publisher", "pubsub-publisher.svg"],
    ].map(
      ([operation, label, asset]) =>
        ({ type: "pubsub", operation, label, asset }) as Def,
    ),
  },
  {
    name: "SAP ECC",
    icon: Database,
    items: [
      ["dynamic_connection", "Dynamic Connection", "sap-dynamic-connection"],
      ["idoc_acknowledgment", "IDoc Acknowledgment", "sap-idoc-ack"],
      ["idoc_confirmation", "IDoc Confirmation", "sap-idoc-confirm"],
      ["idoc_converter", "IDoc Converter", "sap-idoc-converter"],
      ["idoc_listener", "IDoc Listener", "sap-idoc-listener"],
      ["idoc_parser", "IDoc Parser", "sap-idoc-parser"],
      ["idoc_reader", "IDoc Reader", "sap-idoc-reader"],
      ["post_idoc", "Post IDoc to SAP", "sap-post-idoc"],
      ["idoc_renderer", "IDoc Renderer", "sap-idoc-renderer"],
      ["rfc_bapi_listener", "RFC BAPI Listener", "sap-rfc-listener"],
      ["invoke_rfc_bapi", "Invoke RFC BAPI in SAP", "sap-rfc-invoke"],
      ["reply_rfc_bapi", "Reply from RFC BAPI in SAP", "sap-rfc-reply"],
      ["read_table", "Read Table", "sap-read-table"],
    ].map(
      ([operation, label, asset]) =>
        ({ type: "sap", operation, label, asset }) as Def,
    ),
  },
  {
    name: "JDBC",
    icon: Database,
    items: [
      ["insert", "JDBC Create", "JDBC-Create"],
      ["update", "JDBC Update", "JDBC-Update"],
      ["query", "JDBC Query", "JDBC-Query"],
      ["metadata", "JDBC Metadata", "JDBC-Query"],
      ["health_check", "JDBC Health Check", "JDBC-Query"],
      ["truncate", "JDBC Truncate", "JDBC-Delete"],
      ["delete", "JDBC Delete", "JDBC-Delete"],
      ["call", "Stored Procedure", "JDBC-StoredProc"],
      ["dynamic", "Dynamic SQL", "JDBC-Query"],
    ].map(
      ([operation, label, asset]) =>
        ({ type: "jdbc", operation, label, asset }) as Def,
    ),
  },
  {
    name: "Snowflake",
    icon: Database,
    items: [
      ["insert", "Snowflake Insert", "snowflake-insert.svg"],
      ["query", "Snowflake Query", "snowflake-query.svg"],
      ["update", "Snowflake Update", "snowflake-update.svg"],
      ["delete", "Snowflake Delete", "snowflake-delete.svg"],
      ["bulk_load", "Snowflake Bulk Load", "snowflake-bulk-load.svg"],
    ].map(([operation, label, asset]) => ({ type: "snowflake", operation, label, asset }) as Def),
  },
  {
    name: "AMQP",
    icon: Radio,
    items: [
      ["receive", "AMQP Receive Message", "amqp-receive.svg"],
      ["get", "AMQP Get Message", "amqp-get.svg"],
      ["send", "AMQP Send Message", "amqp-send.svg"],
      ["dead_letter", "AMQP Dead Letter Message", "amqp-dead-letter.svg"],
    ].map(([operation, label, asset]) => ({ type: "amqp", operation, label, asset }) as Def),
  },
  {
    name: "Data",
    icon: CodeXml,
    items: [
      { type: "xml", operation: "parse", label: "Parse XML", asset: "xml-parse.svg" },
      { type: "xml", operation: "render", label: "Render XML", asset: "xml-render.svg" },
      { type: "json", operation: "parse", label: "Parse JSON", asset: "json-parse.svg" },
      {
        type: "json",
        operation: "render",
        label: "Render JSON",
        asset: "json-render.svg",
      },
      { type: "avro", operation: "parse", label: "Parse Avro", asset: "data-parse.svg" },
      { type: "avro", operation: "render", label: "Render Avro", asset: "data-render.svg" },
      { type: "basic", operation: "yaml_parse", label: "Parse YAML", asset: "data-parse.svg" },
      { type: "basic", operation: "yaml_render", label: "Render YAML", asset: "data-render.svg" },
      { type: "basic", operation: "protobuf_parse", label: "Parse Protobuf", asset: "data-parse.svg" },
      { type: "basic", operation: "protobuf_render", label: "Render Protobuf", asset: "data-render.svg" },
      { type: "basic", operation: "copybook_parse", label: "Parse COBOL Copybook Records", asset: "data-parse.svg" },
      { type: "basic", operation: "copybook_render", label: "Render COBOL Copybook Records", asset: "data-render.svg" },
      { type: "basic", operation: "copybook_layout", label: "Describe COBOL Copybook", asset: "data-parse.svg" },
      { type: "flat", operation: "parse", label: "Parse Data", asset: "data-parse.svg" },
      {
        type: "flat",
        operation: "render",
        label: "Render Data",
        asset: "data-render.svg",
      },
      { type: "excel", operation: "read", label: "Read Excel Workbook", asset: "excel-read.svg" },
      { type: "excel", operation: "write", label: "Write Excel Workbook", asset: "excel-write.svg" },
      { type: "basic", operation: "compress_payload", label: "Compress Payload", asset: "data-render.svg" },
      { type: "basic", operation: "decompress_payload", label: "Decompress Payload", asset: "data-parse.svg" },
      { type: "basic", operation: "pack_zip_payload", label: "Pack ZIP Archive", asset: "data-render.svg" },
      { type: "basic", operation: "unpack_zip_payload", label: "Unpack ZIP Archive", asset: "data-parse.svg" },
      { type: "basic", operation: "transcode_payload_text", label: "Transcode Text", asset: "script-transform.svg" },
    ],
  },
  {
    name: "General",
    icon: Activity,
    items: [
      { type: "mapper", operation: "map", label: "DataCompose", asset: "mapper-symbol.svg" },
      { type: "script_transform", operation: "transform", label: "Transform", asset: "script-transform.svg" },
      { type: "log", operation: "write", label: "Log", asset: "log" },
      { type: "catch", operation: "catch", label: "Catch Exception", asset: "catch-exception.svg" },
      { type: "throw", operation: "throw", label: "Throw Exception", asset: "throw-exception.svg" },
      { type: "rethrow", operation: "rethrow", label: "Rethrow Exception", asset: "rethrow-exception.svg" },
      { type: "confirm", operation: "acknowledge", label: "Confirm Message", asset: "general-confirm.svg" },
      {
        type: "java",
        operation: "invoke",
        label: "Java Activity",
        asset: "java-invoke.svg",
      },
      { type: "python", operation: "invoke", label: "Python Invoke", asset: "python-invoke.svg" },
      { type: "basic", operation: "external_command", label: "External Command", asset: "external-command.svg" },
      { type: "basic", operation: "assign", label: "Assign", asset: "general-assign.svg" },
      { type: "basic", operation: "get_process_variable", label: "Get Task Variable", asset: "general-task-variable-get.svg" },
      { type: "basic", operation: "checkpoint", label: "Checkpoint", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "watermark_read", label: "Read Watermark", asset: "general-task-variable-get.svg" },
      { type: "basic", operation: "watermark_save", label: "Save Watermark", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "deduplicate", label: "Deduplicate Message", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "message_receipt", label: "Message Receipt", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "replay_messages", label: "Replay Messages", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "aggregate_messages", label: "Aggregate Messages", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "control_totals", label: "Check Control Totals", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "join_records", label: "Join Records", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "compare_records", label: "Compare Record Sets", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "split_records", label: "Split Records", asset: "general-checkpoint.svg" },
      { type: "basic", operation: "sleep", label: "Sleep", asset: "general-sleep.svg" },
      { type: "basic", operation: "get_shared_variable", label: "Get Shared Variable", asset: "general-shared-get.svg" },
      { type: "basic", operation: "set_shared_variable", label: "Set Shared Variable", asset: "general-shared-set.svg" },
    ],
  },
  {
    name: "Integration Patterns",
    icon: Workflow,
    items: [
      { type: "basic", operation: "cache_get", label: "Cache Get", asset: "pattern-cache.svg" },
      { type: "basic", operation: "cache_put", label: "Cache Put", asset: "pattern-cache.svg" },
      { type: "basic", operation: "cache_delete", label: "Cache Delete", asset: "pattern-cache.svg" },
      { type: "basic", operation: "rate_limit", label: "Rate Limit", asset: "pattern-rate-limit.svg" },
      { type: "basic", operation: "claim_check_store", label: "Claim Check Store", asset: "pattern-claim-check.svg" },
      { type: "basic", operation: "claim_check_retrieve", label: "Claim Check Retrieve", asset: "pattern-claim-check.svg" },
      { type: "basic", operation: "claim_check_delete", label: "Claim Check Delete", asset: "pattern-claim-check.svg" },
      { type: "basic", operation: "resequence", label: "Resequence Messages", asset: "pattern-resequence.svg" },
      { type: "basic", operation: "schedule_window", label: "Check Schedule Window", asset: "pattern-schedule-window.svg" },
      { type: "basic", operation: "store_message", label: "Store Message", asset: "pattern-store-message.svg" },
      { type: "basic", operation: "take_message", label: "Take Message", asset: "pattern-take-message.svg" },
      { type: "basic", operation: "settle_message", label: "Settle Message", asset: "pattern-settle-message.svg" },
      { type: "basic", operation: "find_changes", label: "Find Changes", asset: "pattern-find-changes.svg" },
      { type: "basic", operation: "confirm_changes", label: "Confirm Changes", asset: "pattern-confirm-changes.svg" },
      { type: "basic", operation: "golden_match", label: "Match Golden Record", asset: "pattern-golden-match.svg" },
      { type: "basic", operation: "golden_get", label: "Get Golden Record", asset: "pattern-golden-get.svg" },
      { type: "basic", operation: "signal_wait", label: "Wait for Signal", asset: "general-sleep.svg" },
      { type: "basic", operation: "signal_notify", label: "Notify Signal", asset: "general-confirm.svg" },
    ],
  },
  {
    name: "Healthcare and IoT",
    icon: Cable,
    items: [
      { type: "basic", operation: "hl7_parse", label: "Parse HL7 Message", asset: "data-parse.svg" },
      { type: "basic", operation: "hl7_render", label: "Render HL7 Message", asset: "data-render.svg" },
      { type: "basic", operation: "hl7_ack", label: "Create HL7 Acknowledgement", asset: "general-confirm.svg" },
      { type: "basic", operation: "mllp_receive", label: "MLLP Receive", asset: "amqp-receive.svg" },
      { type: "basic", operation: "mllp_reply", label: "MLLP Reply", asset: "amqp-send.svg" },
      { type: "basic", operation: "mllp_send", label: "MLLP Send", asset: "http-request.svg" },
      { type: "basic", operation: "mqtt_publish", label: "MQTT Publish", asset: "amqp-send.svg" },
      { type: "basic", operation: "mqtt_receive", label: "MQTT Receive", asset: "amqp-receive.svg" },
    ],
  },
  {
    name: "Trading Partners",
    icon: Cable,
    items: [
      { type: "basic", operation: "edi_split", label: "Split EDI Interchanges", asset: "data-parse.svg" },
      { type: "basic", operation: "edi_parse", label: "Parse and Validate EDI", asset: "data-parse.svg" },
      { type: "basic", operation: "edi_render", label: "Render EDI", asset: "data-render.svg" },
      { type: "basic", operation: "edi_ack_create", label: "Create EDI Acknowledgement", asset: "general-confirm.svg" },
      { type: "basic", operation: "edi_ack_read", label: "Read EDI Acknowledgement", asset: "data-parse.svg" },
      { type: "basic", operation: "as2_send", label: "AS2 Send", asset: "http-request.svg" },
      { type: "basic", operation: "as2_receive", label: "AS2 Receive", asset: "http-listener.svg" },
      { type: "basic", operation: "as2_receipt", label: "AS2 Create Signed Receipt", asset: "general-confirm.svg" },
      { type: "basic", operation: "as2_mdn_receive", label: "AS2 Receive Async MDN", asset: "http-listener.svg" },
      { type: "basic", operation: "as2_mdn_deliver", label: "AS2 Deliver Async MDN", asset: "http-request.svg" },
      { type: "basic", operation: "as2_lookup", label: "AS2 Exchange Lookup", asset: "general-checkpoint.svg" },
    ],
  },
  {
    name: "Cloud and Events",
    icon: Cloud,
    items: [
      { type: "basic", operation: "asyncapi_validate", label: "Validate AsyncAPI Message", asset: "json" },
      { type: "basic", operation: "cloudevent_encode", label: "Create CloudEvent", asset: "json" },
      { type: "basic", operation: "cloudevent_decode", label: "Parse CloudEvent", asset: "json" },
      { type: "basic", operation: "s3_list", label: "S3 List Objects", asset: "file-list.png" },
      { type: "basic", operation: "s3_get", label: "S3 Read Object", asset: "FileRead.png" },
      { type: "basic", operation: "s3_put", label: "S3 Write Object", asset: "FileWrite.png" },
      { type: "basic", operation: "s3_event", label: "S3 Event Receiver", asset: "file-poller.png" },
      { type: "basic", operation: "sqs_send", label: "SQS Send Message", asset: "amqp-send.svg" },
      { type: "basic", operation: "sqs_receive", label: "SQS Receive Message", asset: "amqp-receive.svg" },
      { type: "basic", operation: "sqs_ack", label: "SQS Acknowledge Message", asset: "general-confirm.svg" },
      { type: "basic", operation: "cdc_receive", label: "PostgreSQL Change Receiver", asset: "JDBC-Query.png" },
      { type: "basic", operation: "cdc_ack", label: "PostgreSQL Change Receipt", asset: "general-confirm.svg" },
    ],
  },
  {
    name: "Security and Data Quality",
    icon: ShieldCheck,
    items: [
      { type: "basic", operation: "jwt_sign", label: "Sign JWT", asset: "security-jwt.svg" },
      { type: "basic", operation: "jwt_verify", label: "Verify JWT", asset: "security-jwt.svg" },
      { type: "basic", operation: "encrypt_payload", label: "Encrypt Payload", asset: "security-encrypt.svg" },
      { type: "basic", operation: "decrypt_payload", label: "Decrypt Payload", asset: "security-encrypt.svg" },
      { type: "basic", operation: "sign_payload", label: "Sign Payload", asset: "security-sign.svg" },
      { type: "basic", operation: "verify_signature", label: "Verify Payload Signature", asset: "security-sign.svg" },
      { type: "basic", operation: "data_mask", label: "Mask Sensitive Data", asset: "data-mask.svg" },
      { type: "basic", operation: "validate_document", label: "Validate Document", asset: "data-validate.svg" },
      { type: "basic", operation: "webhook_verify", label: "Verify Webhook Signature", asset: "security-webhook.svg" },
      { type: "basic", operation: "webhook_sign", label: "Sign Webhook", asset: "security-webhook.svg" },
      { type: "basic", operation: "hash_payload", label: "Hash Payload", asset: "security-hash.svg" },
    ],
  },
  {
    name: "Email and Directory",
    icon: MessageSquare,
    items: [
      { type: "basic", operation: "email_send", label: "Send Email", asset: "email-send.svg" },
      { type: "basic", operation: "email_receive", label: "Receive Email", asset: "email-receive.svg" },
      { type: "basic", operation: "email_parse", label: "Parse Email", asset: "email-parse.svg" },
      { type: "basic", operation: "ldap_search", label: "LDAP Search", asset: "ldap.svg" },
      { type: "basic", operation: "ldap_modify", label: "LDAP Modify", asset: "ldap.svg" },
    ],
  },
  {
    name: "Data Toolkit",
    icon: Table2,
    items: [
      { type: "basic", operation: "render_template", label: "Render Template", asset: "data-template.svg" },
      { type: "basic", operation: "json_patch", label: "JSON Patch", asset: "data-json-patch.svg" },
      { type: "basic", operation: "query_records", label: "Query Records", asset: "data-query-records.svg" },
    ],
  },
];
// Groups setup did not install are hidden from the palette and quick add.
const installedGroupNames = installedPaletteGroups();
const visiblePacks = installedPacks(packs, installedGroupNames);
/** The setup choice an activity needs on this computer, or null when it is installed. */
const activityInstallIssue = (type: string, operation?: string, variant?: string) => missingActivityGroup(packs, installedGroupNames, type, operation, variant);
const routerStarterChoices = visiblePacks.flatMap(pack => pack.items)
  .filter(item => ["http", "schedule", "listener"].includes(starterMode(item) || ""));
// One clipboard for every open project.
const explorerClipboard: { current: { type: string; value: any; source: PasteSource } | null } = { current: null };
type ActivityClipboard = { activities: Node[]; transitions: Edge[]; groups?: GroupDefinition[]; cut?: boolean; source?: PasteSource };
const activityClipboard: { current: ActivityClipboard | null } = { current: null };
const routerStarterKey = (starter: Def) => `${starter.type}:${starter.operation ?? ""}${starter.variant ? `:${starter.variant}` : ""}`;
const canvasDefinitions = new Map<string, Def[]>();
for (const item of packs.flatMap(pack => pack.items)) {
  const items = canvasDefinitions.get(item.type) || [];
  items.push(item);
  canvasDefinitions.set(item.type, items);
}

const defaultProperties: Property[] = [
  { key: "runtime.logDirectory", value: "", data_type: "string" },
  { key: "advanced.logPayload", value: false, data_type: "boolean" },
  { key: "advanced.retryEnabled", value: false, data_type: "boolean" },
  { key: "advanced.retryCount", value: 3, data_type: "integer" },
  { key: "advanced.retryIntervalSeconds", value: 60, data_type: "integer" },
  { key: "advanced.groupMaxIterations", value: 10000, data_type: "integer" },
  { key: "connections.http.baseUrl", value: "https://api.example.com", data_type: "string" },
  { key: "connections.http.host", value: "localhost", data_type: "string" },
  { key: "connections.http.port", value: 8080, data_type: "integer" },
  { key: "connections.http.basePath", value: "", data_type: "string" },
  { key: "connections.http.scheme", value: "http", data_type: "string" },
  { key: "connections.http.authentication", value: "None", data_type: "string" },
  { key: "connections.http.bearerToken", value: "", data_type: "password" },
  { key: "connections.http.tlsEnabled", value: false, data_type: "boolean" },
  { key: "connections.http.defaultConfidentiality", value: false, data_type: "boolean" },
  { key: "connections.http.certificateFile", value: "", data_type: "string" },
  { key: "connections.http.privateKeyFile", value: "", data_type: "string" },
  { key: "connections.http.privateKeyPassword", value: "", data_type: "password" },
  { key: "connections.http.trustedCertificateFolder", value: "", data_type: "string" },
  { key: "connections.http.certificateAuthorityFile", value: "", data_type: "string" },
  { key: "connections.http.clientAuthentication", value: "none", data_type: "string" },
  { key: "connections.http.tlsVersion", value: "TLSv1.2", data_type: "string" },
  { key: "connections.http.connectTimeoutSeconds", value: 30, data_type: "integer" },
  { key: "connections.http.timeoutSeconds", value: 60, data_type: "integer" },
  { key: "connections.http.username", value: "", data_type: "string" },
  { key: "connections.http.password", value: "", data_type: "password" },
  { key: "connections.http.proxyHost", value: "", data_type: "string" },
  { key: "connections.http.proxyPort", value: 8080, data_type: "integer" },
  { key: "connections.http.verifyTls", value: true, data_type: "boolean" },
  { key: "connections.ftp.host", value: "ftp.example.com", data_type: "string" },
  { key: "connections.ftp.port", value: 21, data_type: "integer" },
  { key: "connections.ftp.username", value: "", data_type: "string" },
  { key: "connections.ftp.password", value: "", data_type: "password" },
  { key: "connections.ftp.workingDirectory", value: "/", data_type: "string" },
  { key: "connections.ftp.passiveMode", value: true, data_type: "boolean" },
  { key: "connections.ftp.timeoutSeconds", value: 60, data_type: "integer" },
  { key: "connections.sftp.host", value: "sftp.example.com", data_type: "string" },
  { key: "connections.sftp.port", value: 22, data_type: "integer" },
  { key: "connections.sftp.username", value: "", data_type: "string" },
  { key: "connections.sftp.password", value: "", data_type: "password" },
  { key: "connections.sftp.workingDirectory", value: "/", data_type: "string" },
  { key: "connections.sftp.privateKeyFile", value: "", data_type: "string" },
  { key: "connections.sftp.privateKeyPassphrase", value: "", data_type: "password" },
  { key: "connections.sftp.knownHostsFile", value: "", data_type: "string" },
  { key: "connections.sftp.strictHostKeyChecking", value: true, data_type: "boolean" },
  { key: "connections.sftp.timeoutSeconds", value: 60, data_type: "integer" },
  { key: "connections.jdbc.driver", value: "postgresql", data_type: "string" },
  { key: "connections.jdbc.url", value: "jdbc:postgresql://localhost:5432/integration", data_type: "string" },
  { key: "connections.jdbc.host", value: "localhost", data_type: "string" },
  { key: "connections.jdbc.port", value: 5432, data_type: "integer" },
  { key: "connections.jdbc.database", value: "integration", data_type: "string" },
  { key: "connections.jdbc.schema", value: "public", data_type: "string" },
  { key: "connections.jdbc.username", value: "", data_type: "string" },
  { key: "connections.jdbc.password", value: "", data_type: "password" },
  { key: "connections.jdbc.connectionMode", value: "python", data_type: "string" },
  { key: "connections.jdbc.driverDirectory", value: "", data_type: "string" },
  { key: "connections.jdbc.driverClass", value: "", data_type: "string" },
  { key: "connections.jdbc.odbcDriver", value: "", data_type: "string" },
  { key: "connections.jdbc.authentication", value: "SQL Server Authentication", data_type: "string" },
  { key: "connections.jdbc.encrypt", value: true, data_type: "boolean" },
  { key: "connections.jdbc.trustServerCertificate", value: false, data_type: "boolean" },
  { key: "connections.jdbc.serverHostname", value: "", data_type: "string" },
  { key: "connections.jdbc.httpPath", value: "", data_type: "string" },
  { key: "connections.jdbc.accessToken", value: "", data_type: "password" },
  { key: "connections.jdbc.clientId", value: "", data_type: "string" },
  { key: "connections.jdbc.clientSecret", value: "", data_type: "password" },
  { key: "connections.jdbc.catalog", value: "", data_type: "string" },
  { key: "connections.jdbc.useCloudFetch", value: true, data_type: "boolean" },
  { key: "connections.jdbc.serviceName", value: "", data_type: "string" },
  { key: "connections.jdbc.sid", value: "", data_type: "string" },
  { key: "connections.jdbc.sslCaFile", value: "", data_type: "string" },
  { key: "connections.jdbc.timeoutSeconds", value: 30, data_type: "integer" },
  { key: "connections.jdbc.minimumPoolSize", value: 1, data_type: "integer" },
  { key: "connections.jdbc.maximumPoolSize", value: 10, data_type: "integer" },
  { key: "connections.snowflake.mode", value: "external", data_type: "string" },
  { key: "connections.snowflake.authenticationType", value: "Username/Password", data_type: "string" },
  { key: "connections.snowflake.provider", value: "Snowflake", data_type: "string" },
  { key: "connections.snowflake.account", value: "", data_type: "string" },
  { key: "connections.snowflake.username", value: "", data_type: "string" },
  { key: "connections.snowflake.password", value: "", data_type: "password" },
  { key: "connections.snowflake.warehouse", value: "", data_type: "string" },
  { key: "connections.snowflake.database", value: "", data_type: "string" },
  { key: "connections.snowflake.schema", value: "PUBLIC", data_type: "string" },
  { key: "connections.snowflake.role", value: "", data_type: "string" },
  { key: "connections.snowflake.loginTimeoutSeconds", value: 60, data_type: "integer" },
  { key: "connections.snowflake.minimumConnections", value: 2, data_type: "integer" },
  { key: "connections.snowflake.maximumConnections", value: 8, data_type: "integer" },
  { key: "connections.snowflake.maximumConnectionWaitSeconds", value: 300, data_type: "integer" },
  { key: "connections.snowflake.serviceThreads", value: 8, data_type: "integer" },
  { key: "connections.amqp.brokerType", value: "RabbitMQ", data_type: "string" },
  { key: "connections.amqp.amqpVersion", value: "AMQP-0-9-1", data_type: "string" },
  { key: "connections.amqp.hostPort", value: "localhost:5672", data_type: "string" },
  { key: "connections.amqp.virtualHost", value: "/", data_type: "string" },
  { key: "connections.amqp.username", value: "guest", data_type: "string" },
  { key: "connections.amqp.password", value: "guest", data_type: "password" },
  { key: "connections.amqp.clientId", value: "", data_type: "string" },
  { key: "connections.amqp.authenticationType", value: "SAS", data_type: "string" },
  { key: "connections.amqp.connectionString", value: "", data_type: "password" },
  { key: "connections.amqp.tenantId", value: "", data_type: "string" },
  { key: "connections.amqp.azureClientId", value: "", data_type: "string" },
  { key: "connections.amqp.clientSecret", value: "", data_type: "password" },
  { key: "connections.amqp.sharedAccessKeyName", value: "", data_type: "string" },
  { key: "connections.amqp.sharedAccessKey", value: "", data_type: "password" },
  { key: "connections.amqp.entityType", value: "Queue", data_type: "string" },
  { key: "connections.amqp.entityName", value: "", data_type: "string" },
  { key: "connections.amqp.entitySubscriberName", value: "", data_type: "string" },
  { key: "connections.amqp.connectionTimeoutMsec", value: 30000, data_type: "integer" },
  { key: "connections.amqp.sessionCount", value: 1, data_type: "integer" },
  { key: "connections.amqp.idleTimeoutMsec", value: 0, data_type: "integer" },
  { key: "connections.amqp.connectionRecovery", value: true, data_type: "boolean" },
  { key: "connections.amqp.retryIntervalMsec", value: 3000, data_type: "integer" },
  { key: "connections.amqp.retryAttempts", value: 20, data_type: "integer" },
  { key: "connections.amqp.networkRecoveryIntervalMsec", value: 5000, data_type: "integer" },
  { key: "connections.amqp.sslEnabled", value: false, data_type: "boolean" },
  { key: "connections.amqp.caFile", value: "", data_type: "string" },
  { key: "connections.amqp.clientCertificateFile", value: "", data_type: "string" },
  { key: "connections.amqp.clientKeyFile", value: "", data_type: "string" },
  { key: "connections.amqp.clientKeyPassword", value: "", data_type: "password" },
  { key: "connections.ems.host", value: "localhost", data_type: "string" },
  { key: "connections.ems.port", value: 7222, data_type: "integer" },
  { key: "connections.ems.serverUrl", value: "tcp://localhost:7222", data_type: "string" },
  { key: "connections.ems.driverDirectory", value: "", data_type: "string" },
  { key: "connections.ems.connectionFactoryClass", value: "", data_type: "string" },
  { key: "connections.ems.connectionTimeoutSeconds", value: 30, data_type: "integer" },
  { key: "connections.ems.destination", value: "orders", data_type: "string" },
  { key: "connections.ems.sessionCount", value: 1, data_type: "integer" },
  { key: "connections.ems.receiveTimeoutMs", value: 30000, data_type: "integer" },
  { key: "connections.ems.username", value: "", data_type: "string" },
  { key: "connections.ems.password", value: "", data_type: "password" },
  { key: "connections.ems.clientId", value: "", data_type: "string" },
  { key: "connections.ems.connectionFactory", value: "ConnectionFactory", data_type: "string" },
  { key: "connections.ems.reconnectAttempts", value: 3, data_type: "integer" },
  { key: "connections.ems.connectionFactoryType", value: "Direct", data_type: "string" },
  { key: "connections.ems.messagingStyle", value: "Generic", data_type: "string" },
  { key: "connections.ems.queueConnectionFactory", value: "QueueConnectionFactory", data_type: "string" },
  { key: "connections.ems.topicConnectionFactory", value: "TopicConnectionFactory", data_type: "string" },
  { key: "connections.ems.jndiContextFactory", value: "", data_type: "string" },
  { key: "connections.ems.jndiProviderUrl", value: "tcp://localhost:7222", data_type: "string" },
  { key: "connections.ems.jndiUsername", value: "", data_type: "string" },
  { key: "connections.ems.jndiPassword", value: "", data_type: "password" },
  { key: "connections.ems.sslEnabled", value: false, data_type: "boolean" },
  { key: "connections.ems.sslTrustedCertificates", value: "", data_type: "string" },
  { key: "connections.ems.sslTrustStorePassword", value: "", data_type: "password" },
  { key: "connections.ems.reconnectDelayMs", value: 5000, data_type: "integer" },
  { key: "connections.jms.provider", value: "Generic JMS 2.0", data_type: "string" },
  { key: "connections.jms.serverUrl", value: "tcp://localhost:61613", data_type: "string" },
  { key: "connections.jms.driverDirectory", value: "", data_type: "string" },
  { key: "connections.jms.connectionFactoryClass", value: "", data_type: "string" },
  { key: "connections.jms.connectionTimeoutSeconds", value: 30, data_type: "integer" },
  { key: "connections.jms.host", value: "localhost", data_type: "string" },
  { key: "connections.jms.port", value: 61613, data_type: "integer" },
  { key: "connections.jms.username", value: "", data_type: "string" },
  { key: "connections.jms.password", value: "", data_type: "password" },
  { key: "connections.jms.clientId", value: "", data_type: "string" },
  { key: "connections.jms.connectionFactoryType", value: "Direct", data_type: "string" },
  { key: "connections.jms.connectionFactory", value: "ConnectionFactory", data_type: "string" },
  { key: "connections.jms.jndiContextFactory", value: "", data_type: "string" },
  { key: "connections.jms.jndiProviderUrl", value: "", data_type: "string" },
  { key: "connections.jms.jndiUsername", value: "", data_type: "string" },
  { key: "connections.jms.jndiPassword", value: "", data_type: "password" },
  { key: "connections.jms.sslEnabled", value: false, data_type: "boolean" },
  { key: "connections.jms.sslTrustedCertificates", value: "", data_type: "string" },
  { key: "connections.jms.sslTrustStorePassword", value: "", data_type: "password" },
  { key: "connections.jms.reconnectAttempts", value: 3, data_type: "integer" },
  { key: "connections.jms.reconnectDelayMs", value: 5000, data_type: "integer" },
  { key: "connections.kafka.bootstrapServers", value: "localhost:9092", data_type: "string" },
  { key: "connections.kafka.topic", value: "", data_type: "string" },
  { key: "connections.kafka.clientId", value: "", data_type: "string" },
  { key: "connections.kafka.groupId", value: "mina", data_type: "string" },
  { key: "connections.kafka.securityProtocol", value: "PLAINTEXT", data_type: "string" },
  { key: "connections.kafka.saslMechanism", value: "PLAIN", data_type: "string" },
  { key: "connections.kafka.username", value: "", data_type: "string" },
  { key: "connections.kafka.password", value: "", data_type: "password" },
  { key: "connections.kafka.requestTimeoutMilliseconds", value: 30000, data_type: "integer" },
  { key: "connections.kafka.connectionTimeoutMilliseconds", value: 10000, data_type: "integer" },
  { key: "connections.kafka.sslCaLocation", value: "", data_type: "string" },
  { key: "connections.kafka.sslCertificateLocation", value: "", data_type: "string" },
  { key: "connections.kafka.sslKeyLocation", value: "", data_type: "string" },
  { key: "connections.kafka.sslKeyPassword", value: "", data_type: "password" },
  { key: "connections.kafka.schemaRegistryUrl", value: "", data_type: "string" },
  { key: "connections.kafka.schemaRegistryUsername", value: "", data_type: "string" },
  { key: "connections.kafka.schemaRegistryPassword", value: "", data_type: "password" },
  { key: "connections.kafka.reconnectBackoffMilliseconds", value: 50, data_type: "integer" },
  { key: "connections.kafka.retryBackoffMilliseconds", value: 100, data_type: "integer" },
  { key: "connections.kafka.authenticationType", value: "None", data_type: "string" },
  { key: "connections.kafka.useTicketCache", value: false, data_type: "boolean" },
  { key: "connections.kafka.keytabFile", value: "", data_type: "string" },
  { key: "connections.kafka.principalName", value: "", data_type: "string" },
  { key: "connections.kafka.oauthTokenUrl", value: "", data_type: "string" },
  { key: "connections.kafka.oauthScope", value: "", data_type: "string" },
  { key: "connections.kafka.schemaRegistryCaLocation", value: "", data_type: "string" },
  { key: "connections.kafka.schemaRegistryVendor", value: "Confluent", data_type: "string" },
  { key: "connections.kafka.clientProperties", value: "{}", data_type: "json" },
  { key: "connections.pubsub.projectId", value: "my-gcp-project", data_type: "string" },
  { key: "connections.pubsub.authenticationType", value: "Service Account JSON", data_type: "string" },
  { key: "connections.pubsub.serviceAccountJson", value: "", data_type: "password" },
  { key: "connections.pubsub.credentialsFile", value: "", data_type: "string" },
  { key: "connections.pubsub.endpoint", value: "pubsub.googleapis.com:443", data_type: "string" },
  { key: "connections.pubsub.emulatorHost", value: "", data_type: "string" },
  { key: "connections.pubsub.ackDeadlineSeconds", value: 60, data_type: "integer" },
  { key: "connections.pubsub.connectionTimeoutSeconds", value: 30, data_type: "integer" },
  { key: "connections.pubsub.batchMaxMessages", value: 100, data_type: "integer" },
  { key: "connections.pubsub.batchMaxBytes", value: 1048576, data_type: "integer" },
  { key: "connections.pubsub.batchDelayThresholdMilliseconds", value: 10, data_type: "integer" },
  { key: "connections.pubsub.flowControlMaxMessages", value: 1000, data_type: "integer" },
  { key: "connections.pubsub.flowControlMaxBytes", value: 10485760, data_type: "integer" },
  { key: "connections.sap.applicationServerHost", value: "sap-ecc.example.com", data_type: "string" },
  { key: "connections.sap.release", value: "current", data_type: "string" },
  { key: "connections.sap.systemNumber", value: "00", data_type: "string" },
  { key: "connections.sap.client", value: "100", data_type: "string" },
  { key: "connections.sap.language", value: "EN", data_type: "string" },
  { key: "connections.sap.username", value: "", data_type: "string" },
  { key: "connections.sap.password", value: "", data_type: "password" },
  { key: "connections.sap.messageServerHost", value: "", data_type: "string" },
  { key: "connections.sap.systemId", value: "", data_type: "string" },
  { key: "connections.sap.logonGroup", value: "PUBLIC", data_type: "string" },
  { key: "connections.sap.sapRouter", value: "", data_type: "string" },
  { key: "connections.sap.programId", value: "", data_type: "string" },
  { key: "connections.sap.gatewayHost", value: "", data_type: "string" },
  { key: "connections.sap.gatewayService", value: "", data_type: "string" },
  { key: "connections.sap.maximumConnections", value: 8, data_type: "integer" },
  { key: "connections.sap.outboundWorkerCount", value: 2, data_type: "integer" },
  { key: "connections.sap.poolCapacity", value: 1, data_type: "integer" },
  { key: "connections.sap.peakLimit", value: 1, data_type: "integer" },
  { key: "connections.sap.connectionExpirationMilliseconds", value: 600000, data_type: "integer" },
  { key: "connections.sap.outboundPoolIdleSeconds", value: 1800, data_type: "integer" },
  { key: "connections.sap.maximumOutboundPools", value: 16, data_type: "integer" },
  { key: "connections.sap.maxPendingEvents", value: 16, data_type: "integer" },
  { key: "connections.sap.jvmInitialHeapMb", value: 64, data_type: "integer" },
  { key: "connections.sap.jvmMaximumHeapMb", value: 512, data_type: "integer" },
  { key: "connections.sap.timeoutMilliseconds", value: 30000, data_type: "integer" },
  { key: "connections.sap.ackTimeoutSeconds", value: 300, data_type: "integer" },
  { key: "connections.sap.maximumDynamicSessions", value: 1024, data_type: "integer" },
  { key: "connections.sapTid.storageFile", value: "data/sap-tids.json", data_type: "string" },
  { key: "connections.file.path", value: "", data_type: "string" },
  { key: "connections.file.destination", value: "", data_type: "string" },
  { key: "connections.file.encoding", value: "utf-8", data_type: "string" },
  { key: "connections.file.pattern", value: "*", data_type: "string" },
  { key: "connections.file.pollInterval", value: 5, data_type: "integer" },
  { key: "connections.file.recursive", value: false, data_type: "boolean" },
  { key: "connections.file.includeTimestamp", value: false, data_type: "boolean" },
  { key: "connections.file.readAs", value: "Text", data_type: "string" },
  { key: "connections.file.excludeFileContent", value: false, data_type: "boolean" },
  { key: "connections.file.writeAs", value: "Text", data_type: "string" },
  { key: "connections.file.append", value: false, data_type: "boolean" },
  { key: "connections.file.overwrite", value: true, data_type: "boolean" },
  { key: "connections.file.createDirectories", value: false, data_type: "boolean" },
  { key: "connections.file.addLineSeparator", value: false, data_type: "boolean" },
  { key: "connections.file.compression", value: "None", data_type: "string" },
  { key: "connections.file.listType", value: "Files and Directories", data_type: "string" },
  { key: "connections.file.sortBy", value: "Name", data_type: "string" },
  { key: "connections.file.sortOrder", value: "Ascending", data_type: "string" },
  { key: "connections.file.ignoreMissing", value: false, data_type: "boolean" },
  { key: "connections.file.preserveAttributes", value: false, data_type: "boolean" },
  { key: "connections.file.eventType", value: "Created", data_type: "string" },
  { key: "connections.file.includeExisting", value: false, data_type: "boolean" },
  { key: "connections.file.postAction", value: "None", data_type: "string" },
  { key: "connections.file.moveTo", value: "", data_type: "string" },
];
const newEnvironmentProperties = (protocols: string[] = []) => {
  const core = defaultProperties.filter(item => !item.key.startsWith("connections."));
  const connector = protocols.length ? protocolPropertyTemplates(protocols) : [];
  return [...core, ...connector].map(item => ({ ...item }));
};
const connectorType = (type: string) => ["http_client", "http_server", "http_listener", "http_response", "rest", "soap"].includes(type)
  ? "http" : type;
const connectorPropertyPrefix = (type: string) => `connections.${type === "sap_tid" ? "sapTid" : connectorType(type)}.`;
const protocolPropertyTemplates = (types: string[]) => {
  return [...new Set(types.map(connectorType))].flatMap(type => {
    const prefix = connectorPropertyPrefix(type);
    const templates = new Map(defaultProperties.filter(item => item.key.startsWith(prefix)).map(item => [item.key, item]));
    if (!Object.prototype.hasOwnProperty.call(connectionFieldSets, type)) return [...templates.values()];
    const defaults = connectionDefaults(type);
    for (const field of connectionFieldSets[type]) {
      const key = prefix + field.key;
      const secret = field.password || field.jsonFile;
      if (templates.has(key) && !secret) continue;
      const value = defaults[field.key] ?? "";
      const data_type = secret ? "password" : typeof value === "number" ? "integer"
        : typeof value === "boolean" ? "boolean" : "string";
      templates.set(key, { key, value: secret ? "" : value, data_type });
    }
    return [...templates.values()];
  });
};
const propertyBindingKey = (value: unknown) => typeof value === "string"
  ? value.match(/^\$\{(?:properties\.([^}]+)|(connections\.[^}]+))\}$/)?.slice(1).find(Boolean) : undefined;
const connectionPropertyValue = (item: Property, resource: Resource): Property => {
  const value = resource.config[item.key.slice(connectorPropertyPrefix(resource.type).length)];
  if (item.data_type === "password" || value == null || propertyBindingKey(value)) return item;
  if (item.data_type === "integer" || item.data_type === "long" || item.data_type === "number") {
    const numeric = value === "" ? NaN : Number(value);
    if (typeof value === "boolean" || !Number.isFinite(numeric) ||
        (item.data_type !== "number" && !Number.isSafeInteger(numeric))) return item;
    return { ...item, value: numeric };
  }
  if (item.data_type === "boolean") {
    if (typeof value === "boolean") return { ...item, value };
    if (value === "true" || value === "false") return { ...item, value: value === "true" };
    return item;
  }
  if (item.data_type === "json") {
    if (typeof value !== "string") return { ...item, value };
    try { return { ...item, value: JSON.parse(value) }; }
    catch { return item; }
  }
  return ["string", "number", "boolean"].includes(typeof value) ? { ...item, value: String(value) } : item;
};
const addMissingProperties = (existing: Property[], templates: Property[]) => {
  const keys = new Set(existing.map(item => item.key));
  const missing = templates.filter(item => !keys.has(item.key));
  return missing.length ? [...existing, ...missing.map(item => ({ ...item }))] : existing;
};
const addProtocolProperties = (project: Project, templates: Property[], resource?: Resource): Project => {
  if (!templates.length) return project;
  return {
    ...project,
    properties: Object.fromEntries(Object.entries(project.properties).map(([environment, items]) => [
      environment,
      addMissingProperties(items, resource && environment === project.active_environment
        ? templates.map(item => connectionPropertyValue(item, resource))
        : templates),
    ])),
  };
};
const seedAddedProtocols = (previous: Project | undefined, next: Project): Project => {
  const current = previous?.id === next.id ? previous : undefined;
  const addedResources = new Map<string, Resource>();
  if (current?.resources !== next.resources) {
    const oldResources = new Map(current?.resources.map(resource => [resource.id, resource.type]));
    for (const resource of next.resources) {
      if (resource.library_origin) continue;
      const type = connectorType(resource.type);
      if (oldResources.get(resource.id) !== resource.type && !addedResources.has(type)) {
        addedResources.set(type, resource);
      }
    }
  }
  const addedActivityTypes = new Set<string>();
  if (current?.tasks !== next.tasks) {
    const oldTasks = new Map(current?.tasks.map(task => [task.id, task]));
    for (const task of next.tasks) {
      const oldTask = oldTasks.get(task.id);
      if (oldTask?.activities === task.activities) continue;
      const oldActivities = new Map(oldTask?.activities.map(activity => [activity.id, activity.type]));
      for (const activity of task.activities) {
        const type = connectorType(activity.type);
        if (oldActivities.get(activity.id) !== activity.type && !addedResources.has(type)) addedActivityTypes.add(type);
      }
    }
  }
  let project = addProtocolProperties(next, protocolPropertyTemplates([...addedActivityTypes]));
  for (const [type, resource] of addedResources) {
    project = addProtocolProperties(project, protocolPropertyTemplates([type]), resource);
  }
  return project;
};
const envs = Object.fromEntries(
  ["local", "dev", "qa", "pre", "production"].map((name) => [name, newEnvironmentProperties()]),
) as Record<string, Property[]>;
const advancedDefaults = (type = "", operation = "") => ({
  logPayload: "${properties.advanced.logPayload}",
  ...(supportsOutboundRetry(type, operation) ? {
    retryEnabled: type === "basic" ? false : "${properties.advanced.retryEnabled}",
    retryCount: "${properties.advanced.retryCount}",
    retryIntervalSeconds: "${properties.advanced.retryIntervalSeconds}",
    retryBackoff: "fixed",
    retryMaxIntervalSeconds: "",
    retryMaxElapsedSeconds: 0,
    retryJitter: false,
    retryFaultTypes: "",
  } : {}),
  ...(supportsActivityCircuit(type, operation) ? activityCircuitDefaults : {}),
});
const newSubtask = (id = "main", name = "Main-Subtask"): Task => ({
  id,
  name,
  kind: "subtask",
  activities: [
    {
      id: "Start",
      type: "start",
      name: "Start",
      position: { x: 70, y: 150 },
      config: { advanced: advancedDefaults() },
    },
    {
      id: "End",
      type: "end",
      name: "End",
      position: { x: 350, y: 150 },
      config: { advanced: advancedDefaults() },
    },
  ],
  transitions: [
    {
      id: `${id}-edge`,
      source: "Start",
      target: "End",
      type: "success",
    },
  ],
});
const isTaskTerminal = (activity: Node) => activity.type === "end" || activity.type === "http_response";
const withHttpResponse = (task: Task): Task => {
  if (task.activities.some(activity => activity.type === "http_response")) return task;
  const end = task.activities.find(activity => activity.type === "end"
    && Object.keys(activity.config || {}).every(key => key === "operation" || key === "advanced")
    && !task.transitions.some(edge => edge.source === activity.id));
  if (!end) return task;
  const id = uniqueActivityName("HTTP-Send-Response", new Set(task.activities.flatMap(activity => [activity.id.toLowerCase(), activity.name.toLowerCase()])));
  const response: Node = {
    ...end, id, name: id, type: "http_response",
    config: { operation: "response", statusCode: 200, advanced: end.config?.advanced || advancedDefaults() },
  };
  return {
    ...task,
    activities: task.activities.map(activity => activity.id === end.id ? response : activity),
    transitions: task.transitions.map(edge => edge.target === end.id ? { ...edge, target: id } : edge),
  };
};
function freeTransitionId(task: Pick<Task, "transitions">, id: string) {
  let free = id;
  for (let count = 2; task.transitions.some(item => item.id === free); count++) free = `${id}-${count}`;
  return free;
}

// A library's own tasks come without their steps; adding one would mark the project as changed on opening it.
const lacksTaskEnd = (task: Task) => !task.library_origin && !task.activities.some(isTaskTerminal);
const ensureTaskEnd = (task: Task): Task => {
  if (!lacksTaskEnd(task)) return task;
  const rightmost = task.activities.reduce<Node | undefined>(
    (current, activity) => !current || activity.position.x > current.position.x ? activity : current,
    undefined,
  );
  const usedActivityNames = new Set(task.activities.map((activity) => String(activity.name || "").toLowerCase()));
  // An activity's id is its name: a second name "End" would give two activities one id on the next load.
  const endId = uniqueActivityName("End", usedActivityNames);
  const end: Node = {
    id: endId,
    type: "end",
    name: endId,
    position: { x: Math.max(350, (rightmost?.position.x || 70) + 220), y: rightmost?.position.y || 150 },
    config: { operation: "end", advanced: advancedDefaults() },
  };
  const sources = new Set(task.transitions.map((transition) => transition.source));
  const terminals = task.activities.filter((activity) => !sources.has(activity.id) && !["throw", "rethrow"].includes(activity.type));
  return {
    ...task,
    activities: [...task.activities, end],
    transitions: [
      ...task.transitions,
      // The same id on every load, so that two versions of a task compare as equal.
      ...terminals.map((activity) => ({
        id: freeTransitionId(task, `${task.id}-end-edge-${activity.id}`),
        source: activity.id,
        target: endId,
        type: "success" as const,
      })),
    ],
  };
};
const xmlEscape = (value: unknown, attribute = false) => {
  const escaped = String(value ?? "").replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;");
  return attribute ? escaped.replaceAll('"', "&quot;") : escaped;
};
const legacyXmlOutput = (output: any) => {
  if (!output || typeof output !== "object" || !output.root || !("value" in output)) return "";
  const localName = (name: string) => name.includes("}") ? name.slice(name.lastIndexOf("}") + 1) : name;
  const render = (name: string, value: any, depth = 0): string => {
    const indent = "  ".repeat(depth), tag = localName(name);
    if (Array.isArray(value)) return value.map((item) => render(tag, item, depth)).join("\n");
    if (value === null || value === undefined) return `${indent}<${tag}/>`;
    if (typeof value !== "object") return `${indent}<${tag}>${xmlEscape(value)}</${tag}>`;
    const attributes = Object.entries(value).filter(([key]) => key.startsWith("@")).map(([key, item]) => ` ${localName(key.slice(1))}="${xmlEscape(item, true)}"`).join("");
    const text = value["#text"] === undefined ? "" : xmlEscape(value["#text"]);
    const children = Object.entries(value).filter(([key]) => !key.startsWith("@") && key !== "#text").flatMap(([key, item]) => Array.isArray(item) ? item.map((entry) => render(key, entry, depth + 1)) : [render(key, item, depth + 1)]);
    if (!children.length) return text ? `${indent}<${tag}${attributes}>${text}</${tag}>` : `${indent}<${tag}${attributes}/>`;
    return `${indent}<${tag}${attributes}>${text}${text ? "" : "\n"}${children.join("\n")}\n${indent}</${tag}>`;
  };
  return render(String(output.root), output.value);
};
const formatRuntimeOutput = (record: any) => {
  const output = record?.displayOutput ?? record?.logEvent ?? record?.output;
  if (["xml", "flat"].includes(record?.type) && output?.xml) return String(output.xml);
  if (record?.type === "xml") {
    const xml = legacyXmlOutput(record?.output);
    if (xml) return xml;
  }
  if (typeof output === "string") return output;
  return JSON.stringify(output, null, 2);
};
function RuntimeOutputRow({record}: {record: any}) {
  const [expanded, setExpanded] = useState(false);
  const text = useMemo(() => expanded ? formatRuntimeOutput(record) : undefined, [expanded, record]);
  return <details onToggle={event => setExpanded(event.currentTarget.open)}>
    <summary><span>{record.name}</span><small>{record.type}</small></summary>
    {expanded && <pre>{text}</pre>}
  </details>;
}

const initial: Project = {
  id: "order-integration",
  name: "Order-Integration",
  description: "",
  resources: [
    {
      id: "local-db",
      type: "jdbc",
      name: "Local-Database",
      config: { driver: "sqlite", url: "integration.db" },
    },
  ],
  packaging: {
    artifact_name: "order-integration",
    version: "1.0.0",
    format: "mpkg",
    target: "on-prem",
    environment: "local",
  },
  schemas: [],
  custom_functions: [],
  properties: envs,
  active_environment: "local",
  tasks: [newSubtask()],
  active_task_id: "main",
};
// Projects can be loaded from older versions or interrupted autosaves. Keep
// malformed optional values out of the render path; one bad activity must not
// bring down the entire editor.
const uniqueActivityName = (requested: unknown, used: Set<string>, fallback = "Activity") => {
  const base = String(requested || "").trim() || fallback;
  let candidate = base;
  let suffix = 2;
  while (used.has(candidate.toLowerCase())) candidate = `${base}-${suffix++}`;
  used.add(candidate.toLowerCase());
  return candidate;
};
/** `${activities.Read.output.id}` of an older or imported project is `${Read.id}` today. */
const shortActivityReferences = (value: any, known: (id: string) => boolean): any => {
  if (typeof value === "string") return value.replace(/\$\{activities\.([^.}]+)\.output(?:\.([^}]+))?\}/g, (whole, id, path) => known(id) ? `\${${id}${path ? `.${path}` : ""}}` : whole);
  if (Array.isArray(value)) return value.map((item) => shortActivityReferences(item, known));
  if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([key, item]) => [key, shortActivityReferences(item, known)]));
  return value;
};
const rewriteBwEdgeVariables = (edge: Edge, aliases: Record<string, string>) => edge.bw_xpath
  ? { ...edge.bw_xpath, variables: Object.fromEntries(Object.entries(edge.bw_xpath.variables || {}).map(([name, path]) =>
      [name, path.replace(/^activities\.([^.]+)(?=\.output(?:\.|$))/, (prefix, id) => aliases[id] ? `activities.${aliases[id]}` : prefix)])) }
  : edge.bw_xpath;
const normalizeObjectNames = (project: Project, previous?: Project): Project => {
  const named = <T extends { name: string; library_origin?: LibraryOrigin | null }>(item: T): T => {
    if (item.library_origin || typeof item.name !== "string") return item;
    const name = studioObjectName(item.name);
    return name === item.name ? item : { ...item, name };
  };
  const namedList = <T extends { name: string; library_origin?: LibraryOrigin | null }>(items: T[]): T[] => {
    const updated = items.map(named);
    return updated.every((item, index) => item === items[index]) ? items : updated;
  };
  const taskIds = new Set(project.tasks.map(task => task.id));

  const tasks = project.tasks.map(task => {
    if (task.library_origin) return task;
    const updated = named(task);
    const groups = task.groups?.map(named);
    const activities = task.activities.map(activity => {
      const node = named(activity);
      if (typeof node.config?.mcpTools === "string" && previous?.id === project.id) {
        // A tool line that no longer finds its Subtask follows it to its new name or package.
        const mcpTools = mapMcpTools(node.config.mcpTools, name => {
          if (resolveWorkspaceSubtask(project.tasks, name)) return name;
          const former = resolveWorkspaceSubtask(previous.tasks, name), now = former && project.tasks.find(task => task.id === former.id);
          return now ? `${now.package_path || "Default"}/${studioObjectName(now.name)}` : name;
        });
        return mcpTools === node.config.mcpTools ? node : { ...node, config: { ...node.config, mcpTools } };
      }
      if (node.type !== "call_task") return node;
      const config = { ...node.config };
      let changed = false;
      for (const key of ["taskId", "dynamicTaskId"]) {
        const value = config[key];
        if (typeof value !== "string" || taskIds.has(value) || value.includes("${")) continue;
        const matched = resolveWorkspaceSubtask(project.tasks,value);
        const former = !matched && previous?.id === project.id ? resolveWorkspaceSubtask(previous.tasks,value) : undefined;
        const renamed = former && project.tasks.find(task => task.id === former.id &&
          (studioNameKey(task.name) !== studioNameKey(former.name) || task.package_path !== former.package_path));
        const id = (matched || renamed)?.id;
        if (id && value !== id) {
          config[key] = id;
          changed = true;
        }
      }
      return changed ? { ...node, config } : node;
    });
    if (activities.every((activity, index) => activity === task.activities[index]) &&
      groups?.every((group, index) => group === task.groups?.[index]) !== false) return updated;
    return { ...updated, activities, groups };
  });
  return {
    ...named(project),
    tasks,
    resources: namedList(project.resources),
    schemas: namedList(project.schemas),
    custom_functions: namedList(project.custom_functions),
  };
};
const normalizeProject = (value: any): Project => {
  const source = value && typeof value === "object" ? value : {};
  const tasks = Array.isArray(source.tasks) ? source.tasks : [];
  const normalizedTasks = tasks.map((rawTask: any, taskIndex: number) => {
    if (rawTask?.library_origin && !Array.isArray(rawTask.activities)) return rawTask as Task;
    if (rawTask?.library_origin) return {
      ...rawTask, activities: rawTask.activities.map((activity: any) =>
        activity.type === "native_map" ? { ...activity, type: "mapper" } : activity),
    } as Task;
    const task = rawTask && typeof rawTask === "object" ? rawTask : {};
    const activities = Array.isArray(task.activities) ? task.activities : [];
    const usedActivityNames = new Set<string>();
    return ensureTaskEnd({
      ...task,
      id: String(task.id || `task-${taskIndex + 1}`),
      name: String(task.name || `Task ${taskIndex + 1}`),
      kind: task.kind === "subtask" ? "subtask" : "starter",
      activities: activities.map((rawActivity: any, activityIndex: number) => {
        const activity = rawActivity && typeof rawActivity === "object" ? rawActivity : {};
        const position = activity.position && typeof activity.position === "object" ? activity.position : {};
        return {
          ...activity,
          id: String(activity.id || `activity-${taskIndex + 1}-${activityIndex + 1}`),
          type: activity.type === "native_map" ? "mapper"
            : /^data(?:weave)$/.test(String(activity.type || "")) ? "script_transform" : String(activity.type || "log"),
          name: uniqueActivityName(activityReferenceName(activity.name), usedActivityNames),
          position: {
            x: Number.isFinite(Number(position.x)) ? Number(position.x) : 80 + activityIndex * 190,
            y: Number.isFinite(Number(position.y)) ? Number(position.y) : 150,
          },
          config: activity.config && typeof activity.config === "object" ? activity.config : {},
        };
      }),
      transitions: Array.isArray(task.transitions) ? task.transitions : [],
      groups: Array.isArray(task.groups) ? task.groups.map((group: any) => ({ ...group, member_activity_ids: Array.isArray(group.member_activity_ids) ? group.member_activity_ids : [], config: group.config && typeof group.config === "object" ? group.config : {}, position: group.position || { x: 100, y: 100 }, size: group.size || { width: 420, height: 220 }, parent_group_id: group.parent_group_id || null })) : [],
      notes: normalizeNotes(task.notes),
    });
  });
  const suiteActivityAliases = new Map<string, Map<string, string>>();
  const migratedTasks = normalizedTasks.map((rawTask: Task) => {
    if (rawTask.library_origin) return rawTask;
    const task = repairCopiedTask(rawTask);
    const aliases = Object.fromEntries(task.activities.map((activity: Node) => [activity.id, activityReferenceName(activity.name)]));
    const renamed = new Map(Object.entries(aliases).filter(([from, to]) => from !== to));
    if (renamed.size) suiteActivityAliases.set(task.id, renamed);
    const references = Object.fromEntries(task.activities.flatMap((activity: Node) => [
      [activity.id, aliases[activity.id]],
      [String(activity.name || ""), aliases[activity.id]],
    ]));
    const migrate = (item: any): any => rewriteReferences(shortActivityReferences(item, (id) => Boolean(references[id])), references);
    return {
      ...task,
      activities: separateStackedActivities(task.activities.map((activity: Node) => ({ ...activity, id: aliases[activity.id], name: aliases[activity.id], config: migrate(activity.config) }))),
      transitions: task.transitions.map((transition) => ({ ...transition, condition: migrate(transition.condition), bw_xpath: rewriteBwEdgeVariables(transition, aliases), source: aliases[transition.source] || transition.source, target: aliases[transition.target] || transition.target })),
      groups: (task.groups || []).map((group) => ({ ...group, config: migrate(group.config), member_activity_ids: group.member_activity_ids.map((id) => aliases[id] || id) })),
      ...(task.tracked_fields ? { tracked_fields: rewriteReferences(task.tracked_fields, references) } : {}),
    };
  });
  const fallback = structuredClone(initial);
  const next = { ...fallback, ...source, tasks: migratedTasks.length ? normalizeTaskKinds(migratedTasks) : fallback.tasks } as Project;
  if (next.test_suites && suiteActivityAliases.size) next.test_suites = remapSuiteActivities(next.test_suites, suiteActivityAliases);
  next.active_task_id = next.tasks.some((task) => task.id === source.active_task_id && !task.library_origin)
    ? source.active_task_id : next.tasks.find(task => !task.library_origin)?.id || "";
  next.resources = Array.isArray(source.resources) ? source.resources : [];
  next.schemas = Array.isArray(source.schemas) ? source.schemas : [];
  next.shared_variables = Array.isArray(source.shared_variables) ? source.shared_variables.map((variable: SharedVariable) =>
    ({...variable, id: sharedVariableKey(variable)})) : undefined;
  next.custom_functions = Array.isArray(source.custom_functions) ? source.custom_functions : [];
  next.properties = source.properties && typeof source.properties === "object" ? source.properties : structuredClone(envs);
  if (!next.active_environment || !studioEnvironmentEnabled(next.active_environment) || !next.properties[next.active_environment]) {
    next.active_environment = next.properties.local ? "local" : Object.keys(next.properties).find(studioEnvironmentEnabled) || "local";
    if (!next.properties[next.active_environment]) next.properties = {...next.properties, local: newEnvironmentProperties()};
  }
  return normalizeObjectNames(next);
};
const validateTaskDefinition = (project: Project, task: Task, environment = project.active_environment): ValidationIssue[] => {
  if (task.library_origin) return [];
  const issues: ValidationIssue[] = [], ids = new Set(task.activities.map((item) => item.id));
  const add = (severity: ValidationIssue["severity"], category: string, message: string, remedy: string, activityId?: string, target?: ValidationIssue["target"]) =>
    issues.push({ id: `${task.id}-${issues.length}`, severity, category, message, remedy, taskId: task.id, activityId, target });
  const schemaIds = new Set(project.schemas.map(schema => schema.id));
  for (const variable of task.task_variables || []) {
    if (variable.schema_id && !schemaIds.has(variable.schema_id)) {
      add("error", "Task Variable", `${variable.name} references a missing schema.`,
        "Open Resources → Task Variables and select an available schema for this task's variable.");
    }
  }
  const events = taskEntryActivities(task.activities, task.transitions);
  const properties = new Map((project.properties[environment] || []).map(property => [property.key, property.value]));
  const configuredConnectionId = (value: unknown) => {
    if (typeof value !== "string") return undefined;
    return propertyBindingKey(value) ? String(fillProperties(value, properties) ?? "").trim() || undefined : value.includes("${") ? undefined : value;
  };
  const activityNames = new Map<string, string[]>();
  task.activities.forEach((item) => {
    const placeholder = item.config.aiTransportPlaceholder;
    if (placeholder?.role === "source" || placeholder?.role === "target") {
      const starter = placeholder.role === "source";
      add("error", "Activity", `Configure the ${starter ? "starter" : "publication"} transport for ${placeholder.protocol}.`,
        starter ? "Add a starter activity from the Activity Palette to replace this placeholder."
          : "Click the placeholder's add-activity control and select the publication activity. Map the transformed input.", item.id);
    }
    const name = String(item.name || "").trim().toLowerCase();
    if (name) activityNames.set(name, [...(activityNames.get(name) || []), item.id]);
  });
  activityNames.forEach((activityIds) => {
    if (activityIds.length > 1) add("error", "Activity", `${task.name} contains duplicate activity names.`, "Give each activity a unique display name within this Task.", activityIds[1]);
  });
  const enabled = (value: unknown) => value === true || value === "true";
  task.activities.forEach((item) => {
    const operation = String(item.config?.operation || "").toLowerCase();
    if (item.type !== "snowflake" || !["update", "delete"].includes(operation)) return;
    if (String(item.config?.parameterColumns ?? "").trim() || enabled(item.config?.merge) || enabled(item.config?.allowAllRows)) return;
    add("error", "Activity", `${item.name || "Snowflake activity"} would ${operation} every row: no WHERE parameter columns are set.`,
      "Enter WHERE / Parameter columns, or select Allow all rows if every row must be affected.", item.id);
  });
  if (events.length !== 1) add("error", "Flow", `${task.name} has ${events.length} event activities.`, "Each task must contain exactly one starter/event activity.");
  if (!task.activities.some(isTaskTerminal)) add("error", "Flow", `${task.name} has no terminal activity.`, "Connect successful paths to End or HTTP Send Response.");
  task.transitions.forEach((transition) => {
    const target = { kind: "transition", id: transition.id } as const;
    if (!ids.has(transition.source) || !ids.has(transition.target)) add("error", "Transition", "A transition references a missing activity.", "Reconnect or delete the invalid transition.", undefined, target);
    if (transition.source === transition.target) add("warning", "Transition", "A transition connects an activity to itself.", "Connect it to the intended downstream activity.", transition.source, target);
    const mistake = transition.type === "success_condition" && !transition.bw_xpath && conditionMistake(transition.condition || "");
    if (mistake) add("error", "Transition", `A transition condition is not valid: ${mistake}.`, "Correct the condition in the transition editor.", transition.source, target);
    if (transition.type === "success_condition" && !transition.condition?.trim()) add("error", "Transition", "A conditional transition has no executable condition.", "Enter and evaluate a boolean condition in the transition editor.", transition.source, target);
  });
  for (const [id, reason] of idleTransitions(task.transitions, task.activities)) add("warning", "Transition", reason, "Change the transition type, or delete the transition.",
    task.transitions.find(item => item.id === id)?.source, { kind: "transition", id });
  const startIds = [...events, ...task.activities.filter(item => item.type === "catch")].map(item => item.id);
  const reachable = new Set(startIds), queue = [...startIds];
  // Index transitions by source once: scanning every transition for each
  // visited activity made validation O(activities × transitions).
  const outgoing = new Map<string, string[]>();
  task.transitions.forEach((transition) => {
    const targets = outgoing.get(transition.source);
    if (targets) targets.push(transition.target); else outgoing.set(transition.source, [transition.target]);
  });
  for (let index = 0; index < queue.length; index++) {
    (outgoing.get(queue[index]) || []).forEach((next) => {
      if (!reachable.has(next)) { reachable.add(next); queue.push(next); }
    });
  }
  task.activities.filter((item) => !reachable.has(item.id)).forEach((item) => add("warning", "Flow", `${item.name} is not on an executable path.`, "Connect it to an upstream activity or remove it.", item.id));
  const groups = task.groups || [], groupIds = new Set(groups.map((group) => group.id)), memberships = new Map<string, string>();
  groups.forEach((group) => {
    if (!group.member_activity_ids.length && !groups.some((child) => child.parent_group_id === group.id)) add("error", "Loop", `${group.name} is empty.`, "Add one or more connected activities or child loops to the loop.", undefined, { kind: "group", id: group.id });
    if (group.parent_group_id && !groupIds.has(group.parent_group_id)) add("error", "Loop", `${group.name} has a missing parent loop.`, "Choose an existing parent loop or make it top-level.", undefined, { kind: "group", id: group.id });
    group.member_activity_ids.forEach((activityId) => {
      if (!ids.has(activityId)) add("error", "Loop", `${group.name} references a missing activity.`, "Remove the stale member reference.", undefined, { kind: "group", id: group.id });
      if (memberships.has(activityId)) add("error", "Loop", `${task.activities.find((item) => item.id === activityId)?.name || activityId} belongs directly to multiple loops.`, "Keep one direct loop owner; use parent loops for nesting.", activityId);
      memberships.set(activityId, group.id);
    });
    const mistake = conditionMistake(String((["if", "while", "repeat"].includes(group.type) ? group.config.condition : group.type === "repeat_on_error" ? group.config.stopCondition : "") || ""));
    if (mistake) add("error", "Loop", `${group.name} condition is not valid: ${mistake}.`, "Correct the condition in the loop settings.", undefined, { kind: "group", id: group.id });
    if (["if", "while"].includes(group.type) && !String(group.config.condition || "").trim()) add("error", "Loop", `${group.name} requires a condition.`, "Configure a boolean condition expression.", undefined, { kind: "group", id: group.id });
    if (["for_each", "iterate", "parallel_for_each"].includes(group.type) && !String(group.config.source ?? group.config.collection ?? "").trim() && !Array.isArray(group.config.source ?? group.config.collection) && !(group.type === "for_each" && group.config.start !== undefined && group.config.end !== undefined)) add("error", "Loop", `${group.name} requires an iteration source.`, "Map a collection expression or configure a For Each counter range.");
    if (["for_each", "iterate", "parallel_for_each"].includes(group.type) && !/^[A-Za-z_][\w-]*$/.test(String(group.config.currentElementName || group.config.itemVariable || "currentElement").trim())) add("error", "Loop", `${group.name} has an invalid current element name.`, "Use a variable name beginning with a letter or underscore.");
    if (group.type === "repeat" && !String(group.config.condition || "").trim() && group.config.count === undefined && group.config.iterations === undefined) add("error", "Loop", `${group.name} requires a stop condition.`, "Configure the Repeat Until True condition.", undefined, { kind: "group", id: group.id });
    if (group.type === "repeat_on_error" && !group.config.resetOnRetry && !String(group.config.stopCondition || "").trim()) add("error", "Loop", `${group.name} requires an error stop condition.`, "Map a boolean stop condition or enable isolated retries.", undefined, { kind: "group", id: group.id });
    if (group.type === "transaction_jdbc") {
      const resourceId = configuredConnectionId(group.config.resourceId);
      if (!group.config.resourceId || resourceId && !project.resources.some((resource) => resource.id === resourceId && resource.type === "jdbc")) add("error", "Loop", `${group.name} requires one JDBC connection.`, "Select the JDBC resource used by every JDBC activity in this transaction.", undefined, { kind: "group", id: group.id });
    }
    const descendantMembers = (groupId: string, seen = new Set<string>()): Set<string> => {
      if (seen.has(groupId)) return new Set(); seen.add(groupId);
      const selectedGroup = groups.find((item) => item.id === groupId), result = new Set(selectedGroup?.member_activity_ids || []);
      groups.filter((item) => item.parent_group_id === groupId).forEach((child) => descendantMembers(child.id, seen).forEach((id) => result.add(id)));
      return result;
    };
    const members = descendantMembers(group.id);
    const exits = task.transitions.filter(edge => members.has(edge.source) && !members.has(edge.target));
    // The engine and the loop dialog use the same rules: an Error arrow or a break is not a second exit.
    if (members.size) for (const issue of loopWiringProblems(group, groups, members, task.transitions, task.activities)) add("error", "Loop", `${group.name}: ${issue}`, "Open the loop, or change its arrows on the canvas.", undefined, { kind: "group", id: group.id });
    if (Array.isArray(group.config.faultHandlers) && group.config.faultHandlers.some(handler => handler.action === "continue") && (exits.length !== 1 || (exits[0].type && exits[0].type !== "success"))) add("error", "Loop", `${group.name} needs one unconditional exit to continue after a fault.`, "Connect a single Success transition to the next activity.");
  });
  const connectionTypes = new Set(["jdbc", "snowflake", "amqp", "ftp", "sftp", "http", "ems", "jms", "kafka", "pubsub", "sap"]);
  task.activities.forEach((item) => {
    const operation = item.config.operation || "";
    const connectionId = configuredConnectionId(item.config.resourceId);
    const faultVariable = item.config.errorPolicy?.outputVariable;
    if (task.task_variables?.some(variable => variable.name === faultVariable) &&
        activityGroupVariables(item, task, [], [], [], false).some(variable => variable.name === faultVariable && variable.scope === "Task variable")) {
      add("error", "Task Variable", `${item.name} writes its error directly to Task Variable "${faultVariable}".`,
        "Use a separate error output variable or use Assign on the error path.", item.id);
    }
    if (isSharedVariableActivity(item)) {
      const config = item.config || {};
      const variable = sharedVariableForConfig(config, project.shared_variables || []);
      if (config.sharedVariableId ? !variable : !(String(config.name || "").trim() || config.inputMappings?.name)) {
        add("error", "Shared Variable", `${item.name} needs a shared variable resource.`,
          "Declare it under Resources → Shared Variables and select it in Configuration.", item.id);
      } else if (variable?.schema_id && !schemaIds.has(variable.schema_id)) {
        add("error", "Shared Variable", `${variable.name} references a missing schema.`,
          "Open Resources → Shared Variables and select an available schema.", item.id);
      }
    }
    if (item.type === "basic" && ["assign", "get_process_variable"].includes(operation) &&
        !String(item.config.variable || "").trim() && !item.config.inputMappings?.variable) {
      add("error", "Task Variable", `${item.name} needs a task variable.`,
        "Declare it under Resources → Task Variables and select it in Configuration.", item.id);
    }
    for (const issue of activityMappingIssues(item,task,project.tasks,project.schemas,project.resources, false, project.shared_variables)) {
      add('error','Input mapping',`${item.name} / ${issue.path}: ${issue.error}`,'Review this field in the Input tab before exporting or deploying.',item.id,{kind:"input",field:issue.target});
    }
    if (item.type === "timer") {
      const mode = item.config.scheduleMode || "dateTime";
      if (mode === "dateTime" && !item.config.scheduledDateTime && item.config.runOnceOnLocalStart === false) add("error", "Scheduler", `${item.name} has no execution date and time.`, "Choose a date/time or enable local Run once for testing.", item.id);
      if (mode === "cron" && !String(item.config.cronExpression || "").trim()) add("error", "Scheduler", `${item.name} has no cron expression.`, "Enter a five-field cron expression.", item.id);
      if (!knownTimeZone(item.config.timezone)) add("error", "Scheduler", `${item.name} has the unknown time zone ${item.config.timezone}.`, "Choose UTC or a zone by name, such as Europe/Berlin.", item.id);
    }
    const ownConnection = !isIdocParser(item) || usesJidocLibrary(item.config);
    if (connectionTypes.has(item.type) && ownConnection && !item.config.resourceId && !["http_listener", "start", "end"].includes(item.type)) add("error", "Connection", `${item.name} has no shared connection.`, "Select a compatible shared connection in Configuration.", item.id);
    if (connectionId && ownConnection && !project.resources.some((resource) => resource.id === connectionId)) add("error", "Connection", `${item.name} references a missing shared connection.`, "Select an existing connection or create one under Resources.", item.id);
    if (item.type === "call_task") {
      const dynamic = String(item.config.dynamicTaskId || "").trim();
      const fallbackValid = !!resolveWorkspaceSubtask(project.tasks, String(item.config.taskId || "").trim());
      // With a dynamic override only the override is used, so a wrong name fails even when a Sub Task is selected.
      const resolved = String(fillProperties(dynamic, properties) ?? "").trim();
      if (resolved && !resolved.includes("${") && !resolveWorkspaceSubtask(project.tasks, resolved)) add("error", "Task", `${item.name} calls the unknown Sub Task ${resolved}.`, "Correct the dynamic Sub Task. Use Package/Name when two Sub Tasks have the same name.", item.id);
      if (!dynamic && !fallbackValid) add("error", "Task", `${item.name} has no valid Sub Task or dynamic override.`, "Select a fallback Sub Task or enter a dynamic ID/name expression.", item.id);
      if (dynamic.startsWith("${") && !dynamic.endsWith("}")) add("error", "Task", `${item.name} has an incomplete dynamic Sub Task expression.`, "Close the expression with } or enter a literal Sub Task ID/name.", item.id);
    }
    for (const name of mcpToolTasks(item)) if (!resolveWorkspaceSubtask(project.tasks, name)) add("error", "Task", `${item.name} offers the unknown Sub Task ${name} as a tool.`, "Correct the name in Tools. Use Package/Name when two Sub Tasks have the same name.", item.id);
    if (["mapper", "transform", "ai_transform"].includes(item.type)) {
      // The target schema is optional once fields are mapped: the runtime builds the result from the mappings.
        if (!item.config.mappings?.length && !Object.keys(item.config.targetSchema || {}).length && !String(item.config.targetSchemaText || "").trim() && !item.config.targetSchemaId) add("mapping", "DataCompose", `${item.name} has no target schema.`, "Select an XSD from Project Schemas or define an inline target schema.", item.id);
      if (!(item.config.mappings || []).length) add("mapping", "DataCompose", `${item.name} has no field mappings.`, "Map execution-path fields to the target schema.", item.id, {kind:"input"});
    }
    if (item.type === "script_transform") {
      const script = String(item.config.script || "");
      if (!script.trim()) add("error", "Transform", `${item.name} has no transform script.`, "Enter or AI-generate an executable transform script.", item.id);
      else if (!script.includes("---")) add("error", "Transform", `${item.name} is missing the script header/body separator.`, "Add --- before the transform expression.", item.id);
      if (item.config.aiReviewRequired) add("mapping", "Transform", `${item.name} contains an unreviewed AI-generated draft.`, "Review the script and run Map & Test before packaging.", item.id);
    }
    if (item.type === "jdbc" && operation === "call" && !String(item.config.procedure || "").trim()) add("error", "JDBC", `${item.name} has no procedure or function.`, "Select or enter a stored procedure/function.", item.id);
    if (item.type === "jdbc" && !["call", "metadata", "health_check"].includes(operation) && !String(item.config.sql || "").trim() && !item.config.overrideSqlStatement) add("error", "JDBC", `${item.name} has no SQL statement.`, "Build SQL in the JDBC designer or enable a mapped SQL override.", item.id);
    if (item.type === "snowflake") {
      if (!item.config.resourceId) add("error", "Snowflake", `${item.name} has no Snowflake JDBC connection.`, "Select a Snowflake shared connection.", item.id);
      if (operation === "query" && !String(item.config.statement || item.config.sql || item.config.entity || "").trim()) add("error", "Snowflake", `${item.name} has no SELECT statement or entity.`, "Choose downloaded metadata or enter a Snowflake SELECT statement.", item.id);
      if (["insert", "update", "delete", "bulk_load"].includes(operation) && !String(item.config.entity || item.config.tableName || "").trim()) add("error", "Snowflake", `${item.name} has no target entity.`, "Choose a downloaded table or enter the target table name.", item.id);
      if (item.config.merge && !String(item.config.mergeOnColumns || "").trim()) add("error", "Snowflake", `${item.name} enables Merge without Merge On Columns.`, "Enter one or more comma-separated match columns.", item.id);
      if (operation === "insert" && item.config.merge && Number(fillProperties(item.config.batchSize || 100, properties)) !== 1) add("error", "Snowflake", `${item.name} Merge requires Batch Size 1.`, "Set Batch Size to 1 as required by the Snowflake plug-in.", item.id);
    }
    if (item.type === "amqp" && !item.config.resourceId) add("error", "AMQP", `${item.name} has no AMQP connection.`, "Select an AMQP shared connection.", item.id);
    if (item.type === "basic" && ["email_send", "email_receive", "ldap_search", "ldap_modify"].includes(operation) && !item.config.resourceId) add("error", "Connections", `${item.name} has no ${operation.startsWith("email_send") ? "SMTP" : operation.startsWith("email_") ? "IMAP" : "LDAP"} connection.`, "Select or create the shared connection in Configuration.", item.id);
    const missingGroup = activityInstallIssue(item.type, operation, item.config?.variant);
    if (missingGroup)
      add("error", "Installation", `${item.name} needs ${missingGroup}, which is not installed on this computer.`,
        `Run MINA Studio setup again and select ${missingGroup}, or open this project where it is installed.`, item.id);
    if (item.type === "basic" && ["copybook_parse", "copybook_render", "copybook_layout"].includes(operation) && !String(item.config.copybook || "").trim())
      add("error", "COBOL copybook", `${item.name} has no copybook.`, "Paste the COBOL record layout (the 01 level and its fields).", item.id);
    if (item.type === "basic" && ["protobuf_parse", "protobuf_render", "grpc_invoke"].includes(operation) && !String(item.config.descriptorSetFile || item.config.descriptorSet || "").trim())
      add("error", "Protocol Buffers", `${item.name} has no descriptor set.`, "Choose the .desc file made with protoc --include_imports --descriptor_set_out.", item.id);
    if (item.type === "basic" && ["protobuf_parse", "protobuf_render"].includes(operation) && !String(item.config.messageType || "").trim())
      add("error", "Protocol Buffers", `${item.name} has no message type.`, "Enter the full message name, for example acme.orders.v1.Order.", item.id);
    if (item.type === "basic" && operation === "grpc_invoke" && (!String(item.config.grpcTarget || "").trim() || !String(item.config.grpcMethod || "").trim()))
      add("error", "gRPC", `${item.name} needs a target and a method.`, "Enter host:port and the method as package.Service/Method.", item.id);
    if (item.type === "basic" && operation === "graphql_invoke" && !String(item.config.query || "").trim()) add("error", "GraphQL", `${item.name} has no GraphQL query.`, "Enter the query or mutation document.", item.id);
    if (item.type === "excel" && item.config.operation === "write" && item.config.outputMode === "file" && !String(item.config.filePath || item.config.inputMappings?.filePath || "").trim()) add("error", "Excel", `${item.name} has no output workbook path.`, "Enter an .xlsx output path or choose Base64 output.", item.id);
    if (item.type === "excel" && item.config.operation !== "write" && !String(item.config.filePath || item.config.inputMappings?.filePath || "").trim()) add("error", "Excel", `${item.name} has no workbook path.`, "Enter a workbook path or map filePath in Input.", item.id);
    if (item.type === "basic" && operation === "external_command" && !String(item.config.command || item.config.inputMappings?.command || "").trim()) add("error", "External Command", `${item.name} has no executable command.`, "Enter a command or map it in Input.", item.id);
    if (item.type === "basic") securityActivityIssues(operation, item.config).forEach(issue => add("error", "Security", `${item.name}: ${issue.message}`, issue.remedy, item.id));
    if (item.type === "file" && operation === "poll" && !String(item.config.path || item.config.filePath || "").trim()) add("warning", "Configuration", `${item.name} has no file path.`, "Configure the directory to watch.", item.id);
    if (isIdocParser(item)) {
      if (item.config.schemaId && !project.schemas.some((schema) => schema.id === item.config.schemaId || schema.name === item.config.schemaId)) add("error", "SAP IDoc configuration", `${item.name} references a missing IDoc schema.`, "Select the XSD of the IDoc type in Configuration.", item.id);
      else if (!item.config.schemaId && !item.config.schemaText && !inheritedIdocDefinition(item, task.activities, project.resources)) add("error", "SAP IDoc configuration", `${item.name} has no IDoc schema.`, "Select the XSD of the IDoc type in Configuration (Resources → Schemas), or use the parser in the task of an IDoc Listener that has an IDoc type.", item.id);
    } else if (item.type === "sap" && operation.includes("idoc")) {
      // Match the runtime's shared-connection inheritance. A fetched IDoc is
      // often selected on the connection, not copied into every activity.
      const connection = project.resources.find((resource) => resource.id === connectionId && resource.type === "sap");
      const sapConfig = { ...(connection?.config || {}), ...item.config };
      const selectedIdoc = sapConfig.idocCatalog?.find((entry: any) => entry.idocType === sapConfig.idocType) || sapConfig.selectedIdoc;
      const idocType = sapConfig.idocType || selectedIdoc?.idocType;
      if (!String(idocType || "").trim()) add("error", "SAP IDoc configuration", `${item.name} has no IDoc type configured or inherited from its SAP connection.`, "Retrieve and select an IDoc type on the selected SAP shared connection, or select one in activity Configuration. Input mappings are not required for a listener; a parser can consume the previous activity output.", item.id);
    }
    if (item.type === "sap" && operation === "idoc_listener" && !["", "nomessaging", "direct"].includes(String(item.config.messagingSource || "NoMessaging").toLowerCase().replace(/\s/g, ""))) {
      const messagingId = configuredConnectionId(item.config.messagingResourceId);
      if (!item.config.messagingResourceId) add("error", "SAP IDoc messaging", `${item.name} has no messaging shared connection.`, "Select the EMS, JMS, or Kafka connection used by the IDoc bridge.", item.id);
      else if (messagingId && project.resources.find((resource) => resource.id === messagingId)?.type !== String(item.config.messagingSource).toLowerCase()) add("error", "SAP IDoc messaging", `${item.name} has a mismatched messaging connection.`, `Select a ${item.config.messagingSource} shared connection.`, item.id);
      if (!String(item.config.messagingDestination || "").trim()) add("error", "SAP IDoc messaging", `${item.name} has no queue or topic.`, "Configure the bridge queue/topic carrying the flat or XML IDoc.", item.id);
    }
    if (item.type === "sap" && ["post_idoc", "idoc_reader", "invoke_rfc_bapi"].includes(operation)) {
      const protocol = String(item.config.transactionProtocol || (operation === "invoke_rfc_bapi" ? item.config.invocationProtocol : item.config.idocInputMode) || "").toLowerCase().replace(/[-/]/g, "");
      if (protocol === "qrfc" && !String(item.config.queueName || "").trim()) add("error", "SAP qRFC", `${item.name} uses qRFC without a queue name.`, "Configure the SAP outbound queue name so exactly-once-in-order delivery can be established.", item.id);
    }
    if (item.type === "sap" && ["invoke_rfc_bapi", "rfc_bapi_listener"].includes(operation) && String(item.config.invocationProtocol || "").toLowerCase().replace(/[-/]/g, "") === "bgrfc") add("error", "SAP bgRFC", `${item.name} uses bgRFC, which the MINA SAP bridge does not support.`, "Select Request/Reply (sRFC), tRFC, or qRFC. The runtime rejects bgRFC instead of running it as synchronous RFC.", item.id);
    if (item.type === "sap" && operation === "rfc_bapi_listener") {
      if (!String(item.config.functionName || "").trim()) add("error", "SAP RFC/BAPI", `${item.name} has no fetched RFC/BAPI function.`, "Select the released SAP RFC/BAPI function handled by this listener.", item.id);
      const protocol = String(item.config.invocationProtocol || "Request/Reply").toLowerCase().replace(/[-/]/g, "");
      const downstream = new Set<string>(), pending = [item.id];
      while (pending.length) {
        const current = pending.shift()!;
        task.transitions.filter((edge) => edge.source === current).forEach((edge) => { if (!downstream.has(edge.target)) { downstream.add(edge.target); pending.push(edge.target); } });
      }
      if (["requestreply", "srfc"].includes(protocol) && !task.activities.some((candidate) => downstream.has(candidate.id) && candidate.type === "sap" && candidate.config.operation === "reply_rfc_bapi")) add("error", "SAP RFC/BAPI", `${item.name} is Request/Reply but has no Reply from RFC/BAPI activity.`, "Add and connect Reply from RFC/BAPI so SAP receives export and table parameters.", item.id);
    }
  });
  return issues;
};
type PackageValidationScope = {
  includedTaskIds: string[];
  environments: string[];
  taskIdsByEnvironment?: Record<string, string[]>;
};
const validateProjectDefinition = (project: Project, scope?: PackageValidationScope) => {
  const includedIds = scope && new Set(scope.includedTaskIds);
  const tasks = includedIds ? project.tasks.filter(task => includedIds.has(task.id)) : project.tasks;
  const taskIdsByEnvironment = new Map(scope?.environments.map(environment =>
    [environment, new Set(scope.taskIdsByEnvironment?.[environment] ?? scope.includedTaskIds)]));
  const issues = scope ? tasks.flatMap(task => scope.environments.flatMap(environment =>
    taskIdsByEnvironment.get(environment)?.has(task.id) ? validateTaskDefinition(project, task, environment).map(issue => ({
      ...issue, id: `${environment}:${issue.id}`, message: scope.environments.length > 1 ? `[${environment}] ${issue.message}` : issue.message,
    })) : [])) : tasks.flatMap(task => validateTaskDefinition(project, task));
  for (const category of ["tasks","resources","schemas"] as const) for (const item of project[category]) {
    if (includedIds && category === "tasks" && !includedIds.has(item.id)) continue;
    const message = workspaceNameConflict(project,item.name,packagePath(item.package_path),{category,id:item.id});
    if (message) issues.push({id:`duplicate-name-${category}-${item.id}`,severity:"error",category:"Project Explorer",message,
      remedy:"Rename the object or move it to a different package.", ...(category === "tasks" ? {taskId:item.id} : {target:{kind:category === "resources" ? "resource" : "schema", id:item.id}})});
  }
  for (const call of recursiveCalls(project.tasks)) if (!includedIds || includedIds.has(call.taskId)) issues.push({ id: `recursive-call-${call.taskId}-${call.activityId}`,
    severity: "warning", category: "Task", message: `${call.activity} calls ${call.target}, which leads back to this task.`,
    remedy: "Make sure a condition ends the calls. The runtime stops after 100 nested Sub Tasks.", taskId: call.taskId, activityId: call.activityId });
  const routeProperties = new Map((project.properties[scope?.environments[0] || project.active_environment] || []).map(property => [property.key, property.value]));
  for (const duplicate of duplicateHttpRoutes(tasks, project.resources, value => fillProperties(value, routeProperties))) issues.push({ id: `http-route-${duplicate.taskId}-${duplicate.activityId}`,
    severity: "warning", category: "HTTP", message: `${duplicate.name} listens on ${duplicate.method} ${duplicate.path}, the same as ${duplicate.previous}.`,
    remedy: "Use a different path, method or port. Two listeners with the same route cannot run in one application.", taskId: duplicate.taskId, activityId: duplicate.activityId });
  for (const conflict of listenerPortConflicts(tasks, project.resources, value => fillProperties(value, routeProperties))) issues.push({ id: `listener-port-${conflict.taskId}-${conflict.activityId}`,
    severity: "warning", category: "Listener", message: `${conflict.name} listens on port ${conflict.port}, the same as ${conflict.previous}.`,
    remedy: "Give each MLLP Receive a port of its own. Two listeners on one port cannot run on the same computer.", taskId: conflict.taskId, activityId: conflict.activityId });
  for (const conflict of sapListenerConflicts(tasks, project.resources, value => fillProperties(value, routeProperties))) issues.push({ id: `sap-listener-${conflict.taskId}-${conflict.activityId}`,
    severity: "error", category: "SAP listener", message: `${conflict.name} uses the same SAP program ID as ${conflict.previous}.`,
    remedy: "SAP delivers each message of a program ID to one listener. Give each SAP starter its own program ID.", taskId: conflict.taskId, activityId: conflict.activityId });
  const environments = Object.entries(project.properties).filter(([name]) => !scope || scope.environments.includes(name));
  const canonical = new Set((project.properties.local || environments[0]?.[1] || []).map((item) => item.key));
  environments.forEach(([environment, properties]) => {
    const keys = new Set(properties.map((item) => item.key));
    canonical.forEach((key) => { if (!keys.has(key)) issues.push({ id: `property-${environment}-${key}`, severity: "warning", category: "Properties", message: `${environment}.properties is missing ${key}.`, remedy: "Add the property so mappings behave consistently in every environment.", target:{kind:"properties", id:environment} }); });
  });
  const declared = declaredProperties(project.properties);
  const resourceReferences = propertyReferences(project.resources.map(resource => resource.config), declared);
  const taskReferences = new Map(tasks.map(task => [task.id, propertyReferences([task.activities.map(activity => activity.config),
    task.groups?.map(group => group.config), task.transitions.map(edge => edge.condition)], declared)]));
  environments.forEach(([environment, properties]) => {
    const profileTaskIds = taskIdsByEnvironment.get(environment);
    const referenced = new Set(resourceReferences);
    for (const [taskId, keys] of taskReferences) {
      if (!profileTaskIds || profileTaskIds.has(taskId)) keys.forEach(key => referenced.add(key));
    }
    const keys = new Set(properties.map(item => item.key));
    referenced.forEach(key => {
      if (!keys.has(key)) issues.push({ id: `mapping-${environment}-${key}`, severity: "mapping", category: "Property mapping", message: `${key} is referenced but missing from ${environment}.properties.`, remedy: "Create the property or replace the expression with a valid project property.", target:{kind:"properties", id:environment} });
    });
  });
  if (!project.name.trim()) issues.push({ id: "project-name", severity: "error", category: "Project", message: "Application name is empty.", remedy: "Rename the application.", target:{kind:"application"} });
  if (!project.packaging?.artifact_name || !project.packaging?.version) issues.push({ id: "packaging", severity: "warning", category: "Packaging", message: "Packaging metadata is incomplete.", remedy: "Configure artifact name and version under Packaging.", target:{kind:"packaging"} });
  return issues;
};
type ProjectSaveLocation =
  | { format: "folder"; destination: string | FileSystemDirectoryHandle }
  | { format: "package" | "json"; destination: string | FileSystemFileHandle; filename: string };
type WorkspaceEntry = { project: Project; saved: boolean; location?: ProjectSaveLocation; message?: string; mypyUnitSuite?: string };

// Electron prefixes errors thrown by the desktop process; show only the message.
function desktopErrorMessage(error: unknown, fallback: string): string {
  const message = String((error as { message?: unknown })?.message || error || fallback);
  return message.replace(/^Error invoking remote method '[^']+':\s*/, "").replace(/^(\w*Error):\s*/, "") || fallback;
}
// Shared project folders and files are locked to one Studio user at a time (desktop only).
async function lockProjectLocation(location: ProjectSaveLocation | null | undefined): Promise<void> {
  if (!location || typeof location.destination !== "string" || !window.minaDesktop?.lockProjectLocation) return;
  await window.minaDesktop.lockProjectLocation({ path: location.destination, kind: location.format === "folder" ? "folder" : "file" });
}
function releaseProjectLocation(location: ProjectSaveLocation | null | undefined): void {
  if (!location || typeof location.destination !== "string" || !window.minaDesktop?.releaseProjectLocation) return;
  void window.minaDesktop.releaseProjectLocation(location.destination).catch(() => undefined);
}

function rememberedProjectLocation(projectId: string): ProjectSaveLocation | null {
  if (!window.minaDesktop) return null;
  const saved = localStorage.getItem(`mina-project-save-location:${projectId}`);
  if (saved) {
    try {
      const {format, destination, filename} = JSON.parse(saved);
      if (typeof destination === "string" && destination) {
        if (format === "folder") return { format, destination };
        if ((format === "package" || format === "json") && typeof filename === "string") return { format, destination, filename };
      }
    } catch { return null; }
  }
  // Older versions only kept the folder reliably. An old archive path may have come from Export.
  const legacy = localStorage.getItem(`mina-project-path:${projectId}`);
  return legacy && !/\.(mpackage|mpkg|ifproject|ifpackage|ifpkg|zip|json|bwp)$/i.test(legacy)
    ? { format: "folder", destination: legacy } : null;
}
type WorkspaceStatus = { name: string; dirty: boolean; active: boolean; isDirty: () => boolean;
  save: () => Promise<boolean>; discard: (exiting: boolean) => Promise<void>; project: () => Project };
type WorkspaceAppearance = ReturnType<typeof useFontPreferences> & {
  theme: string; setTheme: React.Dispatch<React.SetStateAction<string>>;
  plainMode: "light" | "dark"; setPlainMode: React.Dispatch<React.SetStateAction<"light" | "dark">>;
  themeMotion: boolean; setThemeMotion: React.Dispatch<React.SetStateAction<boolean>>;
  animatedThemes: boolean; setAnimatedThemes: React.Dispatch<React.SetStateAction<boolean>>;
};
type WorkspaceActions = {
  open: (entry: WorkspaceEntry) => void;
  focusOpen: (id: string) => boolean;
  ids: () => string[];
  close: (id: string) => void;
  requestClose: (id: string) => void;
  requestCloseMany: (ids: string[]) => void;
  home: () => void;
  savedProjects: () => void;
  deployments: () => void;
  exit: () => void;
  update: (id: string, value: WorkspaceStatus) => void;
};

type ExecutionBatch = { id: string; mode: "run" | "debug"; active: boolean; tasks: {taskId: string; name: string; packagePath?: string; status: string}[]; view?: any; endpoints?: any[]; stateToken?: string };

function App({ workspace, entry, appearance }: { workspace: WorkspaceActions; entry?: WorkspaceEntry; appearance: WorkspaceAppearance }) {
  const initialProject = entry?.project && !studioEnvironmentEnabled(entry.project.active_environment)
    ? normalizeProject(entry.project) : entry?.project || initial;
  const initialSelection = initialProject.tasks.find(task => task.id === initialProject.active_task_id)?.activities[0]?.id || "";
  const [project, setProjectState] = useState<Project>(initialProject),
    [selected, setSelected] = useState(initialSelection),
    [selectedIds, setSelectedIds] = useState<string[]>(initialSelection ? [initialSelection] : []),
    [selectedEdge, setSelectedEdge] = useState<string | null>(null),
    [selectedResource, setSelectedResource] = useState<string | null>(null),
    [logs, setLogs] = useState<any[]>(entry?.message ? [{ level: "INFO", message: entry.message }] : []),
    [open, setOpen] = useState<Record<string, boolean>>({
      Tasks: true,
      Resources: true,
      Connections: true,
      Libraries: true,
      SharedVariables: true,
      TaskVariables: true,
      Packaging: true,
      Schemas: true,
      Properties: true,
      Tests: true,
      "Starters & Tasks": true,
      File: true,
      "EMS": true,
      Kafka: true,
      "GCP Pub/Sub": true,
    }),
    [selectedFolder, setSelectedFolder] = useState(""),
    [filesDialog, setFilesDialog] = useState<FilesDialog | null>(null),
    [menu, setMenu] = useState<any>(null),
    [taskDialog, setTaskDialog] = useState<{ kind: "starter" | "subtask"; path?: string } | null>(null),
    [connectionDialog, setConnectionDialog] = useState<{ kind: ConnectionKind; select?: (resource: Resource) => void; path?: string } | null>(null),
    [pendingEndpoint, setPendingEndpoint] = useState<{ definition: Def; position?: ActivityPlacement } | null>(null),
    [editingConnection, setEditingConnection] = useState<Resource | null>(null),
    [connectionReviewProfile, setConnectionReviewProfile] = useState<{id: string; environment: string} | null>(null),
    [schemaEditor, setSchemaEditor] = useState<SchemaDoc | "new" | null>(null),
    [schemaPackage, setSchemaPackage] = useState(DEFAULT_PACKAGE),
    [objectPackageDialog, setObjectPackageDialog] = useState<{ category: PackageCategory; parent?: string; itemId?: string; moving?: string; renaming?: string } | null>(null),
    [renameArtifactOpen, setRenameArtifactOpen] = useState(false),
    [collapsedPackages, setCollapsedPackages] = useState<Record<string, boolean>>({}),
    [aiBuilderOpen, setAiBuilderOpen] = useState(false),
    [aiFlowRequirement, setAiFlowRequirement] = useState<string | null>(null),
    [jiraStoryOpen, setJiraStoryOpen] = useState(false),
    [homeBuildOpen, setHomeBuildOpen] = useState(false),
    [apiBlueprintOpen, setApiBlueprintOpen] = useState(false),
    [catchAIOpen, setCatchAIOpen] = useState<string | null>(null),
    [packageOpen, setPackageOpen] = useState(false),
    [openSourceOpen, setOpenSourceOpen] = useState(false),
    [exportSourceOpen, setExportSourceOpen] = useState(false),
    [debugState, setDebugState] = useState<any>(null),
    [jobDataOpen, setJobDataOpen] = useState(false),
    [debugToolsOpen, setDebugToolsOpen] = useState(false),
    [launchMode, setLaunchMode] = useState<SetupMode | null>(null),
    [launchTaskId, setLaunchTaskId] = useState(""),
    [executionEnvironment, setExecutionEnvironment] = useState<string>(),
    [debugTraceTab, setDebugTraceTab] = useState<"threads" | "metrics" | null>(null),
    [debugReview, setDebugReview] = useState<{ projectId: string; sessionId: string } | null>(null),
    [debugCommandError, setDebugCommandError] = useState(""),
    [debugToolsSection, setDebugToolsSection] = useState(5),
    [executionOutputs, setExecutionOutputs] = useState<Record<string, any>>({}),
    [endpoints, setEndpoints] = useState<any[]>([]),
    [runtimeState, setRuntimeState] = useState<any>(null),
    [systemLogInfo, setSystemLogInfo] = useState<any>(null),
    [initialDebugProfile] = useState(() => loadDebugProfile(initialProject.id)),
    [breakpointProfile, setBreakpointProfile] = useState<{ projectId: string; rules: DebugBreakpointRule[] } | null>(() =>
      ({ projectId: initialProject.id, rules: liveRules(initialDebugProfile.rules, initialProject.tasks) })),
    [debugWatches, setDebugWatches] = useState<string[]>(initialDebugProfile.watches),
    [pauseOnDebugError, setPauseOnDebugError] = useState(initialDebugProfile.pauseOnError),
    [debugErrorTypes, setDebugErrorTypes] = useState<string[]>(initialDebugProfile.pauseErrorTypes),
    [busy, setBusy] = useState(false),
    [workStatus, setWorkStatus] = useState(""),
    [zoom, setZoom] = useState(1),
    [validation, setValidation] = useState<{ projectId: string; taskId?: string; title: string; issues: ValidationIssue[]; open: boolean } | null>(null),
    [sampleWarnings, setSampleWarnings] = useState<{ projectId: string; name: string; issues: ValidationIssue[]; open: boolean } | null>(null),
    [inputTarget, setInputTarget] = useState<(InputTargetRequest & { projectId: string; taskId: string; activityId: string }) | null>(null),
    [connectionDraft, setConnectionDraft] = useState<{ source: string; x: number; y: number; picking?: boolean } | null>(null),
    [selectionBox, setSelectionBox] = useState<{ startX: number; startY: number; x: number; y: number; pointerId: number; baseIds: string[] } | null>(null),
    [quickAddDrag, setQuickAddDrag] = useState<{ source: string; startClientX: number; startClientY: number; x: number; y: number; pointerId: number } | null>(null),
    [edgeRewire, setEdgeRewire] = useState<{ edgeId: string; endpoint: "source" | "target"; fixedId: string; x: number; y: number } | null>(null),
    [groupEditor, setGroupEditor] = useState<string | "new" | null>(null),
    [newGroup, setNewGroup] = useState<{ draft: GroupDefinition; children: string[] } | null>(null),
    [openTaskIds, setOpenTaskIds] = useState<string[]>([initialProject.active_task_id]),
    [taskTabMenu, setTaskTabMenu] = useState<{ taskId: string; x: number; y: number } | null>(null);
  const [developerTool, setDeveloperToolSession] = useState<{ tool: DeveloperTool; example?: ToolSample } | null>(null);
  const setDeveloperTool = (tool: DeveloperTool) => setDeveloperToolSession({ tool });
  const openToolExample = (example: ToolSample) => setDeveloperToolSession({ tool: example.tool, example });
  const closeDeveloperTool = () => setDeveloperToolSession(null);
  const breakpointRules = useMemo(() => breakpointProfile?.projectId === project.id ? breakpointProfile.rules : [], [breakpointProfile, project.id]);
  // Breakpoints, watches and pause settings persist per project for this user.
  useEffect(() => {
    if (breakpointProfile?.projectId === project.id) return;
    const saved = loadDebugProfile(project.id);
    setBreakpointProfile({ projectId: project.id, rules: liveRules(saved.rules, project.tasks) });
    setDebugWatches(saved.watches); setPauseOnDebugError(saved.pauseOnError); setDebugErrorTypes(saved.pauseErrorTypes);
  }, [project.id]);
  useEffect(() => {
    if (breakpointProfile?.projectId !== project.id) return;
    saveDebugProfile(project.id, { rules: breakpointProfile.rules, watches: debugWatches, pauseOnError: pauseOnDebugError, pauseErrorTypes: debugErrorTypes });
  }, [breakpointProfile, project.id, debugWatches, pauseOnDebugError, debugErrorTypes]);
  const [executionPanelOpen, setExecutionPanelOpen] = useState(false);
  const [taskVariablesFor, setTaskVariablesFor] = useState<string | null>(null);
  const [trackedFieldsFor, setTrackedFieldsFor] = useState<string | null>(null);
  const [launchingExecutionMode, setLaunchingExecutionMode] = useState<"run" | "debug">("run");
  const [autoExecutionPanel, setAutoExecutionPanel] = useState(false);
  const [keepExecutionPanelOpen, setKeepExecutionPanelOpen] = useState(false);
  const executionAttempt = useRef(0);
  const [executionBatch, setExecutionBatch] = useState<ExecutionBatch | null>(null);
  const [batchTaskId, setBatchTaskId] = useState("");
  const selectedBatchTask = useRef("");
  const batchStartRequest = useRef<Promise<Response> | null>(null);
  const debugActionRevision = useRef(0);
  const keyboardDebugAction = useRef<string | null>(null);
  const [analyticsOpen, setAnalyticsOpen] = useState(false);
  const [mypyUnitOpen, setMypyUnitOpen] = useState(!!entry?.mypyUnitSuite);
  const [mypyUnitDraft, setMypyUnitDraft] = useState<MypyUnitDraft>();
  const [mypyUnitSuite, setMypyUnitSuite] = useState<string>();
  // Last Studio Run/Debug launch input, offered by MYPYUnit "Record & generate" (JSON objects only).
  const lastStudioRun = useRef<{taskId: string; input: unknown; taskProperties?: Record<string, unknown>}>(undefined);
  const rememberStudioRun = (taskId: string, launch?: LaunchOptions) => {
    const input = launch?.input;
    lastStudioRun.current = {taskId, input: input && typeof input === "object" && !Array.isArray(input) ? input : {}, taskProperties: launch?.taskProperties};
  };
  const [historyProject, setHistoryProject] = useState<string>();
  const [projectSearch, setProjectSearch] = useState<{ target?: ResourceTarget; mode?: "names" | "content" | "replace" | "unused" } | null>(null);
  const [versionsOpen, setVersionsOpen] = useState(false);
  const [snippetsOpen, setSnippetsOpen] = useState(false);
  const [curlOpen, setCurlOpen] = useState(false);
  const [overviewOpen, setOverviewOpen] = useState(() => localStorage.getItem("mina-task-overview") === "on");
  const showOverview = (shown: boolean) => { setOverviewOpen(shown); localStorage.setItem("mina-task-overview", shown ? "on" : "off"); };
  const [commandsOpen, setCommandsOpen] = useState(false);
  const [createName, setCreateName] = useState<"project" | "environment" | null>(null);
  const quickAddDragged = useRef(false);
  // Every open project keeps its canvas in the page. A shared arrowhead id would resolve to
  // the first project's hidden canvas, which leaves the visible connections without arrows.
  const canvasId = useId().replace(/\W/g, "");
  const launchInputs = useRef(new Map<string, SavedLaunchInputs>());
  const [closedTaskIds, setClosedTaskIds] = useState<string[]>([]);
  const propertySearchKey = useRef<string | undefined>(undefined);
  const [monitorMode, setMonitorMode] = useState<"normal" | "expanded" | "fullscreen">("normal");
  // Bumped to re-render after undo/redo history changes (the value itself is unused).
  const [, setHistoryVersion] = useState(0);
  const [history] = useState(() => new ProjectHistory<Project>(initialProject));
  const historyTimer = useRef<number | null>(null);
  const observedProject = useRef(project);
  const latestProject = useRef(project);
  latestProject.current = project;
  const [autosave] = useState(() => new DelayedWrite());
  // Autosave failures stay visible in the status bar until a write succeeds.
  const [autosaveError, setAutosaveError] = useState("");
  const [writer] = useState(() => new ProjectWriter<Response>(putProjectRequest, entry?.saved
    ? { id: initialProject.id, body: JSON.stringify(initialProject) } : null));
  const savedProjectSnapshot = useRef(entry && !entry.saved ? "" : JSON.stringify(initialProject));
  const savedContent = useRef({ snapshot: "", content: "" });
  const differsFromSaved = (current: Project) => {
    const snapshot = savedProjectSnapshot.current;
    if (!snapshot) return true;
    if (savedContent.current.snapshot !== snapshot) savedContent.current = { snapshot, content: projectContent(JSON.parse(snapshot)) };
    return projectContent(current) !== savedContent.current.content;
  };
  // Before the first save, a task counts as changed once it differs from how the project was opened.
  const openedTasks = useRef(initialProject.tasks);
  const [changedTasksOf] = useState(() => trackTaskChanges<Task>());
  const activityRenames = useRef<{ snapshot: string; log: ActivityRename[] }>({ snapshot: "", log: [] });
  const [studioChoice, setStudioChoice] = useState<StudioChoice | null>(null);
  const askChoice = (title: string, message: string, actions: StudioChoice["actions"]) =>
    new Promise<string>(resolve => setStudioChoice({ title, message, actions, resolve }));
  const studioChoiceDialog = studioChoice && <StudioChoiceDialog choice={studioChoice}
    onChoose={id => { setStudioChoice(null); studioChoice.resolve(id); }}/>;
  /** Replaces the local project with the stored revision (unsaved local changes are discarded). */
  const reloadStoredProject = async (id: string) => {
    const response = await fetch(`/api/projects/${encodeURIComponent(id)}`, { cache: "no-store" });
    const stored = await response.json().catch(() => null);
    if (!response.ok || !stored) throw new Error(typeof stored?.detail === "string" ? stored.detail : `Could not reload project ${id}.`);
    rememberProjectRevision(id, response);
    const normalized = normalizeProject(stored), snapshot = JSON.stringify(normalized);
    savedProjectSnapshot.current = snapshot;
    writer.stored = { id: normalized.id, body: snapshot };
    setAutosaveError("");
    setProject(normalized);
    setLogs([{ level: "INFO", message: `Reloaded ${normalized.name} from the stored revision. Local unsaved changes were discarded.` }]);
  };
  /**
   * Explicit (user-requested) project write. When the stored project changed
   * elsewhere, the user chooses to reload it or overwrite it.
   */
  const putProjectExplicit = async (id: string, body: string, options: { serialized?: boolean; allowReload?: boolean } = {}) => {
    const { serialized = true, allowReload = true } = options;
    const send = (revision?: string) => serialized ? writer.write(id, body, { revision }) : putProjectRequest(id, body, { revision });
    const response = await send();
    const currentRevision = await projectRevisionConflict(response);
    if (currentRevision === null) return response;
    const choice = await askChoice("Project changed elsewhere",
      `Project ${id} was saved by another window, user or process after Studio loaded it (stored revision ${currentRevision || "unknown"}).\n\n` +
      (allowReload ? "Reload discards your local changes and opens the stored version. " : "") +
      "Overwrite replaces the stored version with this one.",
      [...(allowReload ? [{ id: "reload", label: "Reload" }] : []), { id: "overwrite", label: "Overwrite", primary: true }]);
    if (choice === "overwrite") return send(currentRevision || undefined);
    if (choice === "reload") { await reloadStoredProject(id); throw cancelledOperation("Project reloaded from storage."); }
    throw cancelledOperation("Project save cancelled.");
  };
  /** Reserves a project for this window. False, after telling the user who has it, while it is open elsewhere. */
  const reserveProject = async (id: string, name: string, locked?: LockedProject): Promise<boolean> => {
    if (!locked) {
      try { await openProjectLock(id); return true; }
      catch (error) { if (!(error instanceof ProjectLockedError)) throw error; locked = error.locked; }
    }
    const choice = await askChoice(`${name} is already open`, locked.message,
      locked.ownWindow ? [{ id: "take", label: "Open it here instead", primary: true }] : []);
    if (choice === "take") { await openProjectLock(id, true); return true; }
    setLogs([{ level: "WARN", message: `${name} was not opened. ${locked.message}` }]);
    return false;
  };
  const canvas = useRef<HTMLDivElement>(null),
    bwDataFormatInput = useRef<HTMLInputElement>(null),
    bwDataFormatPackage = useRef(DEFAULT_PACKAGE),
    schemaImportMode = useRef<"auto" | "sample" | "schema">("auto"),
    drag = useRef<any>(null),
    projectSaveLocation = useRef<ProjectSaveLocation | null>(entry?.location ?? null);
  const [dragPreview, setDragPreview] = useState<{ projectId: string; taskId: string; positions: Record<string, Node['position']> } | null>(null);
  const [libraryDialogMode, setLibraryDialogMode] = useState<LibraryDialogMode | null>(null);
  const [eventContractsOpen, setEventContractsOpen] = useState(false);
  const [libraryAlias, setLibraryAlias] = useState("");
  const [libraryRelease, setLibraryRelease] = useState("");
  const openLibraries = (mode: LibraryDialogMode, alias = "", release = "") => {
    setLibraryAlias(alias);
    setLibraryRelease(release);
    setMenu(null);
    setLibraryDialogMode(mode);
  };
  const task =
      project.tasks.find((t) => t.id === project.active_task_id) ||
      project.tasks[0],
    editorOpen = openTaskIds.includes(project.active_task_id),
    nodes = useMemo(() => dragPreview?.projectId === project.id && dragPreview.taskId === task.id
      ? task.activities.map(item => dragPreview.positions[item.id] ? {...item, position:dragPreview.positions[item.id]} : item)
      : task.activities, [dragPreview, project.id, task.id, task.activities]),
    edges = task.transitions,
    node = task.activities.find((n) => n.id === selected),
    edge = edges.find((e) => e.id === selectedEdge),
    resource = project.resources.find((r) => r.id === selectedResource),
    byId = useMemo(
      () => Object.fromEntries(nodes.map((n) => [n.id, n])),
      [nodes],
    );
  const taskBreakpoints = useMemo(() => {
    const byActivity = new Map<string, DebugBreakpointRule[]>();
    for (const rule of breakpointRules) {
      if (rule.task_id !== task.id) continue;
      const list = byActivity.get(rule.activity_id);
      if (list) list.push(rule);
      else byActivity.set(rule.activity_id, [rule]);
    }
    return byActivity;
  }, [breakpointRules, task.id]);
  const pendingCanvasView = useRef<{ surface: HTMLDivElement; center: CanvasPoint } | null>(null);
  // Studio frames the task until the user scrolls or zooms; after that only a
  // resize that would leave no activity in sight moves the canvas.
  const canvasAutoFocus = useRef(true), canvasScrolledTo = useRef({ left: 0, top: 0 }), preferredCanvasZoom = useRef(1);
  const scrollCanvasTo = (surface: HTMLDivElement, center: CanvasPoint) => {
    surface.scrollTo(centeredCanvasScroll(center, { width: surface.clientWidth, height: surface.clientHeight }, zoom));
    canvasScrolledTo.current = { left: surface.scrollLeft, top: surface.scrollTop };
  };
  const setCanvasView = (surface: HTMLDivElement, nextZoom: number, center: CanvasPoint) => {
    if (nextZoom === zoom) {
      scrollCanvasTo(surface, center);
    } else {
      pendingCanvasView.current = { surface, center };
      setZoom(nextZoom);
    }
  };
  React.useLayoutEffect(() => {
    const view = pendingCanvasView.current;
    pendingCanvasView.current = null;
    if (!view || view.surface !== canvas.current) return;
    scrollCanvasTo(view.surface, view.center);
  }, [zoom]);
  const zoomCanvas = (nextZoom: number) => {
    const surface = canvas.current;
    if (!surface) return;
    canvasAutoFocus.current = false;
    preferredCanvasZoom.current = nextZoom;
    setCanvasView(surface, nextZoom, {
      x: (surface.scrollLeft + surface.clientWidth / 2) / zoom,
      y: (surface.scrollTop + surface.clientHeight / 2) / zoom,
    });
  };
  // Ctrl and the mouse wheel zoom around the pointer. React listens passively, so the page would zoom as well.
  const wheelZoom = useLatestCallback((event: WheelEvent) => {
    const surface = canvas.current;
    if (!surface || !(event.ctrlKey || event.metaKey)) return;
    event.preventDefault();
    const box = surface.getBoundingClientRect();
    const view = wheelZoomView(event, { x: event.clientX - box.left, y: event.clientY - box.top }, { left: surface.scrollLeft, top: surface.scrollTop, width: surface.clientWidth, height: surface.clientHeight }, zoom);
    if (view.zoom === zoom) return;
    canvasAutoFocus.current = false;
    preferredCanvasZoom.current = view.zoom;
    setCanvasView(surface, view.zoom, view.center);
  });
  useEffect(() => {
    const surface = canvas.current;
    surface?.addEventListener("wheel", wheelZoom, { passive: false });
    return () => surface?.removeEventListener("wheel", wheelZoom);
  }, [editorOpen, wheelZoom]);
  const canvasBounds = (surface: HTMLDivElement, selector: string) => {
    const content = surface.querySelector(".canvas-content");
    if (!content) return [];
    const origin = content.getBoundingClientRect();
    return Array.from(content.querySelectorAll(selector), element => {
      const rect = element.getBoundingClientRect();
      return {
        left: (rect.left - origin.left) / zoom, top: (rect.top - origin.top) / zoom,
        right: (rect.right - origin.left) / zoom, bottom: (rect.bottom - origin.top) / zoom,
      };
    });
  };
  const wholeTaskSelector = ".node, .node strong, .execution-group, .edge-line, .edge-label, .canvas-note";
  const fitCanvas = (selectionOnly: boolean) => {
    const surface = canvas.current;
    if (!surface) return;
    const bounds = canvasBounds(surface, selectionOnly
      ? ".node.selected, .node.selected strong, .transition-edge.selected .edge-line, .transition-edge.selected .edge-label"
      : wholeTaskSelector);
    const view = fitCanvasView(bounds, { width: surface.clientWidth, height: surface.clientHeight }, 1);
    if (!view) return;
    canvasAutoFocus.current = false;
    setCanvasView(surface, view.zoom, view.center);
  };
  const focusTask = () => {
    const surface = canvas.current;
    const view = surface && focusCanvasView(canvasBounds(surface, wholeTaskSelector),
      { width: surface.clientWidth, height: surface.clientHeight }, preferredCanvasZoom.current);
    if (view) setCanvasView(surface, view.zoom, view.center);
  };
  const activityInView = (surface: HTMLDivElement, icon: Element) => {
    const area = surface.getBoundingClientRect(), box = icon.getBoundingClientRect();
    return box.left >= area.left && box.top >= area.top
      && box.right <= area.left + surface.clientWidth && box.bottom <= area.top + surface.clientHeight;
  };
  const canvasResized = useRef(() => {});
  canvasResized.current = () => {
    const surface = canvas.current;
    if (!surface || drag.current) return;
    if (!canvasAutoFocus.current && [...surface.querySelectorAll(".node-icon")].some(icon => activityInView(surface, icon))) return;
    focusTask();
  };
  React.useLayoutEffect(() => {
    const surface = canvas.current;
    if (!surface) return;
    canvasAutoFocus.current = true;
    focusTask();
    const observer = new ResizeObserver(() => flushSync(() => canvasResized.current()));
    observer.observe(surface);
    return () => observer.disconnect();
  }, [project.id, task.id, editorOpen]);
  // An activity opened from the explorer, search or a check can sit outside the visible area.
  React.useEffect(() => {
    const surface = canvas.current, node = surface?.querySelector(`.node[data-node-id="${CSS.escape(selected || "")}"]`);
    const icon = node?.querySelector(".node-icon");
    if (!surface || !icon || drag.current || !surface.clientHeight || activityInView(surface, icon)) return;
    const [box] = canvasBounds(surface, `.node[data-node-id="${CSS.escape(selected)}"]`);
    setCanvasView(surface, zoom, { x: (box.left + box.right) / 2, y: (box.top + box.bottom) / 2 });
  }, [selected, task.id]);
  const arrangeCurrentTask = async () => {
    const taskId = task.id;
    const { arrangeTask } = await import("./taskLayout");
    mutateTask(current => {
      if (current.id !== taskId) return current;
      const layout = arrangeTask(current.activities, current.transitions, current.groups);
      return { ...current,
        activities: current.activities.map(item => ({ ...item, position: layout.activities[item.id] ?? item.position })),
        ...(current.groups ? { groups: current.groups.map(item => ({ ...item, position: layout.groups[item.id] ?? item.position })) } : {}) };
    });
    requestAnimationFrame(() => requestAnimationFrame(() => fitCanvas(false)));
  };
  const downloadDesignDocument = async () => {
    try {
      const { designDocument } = await import("./designDocument");
      const filename = `${project.name.replace(/[^A-Za-z0-9._-]+/g, "-") || "project"}-design.html`;
      browserDownload(new Blob([designDocument(project)], { type: "text/html" }), filename);
      setLogs([{ level: "INFO", message: `Created ${filename}. Open it in a browser to read or print it.` }]);
    } catch (failure) {
      setLogs([{ level: "ERROR", message: failure instanceof Error ? failure.message : "Could not create the design document." }]);
    }
  };
  const downloadTaskPicture = async () => {
    try {
      const { taskPicture } = await import("./taskPicture");
      const filename = `${task.name.replace(/[^A-Za-z0-9._-]+/g, "-") || "task"}.png`;
      browserDownload(await taskPicture({ name: task.name, activities: nodes.map(item => ({ ...item, icon: activityIconUrl(activityIconAsset(item, canvasDefinitions)) })),
        transitions: edges.map((item, index) => ({ ...item, lane: wireLanes[index] })),
        loops: (task.groups || []).map(item => ({ name: item.name, kind: groupCatalog[item.type].label, ...groupBounds[item.id] })), notes: task.notes }), filename);
      setLogs([{ level: "INFO", message: `Created ${filename}, a picture of this task for a document or ticket.` }]);
    } catch (failure) {
      setLogs([{ level: "ERROR", message: failure instanceof Error && failure.message ? failure.message : "Could not create the task picture." }]);
    }
  };
  const [environmentCompareOpen, setEnvironmentCompareOpen] = useState(false);
  const [report, setReport] = useState("");
  const [callMapOpen, setCallMapOpen] = useState(false);
  const [functionReference, setFunctionReference] = useState(false);
  const [connectionTestOpen, setConnectionTestOpen] = useState<string | null>(null);
  const [attentionOpen, setAttentionOpen] = useState(false), [attentionLaunch, setAttentionLaunch] = useState<AttentionLaunch | null>(null);
  const canFitTask = !!(nodes.length || task.groups?.length || task.notes?.length);
  const canFitSelection = !!(selectedIds.length || edge);
  const entryMode = taskEntryMode(task);
  const groupLayout = useMemo(() => {
    const groups = task.groups || [];
    const byGroupId = new Map(groups.map(group => [group.id, group]));
    const layout = new Map(groups.map(group => [group.id, {depth:0, inner:0, members:new Set(group.member_activity_ids)}]));
    for (const group of groups) {
      const visited = new Set([group.id]);
      let parent = group.parent_group_id;
      while (parent && !visited.has(parent)) {
        const ancestor = byGroupId.get(parent);
        if (!ancestor) break;
        visited.add(parent);
        const levels = ++layout.get(group.id)!.depth;
        layout.get(parent)!.inner = Math.max(layout.get(parent)!.inner, levels);
        for (const member of group.member_activity_ids) layout.get(parent)!.members.add(member);
        parent = ancestor.parent_group_id;
      }
    }
    return layout;
  }, [task.groups]);
  const groupBounds = useMemo(() => loopFrames(task.groups || [], groupLayout, byId), [task.groups, groupLayout, byId]);
  const dropLoops = useRef<(positions: Record<string, { x: number; y: number }>) => Record<string, string>>(() => ({}));
  dropLoops.current = positions => task.library_origin ? {} : loopsForDrop(task.groups || [], groupBounds, id => groupLayout.get(id)?.depth ?? 0,
    Object.entries(positions).flatMap(([id, position]) => byId[id] && canJoinLoop(byId[id].type, isEventActivity(byId[id])) ? [{ id, type: byId[id].type, position }] : []));
  const loopNamed = useRef<(id: string) => string>(id => id);
  loopNamed.current = id => task.groups?.find(item => item.id === id)?.name || id;
  const loopsUnderDrag = new Set(dragPreview && drag.current && !drag.current.loop ? Object.values(dropLoops.current(dragPreview.positions)) : []);
  const loopProblems = useMemo(() => new Map((task.groups || []).map(group => [group.id, [
    loopSetupProblem(group, !!group.config.resourceId || new Set(task.activities.filter(item => item.type === "jdbc" && groupLayout.get(group.id)!.members.has(item.id)).map(item => item.config.resourceId).filter(Boolean)).size === 1),
    ...loopWiringProblems(group, task.groups || [], groupLayout.get(group.id)!.members, task.transitions, task.activities)].filter(Boolean)])),
  [task.groups, task.transitions, task.activities, groupLayout]);
  const setProject = React.useCallback((update: React.SetStateAction<Project>) => {
    setProjectState(previous => {
      const next = typeof update === "function" ? update(previous) : update;
      const tasks = next.tasks === previous.tasks ? next.tasks : normalizeTaskKinds(next.tasks);
      const updated = tasks === next.tasks ? next : { ...next, tasks };
      const namesChanged = updated.name !== previous.name || updated.tasks !== previous.tasks ||
        updated.resources !== previous.resources || updated.schemas !== previous.schemas ||
        updated.custom_functions !== previous.custom_functions;
      return seedAddedProtocols(previous, namesChanged ? normalizeObjectNames(updated, previous) : updated);
    });
  }, []);
  const mutateTask = (fn: (t: Task) => Task) => {
    if (!editorOpen || task.library_origin) return;
    setProject((p) => ({
      ...p,
      tasks: p.tasks.map((t) => (t.id === p.active_task_id ? fn(t) : t)),
      process: undefined,
    }));
  };
  const canvasSize = { width: Math.max(1400, ...nodes.map(item => item.position.x + 260), ...(task.notes || []).map(note => note.x + note.width + 60)),
    height: Math.max(750, ...nodes.map(item => item.position.y + 150), ...(task.notes || []).map(note => note.y + note.height + 60)) };
  const [newNote, setNewNote] = useState("");
  const noteFocused = React.useCallback(() => setNewNote(""), []);
  /** Puts an empty note at a point of the canvas, or at a free place near the middle of what is visible. */
  const addCanvasNote = (place?: { x: number; y: number }) => {
    if (notesFull(task)) { setLogs([{ level: "WARN", message: `${task.name} already has as many notes as a task can hold.` }]); return; }
    const surface = canvas.current, id = `note-${newStudioId()}`;
    const point = place ?? { x: surface ? (surface.scrollLeft + surface.clientWidth / 2) / zoom - 100 : 80, y: surface ? (surface.scrollTop + surface.clientHeight / 2) / zoom - 55 : 80 };
    mutateTask(current => addNote(current, id, place ?? freeNotePlace(current, point)));
    setNewNote(id);
  };
  /** Renames an activity and everything that names it. False when the user cancelled. */
  const renameActivity = async (id: string, name: string): Promise<boolean> => {
    if (!editorOpen || task.library_origin) return false;
    const plan = planActivityRename(project, task.id, id, name), to = activityReferenceName(name);
    if (!plan) return false;
    const count = plan.changes.length;
    if ((count || plan.review.length) && !await askToDelete({
      title: `Rename “${id}” to “${to}”?`, message: "Undo (Ctrl+Z) restores the previous name everywhere.",
      references: plan.changes, summary: count ? `Used in ${count} place${count === 1 ? "" : "s"}. Studio updates ${count === 1 ? "it" : "all of them"} to the new name.` : "Studio found no reference it can update.",
      review: plan.review, confirmLabel: "Rename and update", harmless: true, onOpen: openDeleteReference,
    })) return false;
    logActivityRename(id, to);
    setProject(current => planActivityRename(current, task.id, id, name)?.project ?? current);
    setSelected(current => current === id ? to : current);
    setSelectedIds(ids => ids.map(item => item === id ? to : item));
    if (count || plan.review.length) setLogs([{ level: plan.review.length ? "WARN" : "INFO", message: `Renamed ${id} to ${to}${count ? ` and updated ${count} reference${count === 1 ? "" : "s"}` : ""}.${
      plan.review.length ? ` Check by hand: ${plan.review.map(row => row.name).join(", ")}.` : ""}` }]);
    return true;
  };
  // A used variable that was renamed takes its references with it. Returns why it could not be saved.
  const saveTaskVariables = async (taskId: string, variables: TaskVariable[], originals: (string | undefined)[]) => {
    const { planTaskVariablesSave } = await import("./studioRefactor");
    const plan = planTaskVariablesSave(project, taskId, variables, originals);
    if (!plan.project) return plan.error;
    setProject(current => planTaskVariablesSave(current, taskId, variables, originals).project ?? current);
    setTaskVariablesFor(null);
    if (plan.renamed.length) setLogs([{ level: "INFO", message: `Renamed ${plan.renamed.map(([from, to]) => `${from} to ${to}`).join(", ")} and updated the references. Undo (Ctrl+Z) restores them.` }]);
    return "";
  };
  const taskVariableOwners = project.tasks.filter(item => !item.library_origin);
  const taskVariableOwner = taskVariableOwners.find(item => item.id === taskVariablesFor);
  const [variableFocus, setVariableFocus] = useState("");
  const openTaskVariables = (taskId = task.id, name = "") => {
    setVariableFocus(name);
    const owner = taskVariableOwners.find(item => item.id === taskId) ?? taskVariableOwners[0];
    if (!owner) return;
    setOpen(current => ({...current, Resources: true, TaskVariables: true}));
    setTaskVariablesFor(owner.id);
  };
  const [lookupOpen,setLookupOpen] = useState<string | null>(null);
  const lookups = useMemo(()=>resolvedTables(project.lookup_tables,
    project.active_environment, node?.config?.lookupTables),
    [project.lookup_tables,project.active_environment,node?.config?.lookupTables]);
  const [sharedVariablesOpen, setSharedVariablesOpen] = useState<string | null>(null);
  const upsertSapIdocSchema = (idoc: any) => {
    if (!idoc?.schema || !idoc?.idocType) return "";
    const suffix = [idoc.extensionType, idoc.release].filter(Boolean).join("-");
    const key = String(idoc.idocType).replace(/[^A-Za-z0-9_.-]+/g, "_");
    const schemaId = `sap-idoc-${key}${suffix ? `-${String(suffix).replace(/[^A-Za-z0-9_.-]+/g, "_")}` : ""}`;
    const schemaName = `${key}${suffix ? `-${String(suffix).replace(/[^A-Za-z0-9_.-]+/g, "_")}` : ""}.xsd`;
    setProject((current) => {
      const existing = current.schemas.find((schema) => schema.id === schemaId || schema.name === schemaName);
      const schema = { id: existing?.id || schemaId, name: schemaName, content: String(idoc.schema) };
      return { ...current, schemas: [...current.schemas.filter((item) => item.id !== schema.id && item.name !== schema.name), schema] };
    });
    return schemaId;
  };
  const createGroup = () => addGroup("scope", undefined, true);
  const closed = !entry;
  const { theme, setTheme, animatedThemes, setAnimatedThemes, screenFont, setScreenFont, configFont, setConfigFont } = appearance;
  const projectSnapshot = useMemo(() => JSON.stringify(project), [project]);
  const projectDirty = projectSnapshot !== savedProjectSnapshot.current && differsFromSaved(project);
  const changedTaskIds = changedTasksOf(project.tasks, savedProjectSnapshot.current || openedTasks.current);
  const taskChangeDot = (id: string) => changedTaskIds.has(id) && <span className="workspace-dirty" role="img" aria-label="Unsaved changes" title="Unsaved changes">●</span>;
  const wireLanes = useMemo(() => transitionLanes(edges), [edges]);
  const selectedWireIndex = edges.findIndex(item => item.id === selectedEdge), wireEdge = edges[selectedWireIndex];
  const selectedWire = wireEdge && byId[wireEdge.source] && byId[wireEdge.target]
    ? { edge: wireEdge, wire: activityWireGeometry(byId[wireEdge.source], byId[wireEdge.target], wireLanes[selectedWireIndex]) } : undefined;
  const [activeTab, setActiveTab] = useState<
      "configuration" | "input" | "map_test" | "output" | "advanced" | "errors" | "documentation"
    >("configuration"),
    [propertyEditor, setPropertyEditor] = useState<string | null>(null),
    [renameOpen, setRenameOpen] = useState(false),
    [renameExplorerItem, setRenameExplorerItem] = useState<{type:"task"|"resource"|"schema"|"property";id:string} | null>(null),
    [sampleGalleryOpen, setSampleGalleryOpen] = useState(false),
    [helpDialog, setHelpDialog] = useState<"about" | "shortcuts" | "diagnostics" | "transports" | null>(null),
    [treeHeight, setTreeHeight] = useState(305),
    [configHeight, setConfigHeight] = useState(285),
    // The canvas gets the whole height while the settings panel is hidden.
    [configHidden, setConfigHidden] = useState(false),
    // Remembered on this computer. The debug ribbon always shows while debugging.
    [ribbonHidden, setRibbonHidden] = useState(() => localStorage.getItem("mina-ribbon-hidden") === "1"),
    [explorerWidth, setExplorerWidth] = useState(Number(localStorage.getItem("mina-explorer-width")) || 245),
    [paletteOpen, setPaletteOpen] = useState(true);
  // Leaving the project tab writes a waiting change at once. Must come before the effect that cancels it.
  useEffect(() => () => autosave.flush(), [autosave]);
  useEffect(() => {
    if (closed) return;
    autosave.cancel();
    if (writer.upToDate(project.id, projectSnapshot)) return;
    // Project updates replace state; retain this immutable version until the debounce fires.
    const snapshot = project;
    autosave.schedule(() => {
      void writer.write(snapshot.id, projectSnapshot, { autosave: true }).then(async response => {
        if (response.ok) { setAutosaveError(""); return; }
        // Never overwrite a revision saved elsewhere in the background.
        if (await projectRevisionConflict(response) !== null) {
          setAutosaveError("The project was changed elsewhere. Retry to reload or overwrite it");
          return;
        }
        if (response.status === 423) window.dispatchEvent(new Event("mina-project-locked"));
        setAutosaveError(errorText(await response.json().catch(() => null), `The runtime returned HTTP ${response.status}.`));
      }).catch(error => {
        console.warn("MINA autosave failed", error);
        setAutosaveError(error?.message || String(error));
      });
    });
    return () => autosave.cancel();
  }, [project, projectSnapshot, closed]);
  // The calling task supplies a Sub Task's input, so Start has nothing to map.
  const hideActivityInput = node?.type === "start" || node?.type === "basic" && node.config?.operation === "get_shared_variable";
  const visibleActivityTab = hideActivityInput && activeTab === "input" ? "configuration" : activeTab;
  const split = useRef<{ y: number; height: number } | null>(null),
    configSplit = useRef<{ y: number; height: number } | null>(null),
    explorerSplit = useRef<{ x: number; width: number } | null>(null),
    canvasSelectionPointer = useRef<number | null>(null);

  // Canvas pointer capture and pane resize state must never leak into form
  // editing. Electron/Chromium can miss a component-level pointerup when the
  // pointer leaves the window; on the next editor click, synchronously clear
  // every transient gesture and explicitly restore focus to the control.
  useEffect(() => {
    const clearTransientGestures = () => {
      const activeDrag = drag.current;
      const captureTarget = activeDrag?.captureTarget as HTMLElement | undefined;
      const pointerId = activeDrag?.pointerId as number | undefined;
      try {
        if (captureTarget && pointerId != null && captureTarget.hasPointerCapture?.(pointerId)) {
          captureTarget.releasePointerCapture(pointerId);
        }
      } catch { /* A lost Electron window may have released it already. */ }
      const selectionPointerId = canvasSelectionPointer.current;
      try {
        if (canvas.current && selectionPointerId != null && canvas.current.hasPointerCapture(selectionPointerId)) {
          canvas.current.releasePointerCapture(selectionPointerId);
        }
      } catch { /* Pointer capture is best-effort recovery. */ }
      drag.current = null;
      split.current = null;
      configSplit.current = null;
      explorerSplit.current = null;
      canvasSelectionPointer.current = null;
      setSelectionBox(null);
      setConnectionDraft(null);
      setQuickAddDrag(null);
      setEdgeRewire(null);
    };
    const protectEditor = (event: Event) => {
      const control = editableControlFromEvent(event);
      if (!control) return;
      clearTransientGestures();
      if (event.type === "pointerdown") {
        window.setTimeout(() => {
          if (document.contains(control) && document.activeElement !== control) control.focus({ preventScroll: true });
        }, 0);
      }
    };
    const leaveWindow = () => clearTransientGestures();
    document.addEventListener("pointerdown", protectEditor, true);
    document.addEventListener("focusin", protectEditor, true);
    window.addEventListener("blur", leaveWindow);
    return () => {
      document.removeEventListener("pointerdown", protectEditor, true);
      document.removeEventListener("focusin", protectEditor, true);
      window.removeEventListener("blur", leaveWindow);
    };
  }, []);
  const commitPendingHistory = () => {
    if (historyTimer.current !== null) window.clearTimeout(historyTimer.current);
    historyTimer.current = null;
    if (!history.pendingBase) return;
    history.commit(latestProject.current);
    setHistoryVersion((value) => value + 1);
  };
  const restoreHistorySelection = (snapshot: Project) => {
    const restoredTask = snapshot.tasks.find((item) => item.id === snapshot.active_task_id) || snapshot.tasks[0];
    setSelected((id) => { const next = restoredTask?.activities.some((item) => item.id === id) ? id : restoredTask?.activities[0]?.id || ""; setSelectedIds(next ? [next] : []); return next; });
    setSelectedEdge((id) => id && restoredTask?.transitions.some((item) => item.id === id) ? id : null);
    setSelectedResource((id) => id && snapshot.resources.some((item) => item.id === id) ? id : null);
  };
  const showRestored = (restored: Project) => {
    setProjectState(restored); restoreHistorySelection(restored);
    setOpenTaskIds(current => taskTabsAfterRestore(current, latestProject.current.tasks, restored));
    setHistoryVersion((value) => value + 1);
  };
  const undoStudio = () => {
    commitPendingHistory();
    const previous = history.undo(), left = history.past.length;
    if (!previous) { setLogs([{ level: "INFO", message: "Nothing left to undo." }]); return; }
    showRestored(previous);
    setLogs([{ level: "INFO", message: `Undo complete · ${left} earlier change${left === 1 ? "" : "s"} available.` }]);
  };
  const redoStudio = () => {
    commitPendingHistory();
    const next = history.redo(), left = history.future.length;
    if (!next) { setLogs([{ level: "INFO", message: "Nothing left to redo." }]); return; }
    showRestored(next);
    setLogs([{ level: "INFO", message: `Redo complete · ${left} later change${left === 1 ? "" : "s"} available.` }]);
  };
  useEffect(() => {
    const previous = observedProject.current;
    observedProject.current = project;
    if (previous.id === project.id) setBreakpointProfile(profile => {
      if (profile?.projectId !== project.id) return profile;
      const rules = followRenamedActivities(profile.rules, previous.tasks, project.tasks);
      return rules === profile.rules ? profile : { ...profile, rules };
    });
    if (isTaskSelectionChange(previous, project)) {
      history.current = { ...history.current, active_task_id: project.active_task_id };
      return;
    }
    if (!history.observe(project)) return;
    if (historyTimer.current !== null) window.clearTimeout(historyTimer.current);
    historyTimer.current = window.setTimeout(commitPendingHistory, 220);
  }, [project]);
  useEffect(() => () => { if (historyTimer.current !== null) window.clearTimeout(historyTimer.current); }, []);
  // Listeners stay registered once and always call the latest undo/redo.
  const keyboardHistory = useLatestCallback((event: KeyboardEvent) => {
    if (!(event.ctrlKey || event.metaKey)) return;
    if (eventBelongsToEditableControl(event) || visibleStudioElement(".viewport-modal-layer")) return;
    const key = event.key.toLowerCase();
    if (key === "z" && !event.shiftKey) { event.preventDefault(); undoStudio(); }
    else if (key === "y" || (key === "z" && event.shiftKey)) { event.preventDefault(); redoStudio(); }
  });
  useEffect(() => {
    window.addEventListener("keydown", keyboardHistory);
    return () => window.removeEventListener("keydown", keyboardHistory);
  }, [keyboardHistory]);
  useEffect(() => localStorage.setItem("mina-explorer-width", String(explorerWidth)), [explorerWidth]);
  // Re-run only when a task gains or loses its terminal activity, not on every edit.
  const terminalTaskKey = project.tasks.map((item) => `${item.id}:${item.activities.some(isTaskTerminal)}`).join("|");
  useEffect(() => {
    const missingEnd = latestProject.current.tasks.some(lacksTaskEnd);
    if (missingEnd) setProject((current) => ({ ...current, tasks: current.tasks.map(ensureTaskEnd), process: undefined }));
  }, [project.id, terminalTaskKey, setProject]);
  const taskIdsKey = project.tasks.map((item) => item.id).join("|");
  useEffect(() => {
    const available = new Set(latestProject.current.tasks.map((item) => item.id));
    setOpenTaskIds(current => current.filter(id => available.has(id)));
    setClosedTaskIds(current => current.filter(id => available.has(id)));
  }, [project.id, project.active_task_id, taskIdsKey]);
  const finishedDebug = ["completed", "failed", "stopped"].includes(debugState?.status);
  // Outputs can be large. The runtime answers 204 while the state that was shown last is still current.
  const shownState = useRef<{key: string; token?: string; attempt?: number}>({key:""});
  const knownState = (key: string) => shownState.current.key === key && shownState.current.attempt === executionAttempt.current && shownState.current.token ? encodeURIComponent(shownState.current.token) : "";
  const batchId = executionBatch?.id;
  const batchActive = executionBatch?.active;
  // A browser refresh does not stop the runtime: show what this project still runs, with its endpoints and Stop.
  useEffect(() => {
    const controller = new AbortController(), attempt = executionAttempt.current;
    shownState.current = {key:""};
    void fetch(`/api/projects/${encodeURIComponent(project.id)}/active-execution`, {signal:controller.signal})
      .then(response => response.ok ? response.json() : null).then(found => {
        if (!found || controller.signal.aborted || attempt !== executionAttempt.current) return;
        if (found.batch) {
          const shown = found.batch.tasks.find((item: {status: string}) => !["completed", "failed", "stopped"].includes(item.status)) || found.batch.tasks[0];
          selectedBatchTask.current = shown.taskId; setBatchTaskId(shown.taskId);
          setExecutionBatch(found.batch); setEndpoints(found.batch.endpoints || []);
        } else if (found.debug || found.run) {
          const state = found.debug || found.run;
          if (found.debug) { setDebugState(state); setDebugReview({projectId:project.id, sessionId:state.sessionId}); } else setRuntimeState(state);
          setLogs(state.logs || []); setEndpoints(state.endpoints || []); setExecutionOutputs(state.activityOutputs || {});
        }
        if (found.environment) setExecutionEnvironment(found.environment);
      }).catch(() => { /* Nothing to restore when the runtime does not answer. */ });
    return () => controller.abort();
  }, [project.id]);
  useEffect(() => {
    if (!batchId || !batchTaskId) return;
    const controller = new AbortController();
    let pending = false;
    const refresh = async () => {
      if (pending) return;
      pending = true;
      const attempt = executionAttempt.current;
      const revision = debugActionRevision.current;
      try {
        const response = await fetch(`/api/projects/${encodeURIComponent(project.id)}/execution-batch/${batchId}?task_id=${encodeURIComponent(batchTaskId)}&known=${knownState(`${batchId}:${batchTaskId}`)}`, {signal:controller.signal});
        if (response.status === 204) return;
        const current = () => !controller.signal.aborted && attempt === executionAttempt.current &&
          revision === debugActionRevision.current && selectedBatchTask.current === batchTaskId;
        if (!current()) return;
        if (!response.ok) {
          if (response.status === 404) {
            setExecutionBatch(null); setDebugState(null); setRuntimeState(null); setEndpoints([]); setExecutionOutputs({});
            setLogs([{level:"WARN", kind:"runtime", message:"The runtime no longer has this execution batch."}]);
          }
          return;
        }
        const snapshot: ExecutionBatch = await response.json();
        if (!current()) return;
        const {view, endpoints: hosted, stateToken, ...summary} = snapshot;
        shownState.current = {key:`${batchId}:${batchTaskId}`, token:stateToken, attempt};
        setExecutionBatch(summary);
        setEndpoints(hosted || view?.endpoints || []);
        if (view) {
          setDebugState(view.sessionId ? view : null);
          if (view.sessionId) setDebugReview(current => current?.sessionId === view.sessionId ? current : {projectId:project.id, sessionId:view.sessionId});
          setRuntimeState(view); setLogs(view.logs || []);
          setExecutionOutputs(view.activityOutputs || {});
        }
      } catch { /* Retry the next refresh while the batch is active. */ }
      finally { pending = false; }
    };
    void refresh();
    const timer = batchActive ? window.setInterval(refresh, 750) : undefined;
    return () => { controller.abort(); window.clearInterval(timer); };
  }, [project.id, batchId, batchTaskId, batchActive]);
  useEffect(() => {
    if (busy && launchingExecutionMode === "debug" && !debugState?.sessionId) return;
    if (batchId || selectedBatchTask.current || finishedDebug || (!busy && !endpoints.length && !debugState?.sessionId)) return;
    const controller = new AbortController();
    let cancelled = false;
    let refreshing = false;
    const refreshRuntime = async () => {
      if (cancelled || refreshing) return;
      refreshing = true;
      const attempt = executionAttempt.current;
      const revision = debugActionRevision.current;
      try {
        const shownKey = debugState?.sessionId || `run:${project.id}`;
        const known = knownState(shownKey);
        const pause = `?known=${known}` + (debugState?.pauseToken ? `&known_pause=${encodeURIComponent(debugState.pauseToken)}` : "");
        const url = debugState?.sessionId ? `/api/debug/${debugState.sessionId}${pause}`
          : `/api/projects/${project.id}/runtime-state?detail=${busy ? "pending" : "live"}&known=${known}`;
        const response = await fetch(url, {signal: controller.signal});
        if (response.status === 204) return;
        if (cancelled || attempt !== executionAttempt.current || revision !== debugActionRevision.current) return;
        if (!response.ok) {
          // Uvicorn restarts clear in-memory debugger sessions. The browser
          // may still have the old session id and must not poll it forever.
          if (debugState?.sessionId && response.status === 404) {
            setExecutionPanelOpen(false); setAutoExecutionPanel(false); setMonitorMode("normal");
            setDebugState(null);
            setEndpoints([]);
            setExecutionOutputs({});
            setRuntimeState(null);
            setLogs((current) => [...current, { level: "WARN", message: "The previous debug session expired when the runtime restarted. Start Debug again to create a new session." }]);
          }
          return;
        }
        const state = await response.json();
        if (cancelled || attempt !== executionAttempt.current || revision !== debugActionRevision.current) return;
        if (!debugState?.sessionId && busy && !["running","listening"].includes(state.status)) return;
        shownState.current = {key:shownKey, token:busy ? undefined : state.stateToken, attempt};
        if (debugState?.sessionId) setDebugState(state);
        else setRuntimeState(state);
        setExecutionOutputs(state.activityOutputs || {});
        setLogs(state.logs || []);
        setEndpoints(state.endpoints || []);
      } catch { /* The sidecar can briefly restart during development. */ }
      finally { refreshing = false; }
    };
    void refreshRuntime();
    const timer = window.setInterval(refreshRuntime, 750);
    return () => { cancelled = true; controller.abort(); window.clearInterval(timer); };
  }, [project.id, busy, launchingExecutionMode, endpoints.length, debugState?.sessionId, debugState?.pauseToken, finishedDebug, batchId]);
  useEffect(() => {
    let frame = 0;
    let preview: typeof dragPreview = null;
    const matches = (event?: PointerEvent) => drag.current && (!event || drag.current.pointerId === event.pointerId);
    const move = (event: PointerEvent) => {
      const active = drag.current;
      if (!matches(event) || !canvas.current) return;
      if (!event.buttons && event.pointerType === "mouse") { finish(event); return; }
      const x = (event.clientX - active.startX) / zoom;
      const y = (event.clientY - active.startY) / zoom;
      // A hand that trembles during a click does not move the activity.
      if (!preview && Math.hypot(event.clientX - active.startX, event.clientY - active.startY) < 3) return;
      preview = {projectId:project.id, taskId:task.id, positions: movedTogether(active.positions as Record<string, Node['position']>, x, y)};
      if (!frame) frame = requestAnimationFrame(() => { frame = 0; setDragPreview(preview); });
    };
    const finish = (event?: PointerEvent) => {
      if (!matches(event)) return;
      const active = drag.current;
      drag.current = null;
      if (frame) cancelAnimationFrame(frame);
      frame = 0;
      const final = preview;
      preview = null;
      setDragPreview(null);
      if (active.captureTarget?.hasPointerCapture(active.pointerId)) active.captureTarget.releasePointerCapture(active.pointerId);
      // An activity dropped inside a loop frame also runs in that loop.
      const joined = final && !active.loop ? dropLoops.current(final.positions) : {};
      for (const [id, loopId] of Object.entries(joined)) setLogs([{ level: "INFO", message: `Moved ${id} into the loop ${loopNamed.current(loopId)}. Undo (Ctrl+Z) takes it out again.` }]);
      if (final) setProjectState(current => {
        if (current.id !== final.projectId) return current;
        const tasks = current.tasks.map(item => item.id !== final.taskId ? item : {
          ...item, activities:item.activities.map(activity => final.positions[activity.id]
            ? {...activity, position:final.positions[activity.id]} : activity),
          ...(Object.keys(joined).length ? { groups: moveIntoLoops(item.groups || [], joined) } : {}),
        });
        return {...current, tasks, process:undefined};
      });
      else if (event?.type === "pointerup") active.clicked?.();
    };
    const blur = () => finish();
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", finish);
    window.addEventListener("pointercancel", finish);
    window.addEventListener("lostpointercapture", finish, true);
    window.addEventListener("blur", blur);
    return () => {
      finish();
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", finish);
      window.removeEventListener("pointercancel", finish);
      window.removeEventListener("lostpointercapture", finish, true);
      window.removeEventListener("blur", blur);
    };
  }, [zoom, project.id, task.id, editorOpen]);
  const connectActivities = (source: string, target: string) => {
    if (target === source || !byId[target]) return;
    // Said aloud: the arrow used to vanish without a reason.
    const problem = arrowProblem(edges, nodes, source, target, taskEntryActivities(nodes, edges)[0]?.id);
    // The task ends at HTTP Send Response too: only an Error route can leave it.
    const type = byId[source] && isTaskTerminal(byId[source]) && byId[target].type !== "end" ? "error" : "success";
    if (problem) { setLogs([{ level: "WARN", message: problem }]); return; }
    const existing = edges.find(item => item.source === source && item.target === target);
    const id = existing?.id || `edge-${newStudioId()}`;
    if (!existing) mutateTask(current => ({...current, transitions: [...current.transitions, { id, source, target, type }]}));
    setSelectedEdge(id); setSelected(""); setSelectedIds([]); setSelectedResource(null); setActiveTab("configuration");
  };
  useEffect(() => {
    if (!connectionDraft) return;
    const move = (event: PointerEvent) => {
      if (!canvas.current) return;
      const box = canvas.current.getBoundingClientRect();
      setConnectionDraft((draft) => draft ? { ...draft, x: (event.clientX - box.left + canvas.current!.scrollLeft) / zoom, y: (event.clientY - box.top + canvas.current!.scrollTop) / zoom } : null);
    };
    const up = (event: PointerEvent) => {
      if (event.button !== 0) return;
      const hit = document.elementFromPoint(event.clientX, event.clientY);
      const target = hit && canvas.current?.contains(hit) ? hit.closest<HTMLElement>(".node[data-node-id]")?.dataset.nodeId : undefined;
      if (!connectionDraft.picking && target === connectionDraft.source && hit?.closest(".connect-handle")) {
        setConnectionDraft(draft => draft && {...draft, picking: true});
        return;
      }
      if (target) connectActivities(connectionDraft.source, target);
      setConnectionDraft(null);
    };
    const cancel = () => setConnectionDraft(null);
    const cancelOnEscape = (event: KeyboardEvent) => { if (event.key === "Escape") cancel(); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", cancel);
    window.addEventListener("keydown", cancelOnEscape);
    return () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", cancel); window.removeEventListener("keydown", cancelOnEscape); };
  }, [connectionDraft?.source, connectionDraft?.picking, project.active_task_id, zoom, byId, edges]);
  useEffect(() => {
    if (!edgeRewire) return;
    const move = (event: PointerEvent) => {
      if (!canvas.current) return;
      const box = canvas.current.getBoundingClientRect();
      setEdgeRewire((draft) => draft ? { ...draft, x: (event.clientX - box.left + canvas.current!.scrollLeft) / zoom, y: (event.clientY - box.top + canvas.current!.scrollTop) / zoom } : null);
    };
    const up = (event: PointerEvent) => {
      const hit = document.elementFromPoint(event.clientX, event.clientY);
      const nodeId = hit && canvas.current?.contains(hit) ? hit.closest<HTMLElement>(".node[data-node-id]")?.dataset.nodeId : undefined;
      const { edgeId, endpoint } = edgeRewire;
      const problem = nodeId ? transitionEndProblem(edges, nodes, edgeId, endpoint, nodeId, taskEntryActivities(nodes, edges)[0]?.id) : "";
      if (problem) setLogs([{ level: "WARN", message: problem }]);
      else if (nodeId) mutateTask(current => ({ ...current, transitions: current.transitions.map(transition => transition.id === edgeId && transition[endpoint] !== nodeId ? { ...transition, [endpoint]: nodeId } : transition) }));
      setEdgeRewire(null);
    };
    const cancel = () => setEdgeRewire(null);
    const cancelOnEscape = (event: KeyboardEvent) => { if (event.key === "Escape") cancel(); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", up); window.addEventListener("pointercancel", cancel);
    window.addEventListener("keydown", cancelOnEscape);
    return () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); window.removeEventListener("pointercancel", cancel); window.removeEventListener("keydown", cancelOnEscape); };
  }, [edgeRewire?.edgeId, edgeRewire?.endpoint, project.active_task_id, zoom, nodes, edges]);
  useEffect(() => {
    if (!quickAddDrag) return;
    const move = (event: PointerEvent) => {
      if (event.pointerId !== quickAddDrag.pointerId || !canvas.current) return;
      const box = canvas.current.getBoundingClientRect();
      const clientX = Math.max(box.left + 8, Math.min(event.clientX, box.right - 8));
      const clientY = Math.max(box.top + 8, Math.min(event.clientY, box.bottom - 8));
      const dragX = (clientX - box.left + canvas.current.scrollLeft) / zoom;
      const dragY = (clientY - box.top + canvas.current.scrollTop) / zoom;
      const distance = Math.hypot(event.clientX - quickAddDrag.startClientX, event.clientY - quickAddDrag.startClientY);
      if (distance >= 18) {
        // Dragging the glossy + is the command itself. Open the picker as soon
        // as the pointer has clearly moved; do not depend on a later drop event.
        quickAddDragged.current = true;
        setMenu({ type: "canvas", x: clientX + 12, y: clientY - 80, cx: Math.max(8, dragX - 52), cy: Math.max(8, dragY - 38), connectFrom: quickAddDrag.source, quickAdd: true });
        setQuickAddDrag(null);
        return;
      }
      setQuickAddDrag((draft) => draft ? { ...draft, x: dragX, y: dragY } : null);
    };
    const finish = (event: PointerEvent) => {
      if (event.pointerId !== quickAddDrag.pointerId) return;
      const box = canvas.current?.getBoundingClientRect(), distance = Math.hypot(event.clientX - quickAddDrag.startClientX, event.clientY - quickAddDrag.startClientY);
      setQuickAddDrag(null);
      if (!box || distance < 12) return;
      quickAddDragged.current = true;
      // The visible canvas can be quite short when the activity editor is open.
      // Treat every completed drag as intentional and clamp its destination to
      // the canvas instead of silently rejecting releases a few pixels outside.
      const clientX = Math.max(box.left + 8, Math.min(event.clientX, box.right - 8));
      const clientY = Math.max(box.top + 8, Math.min(event.clientY, box.bottom - 8));
      const dropX = (clientX - box.left + canvas.current!.scrollLeft) / zoom;
      const dropY = (clientY - box.top + canvas.current!.scrollTop) / zoom;
      const picker = { type: "canvas", x: clientX + 12, y: clientY - 80, cx: Math.max(8, dropX - 52), cy: Math.max(8, dropY - 38), connectFrom: quickAddDrag.source, quickAdd: true };
      // A completed pointer drag may emit a synthetic click after pointerup.
      // Open on the next event-loop turn so that click cannot reach the Studio's
      // global menu-dismiss handler and immediately close this picker.
      window.setTimeout(() => setMenu(picker), 0);
    };
    const cancel = (event: PointerEvent) => { if (event.pointerId === quickAddDrag.pointerId) setQuickAddDrag(null); };
    window.addEventListener("pointermove", move); window.addEventListener("pointerup", finish); window.addEventListener("pointercancel", cancel);
    return () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", finish); window.removeEventListener("pointercancel", cancel); };
  }, [quickAddDrag?.source, quickAddDrag?.pointerId, project.active_task_id, zoom]);
  const openQuickAdd = (node: Node, handle: HTMLElement) => {
    if (node.type === "end") return;
    const bounds = handle.getBoundingClientRect();
    const x = node.position.x + 170;
    let y = node.position.y;
    while (nodes.some(item => Math.abs(item.position.x - x) < 105 && Math.abs(item.position.y - y) < 95)) y += 105;
    setConnectionDraft(null);
    setMenu({ type: "canvas", x: bounds.right + 8, y: bounds.top, cx: x, cy: y, connectFrom: node.id, insertNext: true, quickAdd: true });
  };
  useEffect(() => {
    const move = (e: PointerEvent) => {
        if (split.current)
          setTreeHeight(
            Math.max(
              150,
              Math.min(
                window.innerHeight - 190,
                split.current.height + e.clientY - split.current.y,
              ),
            ),
          );
        if (configSplit.current && Math.abs(configSplit.current.y - e.clientY) > 4) setConfigHidden(false);
        if (configSplit.current)
          setConfigHeight(
            Math.max(
              180,
              Math.min(
                window.innerHeight - 220,
                configSplit.current.height + configSplit.current.y - e.clientY,
              ),
            ),
          );
        if (explorerSplit.current)
          setExplorerWidth(Math.max(190, Math.min(520, explorerSplit.current.width + e.clientX - explorerSplit.current.x)));
      },
      up = (event?: PointerEvent) => {
        split.current = null;
        configSplit.current = null;
        explorerSplit.current = null;
        if (event && canvasSelectionPointer.current === event.pointerId) {
          try {
            if (canvas.current?.hasPointerCapture(event.pointerId)) canvas.current.releasePointerCapture(event.pointerId);
          } catch { /* The browser may already have released capture. */ }
          canvasSelectionPointer.current = null;
          setSelectionBox(null);
        }
      };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
    window.addEventListener("pointercancel", up);
    return () => {
      window.removeEventListener("pointermove", move);
      window.removeEventListener("pointerup", up);
      window.removeEventListener("pointercancel", up);
    };
  }, []);
  const [navigation, setNavigation] = useState<StudioNavigation>(() => entry && initialProject.active_task_id
    ? { entries: [{kind:"task", id:initialProject.active_task_id}], index:0 } : { entries:[], index:-1 });
  const explorerTree = useRef<HTMLDivElement>(null);
  const [explorerFilter, setExplorerFilter] = useState("");
  const [taskDetailsFor, setTaskDetailsFor] = useState("");
  const recordNavigation = (location: StudioLocation) => setNavigation(current => rememberLocation(current, location));
  const revealExplorer = (location: StudioLocation, category?: PackageCategory, path?: string, focus = false) => {
    if (category) {
      setOpen(current => ({
        ...current, ...(category === "tasks" ? { Tasks: true } : category === "resources" ? { Resources: true, Connections: true } : { Schemas: true }),
      }));
      const segments = packagePath(path).split("/");
      setCollapsedPackages(current => {
        const next = { ...current };
        segments.forEach((_, index) => delete next[`${project.id}:${category}:${segments.slice(0, index + 1).join("/")}`]);
        return next;
      });
    }
    requestAnimationFrame(() => {
      const row = explorerTree.current?.querySelector<HTMLElement>(`[data-navigation-key="${CSS.escape(locationKey(location))}"]`);
      row?.scrollIntoView({ block: "nearest", inline: "nearest" });
      if (focus) row?.focus({ preventScroll: true });
    });
  };
  const openTaskLocation = (id: string, activityId?: string) => {
    const t = project.tasks.find((t) => t.id === id);
    if (!t || t.library_origin) return false;
    setOpenTaskIds((current) => current.includes(id) ? current : [...current, id]);
    setClosedTaskIds(current => current.includes(id) ? current.filter(item => item !== id) : current);
    setProject((p) => p.active_task_id === id ? p : { ...p, active_task_id: id });
    const first = t.activities.find(item => item.id === activityId)?.id || t.activities[0]?.id || "";
    setSelected(first);
    setSelectedIds(first ? [first] : []);
    setSelectedEdge(null);
    setSelectedResource(null);
    if (activityId) {
      setExecutionPanelOpen(false); setMonitorMode("normal"); setActiveTab("configuration");
      requestAnimationFrame(() => canvas.current?.querySelector(`[data-node-id="${CSS.escape(activityId)}"]`)
        ?.scrollIntoView({ block: "nearest", inline: "nearest" }));
    }
    revealExplorer({ kind: "task", id }, "tasks", t.package_path);
    return true;
  };
  const selectTask = (id: string, activityId?: string) => {
    if (openTaskLocation(id, activityId)) recordNavigation({ kind: "task", id, activityId });
  };
  const navigationLabel = React.useCallback((location: StudioLocation) => {
    if (location.kind === "project") return `Project · ${project.name}`;
    if (location.kind === "package") {
      const objects = location.category === "tasks" ? project.tasks
        : location.category === "resources" ? project.resources : project.schemas;
      const exists = packagePaths(project.object_packages?.[location.category], (objects as Array<{ id: string; package_path?: string; library_origin?: unknown }>).filter(item => !item.library_origin))
        .includes(location.path);
      const categories = { tasks: "Tasks", resources: "Connections", schemas: "Schemas" };
      return exists ? `Folder · ${categories[location.category]} / ${location.path}` : undefined;
    }
    if (location.kind === "task") {
      const target = project.tasks.find(item => item.id === location.id && !item.library_origin);
      if (!target) return;
      const path = `${packagePath(target.package_path)}/${target.name}`;
      if (!location.activityId) return `Task · ${path}`;
      const activity = target.activities.find(item => item.id === location.activityId);
      return activity ? `Activity · ${path} / ${activity.name}` : undefined;
    }
    const assets = location.kind === "resource" ? project.resources : project.schemas;
    const asset = assets.find(item => item.id === location.id && !item.library_origin);
    return asset ? `${location.kind === "resource" ? "Connection" : "Schema"} · ${packagePath(asset.package_path)}/${asset.name}` : undefined;
  }, [project.name, project.tasks, project.resources, project.schemas, project.object_packages]);
  const isNavigationAvailable = (location: StudioLocation) => navigationLabel(location) !== undefined;
  const applyNavigation = (location: StudioLocation) => {
    setConnectionReviewProfile(null);
    setEditingConnection(null);
    setSchemaEditor(null);
    if (location.kind === "task") { openTaskLocation(location.id, location.activityId); return; }
    if (location.kind === "package") { revealExplorer(location, location.category, location.path); return; }
    if (location.kind === "project") { revealExplorer(location); return; }
    if (location.kind === "resource") {
      const resource = project.resources.find(item => item.id === location.id && !item.library_origin);
      if (!resource) return;
      revealExplorer(location, "resources", resource.package_path);
      setEditingConnection(resource);
    } else {
      const schema = project.schemas.find(item => item.id === location.id && !item.library_origin);
      if (!schema) return;
      revealExplorer(location, "schemas", schema.package_path);
      setSchemaEditor(schema);
    }
  };
  const navigateTo = (location: StudioLocation) => {
    if (location.kind === "resource") {
      const origin = project.resources.find(item => item.id === location.id)?.library_origin;
      if (origin?.public) { openLibraries("install", origin.alias); return; }
    }
    if (!isNavigationAvailable(location)) return;
    applyNavigation(location);
    recordNavigation(location);
  };
  const openSearchLocation = (location: SearchLocation) => {
    setConfigHidden(false);
    setProjectSearch(null);
    if (location.kind === "property") {
      propertySearchKey.current = location.key;
      setPropertyEditor(location.environment);
    } else if (location.kind === "library") {
      openLibraries("install", location.alias);
    } else if (location.kind === "lookup") {
      setLookupOpen(location.name);
    } else if (location.kind === "sharedVariables") {
      setSharedVariablesOpen(location.id);
    } else if (location.kind === "file") {
      // The file dialog belongs to the Resources folder in Project Explorer.
      setOpen(current => ({ ...current, Resources: true }));
      setFilesDialog({ kind: "open", file: location.path });
    } else if (location.kind === "inputMapping") {
      openInputMapping(location.taskId, location.activityId, location.field);
    } else if (location.kind === "transition") {
      const edge = project.tasks.find(item => item.id === location.taskId)?.transitions.find(item => item.id === location.id);
      if (edge) openTransitionConfiguration(location.taskId, edge.id);
    } else if (location.kind === "group") {
      selectTask(location.taskId);
      setGroupEditor(location.id);
    } else {
      navigateTo(location);
    }
  };
  /** Opens a place listed in the delete pop-up. */
  const openDeleteReference = (location: NonNullable<DeleteReference["location"]>) => {
    if (location.kind === "taskVariables") openTaskVariables(location.taskId, location.name);
    else openSearchLocation(location);
  };
  const navigationBack = navigationIndex(navigation, -1, isNavigationAvailable);
  const navigationForward = navigationIndex(navigation, 1, isNavigationAvailable);
  const revisitLocation = (index: number) => {
    const location = navigation.entries[index];
    if (index === navigation.index || !location || !isNavigationAvailable(location)) return;
    applyNavigation(location);
    setNavigation({ ...navigation, index });
  };
  const recentLocations = useMemo(() => recentNavigationEntries(navigation, navigationLabel), [navigation, navigationLabel]);
  const calledTask = (activity: Node) => {
    if (activity.type !== "call_task") return undefined;
    const dynamic = String(activity.config?.dynamicTaskId || "").trim();
    const filled = fillProperties(dynamic, new Map(project.properties[project.active_environment]?.map(item => [item.key, item.value])));
    const known = typeof filled !== "string" || filled.includes("${") ? "" : filled;
    return resolveWorkspaceSubtask(project.tasks, String(known || activity.config?.taskId || ""));
  };
  const selectedCall = task.activities.find(activity => activity.id === selected && activity.type === "call_task");
  const calledTargets = editorOpen ? [...new Set(task.activities.map(activity => calledTask(activity)?.id).filter(Boolean))] : [];
  const upTarget = editorOpen && (selectedCall ? calledTask(selectedCall) : calledTargets.length === 1 ?
    project.tasks.find(item => item.id === calledTargets[0]) : undefined);
  const navigationUp = upTarget && !upTarget.library_origin && upTarget.id !== task.id ? upTarget : undefined;
  const navigationActions = {
    back: navigationBack >= 0 ? () => revisitLocation(navigationBack) : undefined,
    forward: navigationForward >= 0 ? () => revisitLocation(navigationForward) : undefined,
    recent: recentLocations,
    jump: revisitLocation,
    up: navigationUp ? () => navigateTo({ kind: "task", id: navigationUp.id }) : undefined,
    upLabel: navigationUp ? `Open called task ${navigationUp.name}` : "Select a Call Sub Task to open its target",
  };
  const currentLocation = navigation.entries[navigation.index];
  // The folder clicked last in Project Explorer is highlighted until something else is opened.
  useEffect(() => setSelectedFolder(""), [currentLocation, project.id]);
  const shownLocation = selectedFolder ? undefined : currentLocation;
  const closeTaskTabs = async (taskId: string, mode: CloseEditorsMode) => {
    const {openIds, activeTaskId} = closeTaskEditors(openTaskIds, project.active_task_id, taskId, mode);
    setTaskTabMenu(null);
    const savedTasks = (): Task[] => savedProjectSnapshot.current ? JSON.parse(savedProjectSnapshot.current).tasks : openedTasks.current;
    const { tasks } = latestProject.current;
    const unsaved = unsavedTaskIds(openTaskIds.filter(id => !openIds.includes(id)), tasks, savedTasks());
    if (unsaved.length) {
      const names = (ids: string[]) => ids.map(id => tasks.find(item => item.id === id)?.name || id).join(", ");
      const added = unsaved.filter(id => !savedTasks().some(item => item.id === id));
      const choice = await askChoice(unsaved.length === 1 ? "Save changes before closing this task?" : "Save changes before closing these tasks?",
        `Unsaved changes: ${names(unsaved)}\n\nSave and close saves the whole project. Discard changes puts back the last saved version of ${unsaved.length === 1 ? "this task" : "these tasks"}.` +
        (added.length ? `\n\nNever saved, so discarding removes from the project: ${names(added)}` : ""),
        [{ id: "discard", label: "Discard changes" }, { id: "save", label: "Save and close", primary: true }]);
      // A cancelled or failed save keeps the tabs open; the log explains a failure.
      if (choice === "save" ? !await saveLatest() : choice !== "discard") return;
      if (choice === "discard") setProject(current => {
        const renames = activityRenames.current.snapshot === savedProjectSnapshot.current ? activityRenames.current.log : [];
        const suites = remapSuiteActivities(current.test_suites, discardedActivityNames(unsaved, renames));
        return { ...discardTaskChanges(current, unsaved, savedTasks()), ...(suites && { test_suites: suites }) };
      });
    }
    setClosedTaskIds(current => rememberClosedTaskEditors(current, openTaskIds, openIds, project.active_task_id));
    setOpenTaskIds(openIds);
    if (activeTaskId && activeTaskId !== project.active_task_id) selectTask(activeTaskId);
    if (!activeTaskId) {
      setSelected(""); setSelectedIds([]); setSelectedEdge(null); setSelectedResource(null);
      setConnectionDraft(null); setSelectionBox(null); setQuickAddDrag(null); setEdgeRewire(null);
    }
  };
  const lastClosedTaskId = closedTaskIds.find(id => !openTaskIds.includes(id) && project.tasks.some(item => item.id === id && !item.library_origin));
  const lastClosedTask = lastClosedTaskId && project.tasks.find(item => item.id === lastClosedTaskId);
  const reopenTaskTab = () => {
    if (lastClosedTask) selectTask(lastClosedTask.id);
    setTaskTabMenu(null);
  };
  /** A property made from an activity setting. A secret is not copied to the other environments. */
  const createSettingProperty = (item: Property) => {
    if (Object.values(project.properties).some(items => items.some(property => property.key === item.key))) {
      return `Property ${item.key} already exists. Choose it from the list or enter another name.`;
    }
    setProject(current => ({ ...current, properties: Object.fromEntries(Object.entries(current.properties).map(([environment, items]) =>
      [environment, [...items, item.data_type === "password" && environment !== current.active_environment ? { ...item, value: "" } : { ...item }]])) }));
    return "";
  };
  const createConnectionForField: CreateConnection = (kind, select) => setConnectionDialog({ kind, select });
  const newActivityConfig = (d: Def, callerId = task.id) => defaultActivityConfig(d, {
    resources: project.resources, advanced: advancedDefaults(d.type, d.operation || ""),
    callTarget: d.type === "call_task" ? defaultCallTarget(project.tasks, callerId) : "",
  });
  const logActivityRename = (from: string, to: string) => {
    const snapshot = savedProjectSnapshot.current;
    if (activityRenames.current.snapshot !== snapshot) activityRenames.current = { snapshot, log: [] };
    activityRenames.current.log.push({ task: task.id, from, to });
  };
  const addActivity = (d: Def, place?: ActivityPlacement, endpoint?: EndpointConfig, callTaskId?: string, settings?: Record<string, unknown>) => {
    const pos = place && { ...place, ...insideCanvas(place) };
    if (isHttpEndpoint(d.type, d.operation) && !endpoint) {
      setPendingEndpoint({ definition: d, position: pos });
      setMenu(null);
      return;
    }
    // Kafka Get Message added after another activity polls in the middle of the task; it does not start it.
    const startsTask = isEventActivity(d) && !(d.type === "kafka" && d.operation === "get" && pos?.connectFrom);
    const replacedEvent = startsTask ? taskEntryActivities(nodes, edges)[0] || nodes.find(isEventActivity) : undefined;
    const usedActivityNames = new Set(nodes.filter(activity => activity !== replacedEvent).map((activity) => String(activity.name || "").trim().toLowerCase()).filter(Boolean)),
      activityName = uniqueActivityName(activityReferenceName(d.label), usedActivityNames),
      id = activityName,
      config = newActivityConfig(d);
    if (endpoint) Object.assign(config, endpoint);
    if (callTaskId) config.taskId = callTaskId;
    if (settings) Object.assign(config, settings);
    const n: Node = {
      id,
      type: d.type,
      name: activityName,
      position: pos ? { x: pos.x, y: pos.y } : freeActivityPosition(nodes),
      config,
    };
    if (d.type === "end") {
      const existingEnd = nodes.find((activity) => activity.type === "end");
      if (existingEnd) {
        mutateTask((current) => ({
          ...current,
          activities: current.activities.map((activity) => activity.id === existingEnd.id && pos ? { ...activity, position: { x: pos.x, y: pos.y } } : activity),
          transitions: pos?.connectFrom && pos.connectFrom !== existingEnd.id && !current.transitions.some((transition) => transition.source === pos.connectFrom && transition.target === existingEnd.id)
            ? [...current.transitions, { id: `transition-${Date.now()}`, source: pos.connectFrom, target: existingEnd.id, type: "success" }]
            : current.transitions,
        }));
        setSelected(existingEnd.id); setSelectedIds([existingEnd.id]); setSelectedEdge(null); setSelectedResource(null); setMenu(null);
        setLogs([{ level: "INFO", message: "A Task has one End boundary. The existing End activity was selected and moved to the drop position." }]);
        return;
      }
    }
    if (startsTask) {
      const caller = n.type !== "start" && task.kind === "subtask" ? taskCallers(project.tasks, task.id)[0] : undefined;
      if (caller) {
        explorerWarning(`${task.name} is called by ${caller.activity} in ${caller.task.name}. Create a separate Starter Task for the event.`);
        return;
      }
      if (replacedEvent) {
        if (replacedEvent.type !== "start" && !confirm(`Replace the existing event activity “${replacedEvent.name}” with “${n.name}”? A Task can have only one event activity.`)) return;
        const from = replacedEvent.id, position = replacedEvent.position;
        const apply = (current: Project): Project => {
          // An activity's id is its name, so what reads the old event follows it to the new one.
          const renamed = planActivityRename(current, task.id, from, n.name)?.project ?? current;
          return { ...renamed, process: undefined, tasks: renamed.tasks.map(item => {
            if (item.id !== task.id) return item;
            const updated: Task = { ...item, kind: n.type === "start" ? "subtask" : "starter",
              activities: item.activities.map(activity => activity.id === from || activity.id === n.id ? { ...n, id: activity.id, name: activity.id === n.id ? n.name : activity.name, position } : activity) };
            return endpoint ? withHttpResponse(updated) : updated;
          }) };
        };
        const id = apply(project).tasks.find(item => item.id === task.id)?.activities.some(activity => activity.id === n.id) ? n.id : from;
        if (id !== from) logActivityRename(from, id);
        setProject(apply);
        setSelected(id); setSelectedIds([id]); setSelectedEdge(null); setSelectedResource(null); setMenu(null);
        setLogs([{ level: "INFO", message: `Replaced event activity ${replacedEvent.name} with ${n.name}.` }]);
        return;
      }
    }
    const publicationPlaceholder = nodes.find(activity => activity.id === pos?.connectFrom &&
      activity.config.aiTransportPlaceholder?.role === "target");
    if (publicationPlaceholder && !isEventActivity(n) && !isTaskTerminal(n) && n.type !== "catch") {
      const replacement = { ...n, id: publicationPlaceholder.id, position: publicationPlaceholder.position };
      mutateTask(current => ({ ...current, activities: current.activities.map(activity =>
        activity.id === publicationPlaceholder.id ? replacement : activity) }));
      setSelected(replacement.id); setSelectedIds([replacement.id]); setSelectedEdge(null); setSelectedResource(null); setMenu(null);
      return;
    }
    // Drawn inside a loop, it also runs in that loop.
    const loop = pos && !pos.insertNext && !startsTask && !isTaskTerminal(n) && n.type !== "catch"
      ? loopAt(task.groups || [], groupBounds, id => groupLayout.get(id)?.depth ?? 0, { x: pos.x + 52, y: pos.y + 38 }) : undefined;
    mutateTask((t) => {
      // Clicking + continues the flow; dragging it out draws a separate branch.
      const continued = pos?.insertNext && pos.connectFrom && !isTaskTerminal(n) && n.type !== "catch" && !endpoint
        ? insertNextStep<Node, Edge, Task>(t, pos.connectFrom, n, `transition-${Date.now()}`) : undefined;
      if (continued) return continued;
      const updated: Task = {
        ...t,
        ...(startsTask ? { kind: n.type === "start" ? "subtask" as const : "starter" as const } : {}),
        activities: [...t.activities, n],
        transitions: pos?.connectFrom && t.activities.some((activity) => activity.id === pos.connectFrom) && !t.transitions.some((edge) => edge.source === pos.connectFrom && edge.target === id)
          ? [...t.transitions, { id: `transition-${Date.now()}`, source: pos.connectFrom, target: id, type: "success" }]
          : t.transitions,
      };
      if (loop) updated.groups = joinLoop(t.groups || [], loop.id, id);
      return endpoint ? withHttpResponse(updated) : updated;
    });
    if (loop) setLogs([{ level: "INFO", message: `Added ${activityName} to the loop ${loop.name}.` }]);
    setSelected(id);
    setSelectedIds([id]);
    setSelectedEdge(null);
    setSelectedResource(null);
    setMenu(null);
  };
  const restInvoke = visiblePacks.flatMap(pack => pack.items).find(item => item.type === "rest" && item.operation === "invoke");
  const addCurlRequest = async (request: CurlRequest) => {
    const { connectionConfig, connectionFor, hostLabel, requestMappings } = await import("./curlCommand");
    let connection: Resource | undefined = connectionFor(request, project.resources);
    if (!connection) {
      const name = uniqueActivityName(hostLabel(request), new Set(project.resources.map(item => item.name.toLowerCase())));
      const added = { id: `http-${crypto.randomUUID()}`, type: "http", name, package_path: "Default", config: connectionConfig(request) } as Resource;
      connection = added;
      setProject(current => ({ ...current, resources: [...current.resources, added] }));
    }
    addActivity(restInvoke!, undefined, undefined, undefined, { resourceId: connection.id, inputMappings: requestMappings(request) });
    setCurlOpen(false);
    setLogs([{ level: request.notes.length ? "WARN" : "INFO", message: `Added the request ${request.method} ${request.path} with the connection ${connection.name}. Connect it to the flow.${request.notes.length ? ` Still to do: ${request.notes.join(" ")}` : ""}` }]);
  };
  const addGroup = (groupType: GroupType, pos?: { x: number; y: number }, wrapSelected = false) => {
    const existing = task.groups || [];
    const owners = new Map(existing.flatMap(group => group.member_activity_ids.map(id => [id, group] as const)));
    const selected = selectedIds.map(id => byId[id]).filter(item => item && !isEventActivity(item) && !["end", "catch", "http_response"].includes(item.type));
    // Dropped on an activity, the loop starts with that activity.
    const under = !wrapSelected && pos ? nodes.find(item => canJoinLoop(item.type, isEventActivity(item)) && !owners.has(item.id)
      && pos.x + 52 >= item.position.x && pos.x + 52 <= item.position.x + 104 && pos.y + 38 >= item.position.y && pos.y + 38 <= item.position.y + 94) : undefined;
    const members = under && !selectedIds.includes(under.id) ? [under.id] : selected.filter(item => !owners.has(item.id)).map(item => item.id);
    const picked = wrapSelected ? existing.filter(group => group.type !== "async" && selected.some(item => owners.get(item.id)?.id === group.id)) : [];
    const pickedIds = new Set(picked.map(group => group.id));
    const roots = picked.filter(group => {
      let parent = group.parent_group_id;
      const seen = new Set([group.id]);
      while (parent && !seen.has(parent)) {
        seen.add(parent);
        if (pickedIds.has(parent)) return false;
        parent = existing.find(item => item.id === parent)?.parent_group_id;
      }
      return true;
    });
    const parents = new Set(roots.map(group => group.parent_group_id ?? null));
    const children = parents.size === 1 && (!members.length || parents.has(null)) ? roots.map(group => group.id) : [];
    const draft: GroupDefinition = {
      id: `group-${Date.now()}`, type: groupType,
      name: uniqueActivityName(studioObjectName(`${groupCatalog[groupType].label} Loop`), new Set(existing.map(group => studioNameKey(group.name)))),
      member_activity_ids: members, config: groupConfigDefaults(groupType), position: pos || { x: 100, y: 100 },
      parent_group_id: children.length ? roots[0].parent_group_id : null,
    };
    setNewGroup({ draft, children });
    setGroupEditor("new");
  };
  // Build Catch can only change the task open in the editor, and never a library task.
  const catchAIUnavailable = !editorOpen ? "Open the task in the editor before running Build Catch."
    : task.library_origin ? "Library tasks are read-only. Build Catch can change only tasks in this project." : "";
  const createExceptionHandlers = (catchActivityId: string, exceptionTypes: string[]) => {
    if (catchAIUnavailable) { setLogs([{level: 'WARN', message: catchAIUnavailable}]); return; }
    const relevant = new Set(possibleTaskExceptions(task, project.tasks, project.schemas || []));
    const plan = planExceptionHandlers({...task, activities: nodes, transitions: edges}, catchActivityId, exceptionTypes, relevant, {
      referenceName: activityReferenceName, uniqueName: (requested, used) => uniqueActivityName(requested, used), advanced: () => advancedDefaults(),
    });
    if (!plan) { setLogs([{level: 'INFO', message: 'Build Catch found no unhandled exception types to add.'}]); return; }
    // Apply the plan computed from the task shown on the canvas as one undoable change.
    mutateTask(current => ({...current, activities: plan.activities.map(item => {
      const saved = current.activities.find(activity => activity.id === item.id);
      return saved && !plan.added.some(type => item.config.generatedByCatchAI === `${item.id}:${type}`) ? saved : item;
    }), transitions: plan.transitions}));
    setSelected(plan.first); setSelectedIds([plan.first]); setSelectedEdge(null);
    setLogs([{level: 'INFO', message: `Build Catch added ${plan.added.length} handler(s) with mapped fault details.`}]);
  };
  useEffect(() => { setCatchAIOpen(null); }, [project.id, task.id]);
  const openCatchAI = () => {
    setMenu(null);
    if (catchAIUnavailable) { setLogs([{level: 'WARN', message: catchAIUnavailable}]); return; }
    setCatchAIOpen(node?.type === 'catch' ? node.id : 'new-handler');
  };
  const catchAIOptions = useMemo(() => catchAIOpen ? possibleTaskExceptions(task, project.tasks, project.schemas || []) : [],
    [catchAIOpen, task, project.tasks, project.schemas]);
  const catchAIHandled = useMemo(() => catchAIOpen ? handledExceptionTypes({...task, activities: nodes, transitions: edges}) : new Set<string>(),
    [catchAIOpen, task, nodes, edges]);
  // Nothing can be changed without an open task, or in a library task.
  const taskReadOnly = () => {
    if (editorOpen && !task.library_origin) return false;
    setLogs([{ level: "WARN", message: editorOpen ? "Library tasks are read-only." : "Open a task in the designer first." }]);
    return true;
  };
  const removeLoop = async (id: string) => {
    if (taskReadOnly()) return;
    const { loopDeleteReferences } = await import("./deleteReferences");
    if (!await askToDelete({ title: `Delete the loop “${(task.groups || []).find(item => item.id === id)?.name || id}”?`,
      message: "Its activities stay in the task and run once. Undo (Ctrl+Z) restores it.",
      references: loopDeleteReferences(project, task.id, id), consequence: "They use a variable that only this loop sets.",
      onOpen: location => { setGroupEditor(null); openDeleteReference(location); } })) return;
    mutateTask(current => ({ ...current, groups: deleteGroup(current.groups || [], id) }));
    setGroupEditor(null);
  };
  const deleteSelectedActivity = async (cut = false) => {
    if (taskReadOnly()) return;
    const targets = selectedIds.length ? nodes.filter((item) => selectedIds.includes(item.id)) : node ? [node] : [];
    if (!targets.length) return;
    if (targets.some(isEventActivity) && nodes.filter(isEventActivity).every((item) => targets.some((target) => target.id === item.id))) {
      const message = "A Task must retain one event activity. Add a replacement event to replace this starter.";
      setLogs([{ level: "WARN", message }]);
      await askToDelete({ title: `Cannot ${cut ? "cut" : "delete"} the event activity`, message, blocked: true });
      return;
    }
    if (targets.some(isTaskTerminal) && nodes.filter(isTaskTerminal).every(item => targets.some(target => target.id === item.id))) {
      const message = "A Task must retain a terminal activity. Drag it to reposition it instead of deleting it.";
      setLogs([{ level: "WARN", message }]);
      await askToDelete({ title: `Cannot ${cut ? "cut" : "delete"} the terminal activity`, message, blocked: true });
      return;
    }
    const targetIds = new Set(targets.map((item) => item.id));
    const { activityDeleteReferences } = await import("./deleteReferences");
    if (!await askToDelete({
      title: `${cut ? "Cut" : "Delete"} ${targets.length === 1 ? `the activity “${targets[0].name}”` : `${targets.length} selected activities`}?`,
      message: `${targets.length === 1 ? "Its" : "Their"} connected transitions are deleted too. Undo (Ctrl+Z) restores everything.`,
      references: activityDeleteReferences(project, task.id, [...targetIds]),
      ...(cut ? { consequence: "They stay broken until you paste the activities back into this task.", confirmLabel: "Cut" } : {}),
      onOpen: openDeleteReference,
    })) return;
    mutateTask((current) => ({ ...current, activities: current.activities.filter((activity) => !targetIds.has(activity.id)), transitions: current.transitions.filter((transition) => !targetIds.has(transition.source) && !targetIds.has(transition.target)),
      ...(current.groups ? { groups: pruneGroupMembers(current.groups, targetIds) } : {}) }));
    const remaining = nodes.filter((activity) => !targetIds.has(activity.id));
    setSelected(remaining[0]?.id || ""); setSelectedIds(remaining[0] ? [remaining[0].id] : []); setSelectedEdge(null); setSelectedResource(null);
  };
  const deleteSelectedTransition = async () => {
    if (!edge || taskReadOnly()) return;
    const sourceName = byId[edge.source]?.name || "source activity";
    const targetName = byId[edge.target]?.name || "target activity";
    const { transitionDeleteReferences } = await import("./deleteReferences");
    const affected = transitionDeleteReferences(project, task.id, edge.id);
    if (!await askToDelete({ title: `Delete the transition from “${sourceName}” to “${targetName}”?`, message: "Undo (Ctrl+Z) restores it.",
      references: affected, consequence: "These activities no longer run, or no longer receive the data they use.", onOpen: openDeleteReference })) return;
    mutateTask((current) => ({ ...current, transitions: current.transitions.filter((transition) => transition.id !== edge.id) }));
    setSelectedEdge(null);
    setSelected(nodes[0]?.id || ""); setSelectedIds(nodes[0] ? [nodes[0].id] : []);
    setSelectedResource(null);
  };
  const alignSelection = (axis: "vertical" | "horizontal") => {
    const chosen = nodes.filter((item) => selectedIds.includes(item.id));
    if (chosen.length < 2) { setLogs([{ level: "WARN", message: "Select at least two activities with Ctrl/Shift-click before aligning." }]); return; }
    const ordered = [...chosen].sort((left, right) => axis === "vertical" ? left.position.y - right.position.y || left.position.x - right.position.x : left.position.x - right.position.x || left.position.y - right.position.y);
    const anchorX = Math.min(...chosen.map((item) => item.position.x)), anchorY = Math.min(...chosen.map((item) => item.position.y));
    const arranged = Object.fromEntries(ordered.map((item, index) => [item.id, axis === "vertical" ? { x: anchorX, y: anchorY + index * 125 } : { x: anchorX + index * 180, y: anchorY }]));
    mutateTask((current) => ({ ...current, activities: current.activities.map((item) => arranged[item.id] ? { ...item, position: arranged[item.id] } : item) }));
    setLogs([{ level: "INFO", message: `Arranged ${chosen.length} activities in a ${axis === "vertical" ? "vertical column" : "horizontal row"}.` }]);
  };
  const moveSelection = (dx: number, dy: number) => mutateTask(current => {
    const moving = current.activities.filter(item => selectedIds.includes(item.id));
    if (!moving.length) return current;
    const positions = movedTogether(Object.fromEntries(moving.map(item => [item.id, item.position])), dx, dy);
    return { ...current, activities: current.activities.map(item => positions[item.id] ? { ...item, position: positions[item.id] } : item) };
  });
  const selectConnected = (direction: "following" | "previous") => {
    const ids = connectedActivities(edges, selectedIds, direction).filter(id => byId[id]), added = ids.length - selectedIds.length;
    if (!selectedIds.length) { setLogs([{ level: "WARN", message: "Select an activity first." }]); return; }
    setSelectedIds(ids); setSelectedEdge(null); setSelectedResource(null);
    setLogs([{ level: "INFO", message: added ? `Selected ${ids.length} activities.` : `There is no ${direction} activity.` }]);
  };
  const copySelection = () => {
    const activities = nodes.filter((item) => selectedIds.includes(item.id));
    if (!activities.length) { setLogs([{ level: "WARN", message: "Select one or more activities to copy." }]); return; }
    const ids = new Set(activities.map((item) => item.id));
    const groups = groupsWithinSelection(task.groups || [], ids);
    activityClipboard.current = { activities: structuredClone(activities), transitions: structuredClone(edges.filter((item) => ids.has(item.source) && ids.has(item.target))), groups: structuredClone(groups), source: pasteSource(project.id, project) };
    setLogs([{ level: "INFO", message: `Copied ${activities.length} activit${activities.length === 1 ? "y" : "ies"}${groups.length ? ` and ${groups.length} loop${groups.length === 1 ? "" : "s"}` : ""}.` }]);
  };
  const pasteSelection = () => insertActivities(activityClipboard.current);
  const insertActivities = (copied: ActivityClipboard | null, snippet = "") => {
    if (taskReadOnly()) return;
    if (!copied?.activities.length) { setLogs([{ level: "WARN", message: "The Studio activity clipboard is empty." }]); return; }
    const { value: clipboard, missing } = pasteInto(copied, project);
    if (clipboard.activities.some(isEventActivity) && nodes.some(isEventActivity)) { setLogs([{ level: "WARN", message: `${snippet ? "Insert" : "Paste"} blocked: a Task can contain only one event activity. Copy downstream activities without the starter/event.` }]); return; }
    if (snippet) {
      // A snippet keeps its internal wiring: references between its own activities follow the new ids.
      const used = new Set(nodes.map((activity) => String(activity.name || "").trim().toLowerCase()).filter(Boolean));
      const ids: Record<string, string> = {};
      clipboard.activities.forEach((item) => { ids[item.id] = uniqueActivityName(activityReferenceName(item.name), used); });
      const now = Date.now();
      const left = Math.min(...clipboard.activities.map(item => item.position.x)), top = Math.min(...clipboard.activities.map(item => item.position.y));
      const anchorX = Math.max(0, ...nodes.map(item => item.position.x)) + (nodes.length ? 220 : 80), anchorY = nodes.length ? Math.min(...nodes.map(item => item.position.y)) : 80;
      const inserted = clipboard.activities.map((item) => ({ ...structuredClone(item), id: ids[item.id], name: ids[item.id], config: rewriteReferences(structuredClone(item.config), ids),
        position: { x: anchorX + item.position.x - left, y: anchorY + item.position.y - top } }));
      const insertedEdges = clipboard.transitions.filter(item => ids[item.source] && ids[item.target]).map((item, index) => ({ ...structuredClone(item),
        id: `edge-${now}-${index}`, condition: rewriteReferences(structuredClone(item.condition), ids), bw_xpath: rewriteBwEdgeVariables(item, ids), source: ids[item.source], target: ids[item.target] }));
      const loopNames = new Set((task.groups || []).map(group => group.name.trim().toLowerCase()));
      const insertedGroups = pasteGroups(clipboard.groups || [], ids, (_group, index) => `group-${now}-${index}`)
        .map(group => ({ ...group, name: uniqueActivityName(group.name, loopNames, "Loop"), config: rewriteReferences(group.config, ids) }));
      mutateTask((current) => ({ ...current, activities: [...current.activities, ...inserted], transitions: [...current.transitions, ...insertedEdges],
        ...(insertedGroups.length ? { groups: [...(current.groups || []), ...insertedGroups] } : {}) }));
      setSelected(inserted[0].id); setSelectedIds(inserted.map((item) => item.id)); setSelectedEdge(null); setSelectedResource(null);
      setLogs([{ level: "INFO", message: `Inserted snippet “${snippet}”: ${inserted.length} activit${inserted.length === 1 ? "y" : "ies"} with new ids. Connect it to the flow, then review its connections and properties.` }]);
      return;
    }
    const now = Date.now(), idMap: Record<string, string> = {}, usedActivityNames = new Set(nodes.map((activity) => String(activity.name || "").trim().toLowerCase()).filter(Boolean));
    clipboard.activities.forEach((item) => { idMap[item.id] = uniqueActivityName(activityReferenceName(clipboard.cut ? item.name : `${item.name}-Copy`), usedActivityNames); });
    // References between the copied activities follow the copies, and a repeated paste does not cover the previous one.
    const offset = pasteOffset(clipboard.activities, nodes);
    const usedGroupNames = new Set((task.groups || []).map(group => group.name.trim().toLowerCase()));
    const pasted = clipboard.activities.map((item) => ({ ...structuredClone(item), id: idMap[item.id], name: idMap[item.id], config: rewriteReferences(structuredClone(item.config), idMap), position: { x: item.position.x + offset, y: item.position.y + offset } }));
    const pastedEdges = clipboard.transitions.map((item, index) => ({ ...structuredClone(item), id: `edge-${now}-${index}`, condition: rewriteReferences(item.condition, idMap), bw_xpath: rewriteBwEdgeVariables(item, idMap), source: idMap[item.source], target: idMap[item.target] }));
    const pastedGroups = pasteGroups(clipboard.groups || [], idMap, (_group, index) => `group-${now}-${index}`, offset)
      .map(group => ({ ...group, name: uniqueActivityName(group.name, usedGroupNames, "Loop"), config: rewriteReferences(group.config, idMap) }));
    mutateTask((current) => ({ ...current, activities: [...current.activities, ...pasted], transitions: [...current.transitions, ...pastedEdges],
      ...(pastedGroups.length ? { groups: [...(current.groups || []), ...pastedGroups] } : {}) }));
    setSelected(pasted[0].id); setSelectedIds(pasted.map((item) => item.id)); setSelectedEdge(null); setSelectedResource(null);
    const done = `Pasted ${pasted.length} activit${pasted.length === 1 ? "y" : "ies"} with internal transitions${pastedGroups.length ? ` and ${pastedGroups.length} loop${pastedGroups.length === 1 ? "" : "s"}` : ""}.`;
    if (missing.length) explorerWarning(`${done} This project does not have: ${missing.join(", ")}. Add them, or select replacements in the pasted activities.`);
    else setLogs([{ level: "INFO", message: done }]);
  };
  const cutSelection = () => {
    if (taskReadOnly()) return;
    copySelection();
    // Cut activities keep their names when pasted, so references to them still work.
    if (selectedIds.length && activityClipboard.current) activityClipboard.current.cut = true;
    void deleteSelectedActivity(true);
  };
  const showValidation = (issues: ValidationIssue[], target?: Task) => {
    const title = target ? `Validate Task · ${target.name}` : `Validate Project · ${project.name}`;
    setValidation({ projectId: project.id, taskId: target?.id, title, issues, open: true });
    return title;
  };
  const runValidation = (scope: "task" | "project", taskId = task.id) => {
    const target = scope === "task" ? project.tasks.find(item => item.id === taskId && !item.library_origin) : undefined;
    const issues = target ? validateTaskDefinition(project, target) : validateProjectDefinition(project);
    const title = showValidation(issues, target);
    setLogs([{ level: issues.some((item) => item.severity === "error") ? "ERROR" : issues.length ? "WARN" : "INFO", message: issues.length ? `${title}: ${issues.length} finding${issues.length === 1 ? "" : "s"}.` : `${title}: no errors or missing mappings.` }]);
  };
  const currentValidation = validation?.projectId === project.id ? validation : null;
  const currentSampleWarnings = sampleWarnings?.projectId === project.id ? sampleWarnings : null;
  const refreshValidation = () => currentValidation?.taskId
    ? runValidation("task", currentValidation.taskId)
    : runValidation("project");
  const closeValidation = () => setValidation(current => current && { ...current, open: false });
  const findingLocation = ({ taskId, activityId, target }: ValidationIssue) => {
    if (target?.kind === "properties") return `${target.id}.properties`;
    if (target?.kind === "packaging") return "Packaging";
    if (target?.kind === "application") return "Application name";
    if (target?.kind === "resource" || target?.kind === "schema") return navigationLabel({ kind: target.kind, id: target.id });
    if (!taskId) return;
    if (target?.kind === "group") {
      const label = navigationLabel({ kind: "task", id: taskId }), loop = project.tasks.find(item => item.id === taskId)?.groups?.find(item => item.id === target.id);
      return label && loop && `${label} / ${loop.name}`;
    }
    if (target?.kind === "transition") {
      const owner = project.tasks.find(item => item.id === taskId);
      const edge = owner?.transitions.find(item => item.id === target.id);
      const label = navigationLabel({ kind: "task", id: taskId });
      if (!edge || !label) return;
      const source = owner?.activities.find(item => item.id === edge.source)?.name ?? edge.source;
      const destination = owner?.activities.find(item => item.id === edge.target)?.name ?? edge.target;
      return `${label} / ${source} → ${destination}`;
    }
    return navigationLabel({ kind: "task", id: taskId, activityId }) ?? navigationLabel({ kind: "task", id: taskId });
  };
  const openInputMapping = (taskId: string, activityId?: string, field?: InputTarget) => {
    setConfigHidden(false);
    selectTask(taskId, activityId);
    setActiveTab("input");
    if (activityId && field) {
      const request = { ...field, projectId: project.id, taskId, activityId,
        handled: () => setInputTarget(current => current === request ? null : current) };
      setInputTarget(request);
    }
  };
  const openTransitionConfiguration = (taskId: string, edgeId: string) => {
    setConfigHidden(false);
    selectTask(taskId);
    setSelectedEdge(edgeId);
    setSelected("");
    setSelectedIds([]);
    setExecutionPanelOpen(false);
    setMonitorMode("normal");
    setActiveTab("configuration");
  };
  const openFinding = ({ taskId, activityId, target }: ValidationIssue) => {
    setConfigHidden(false);
    closeValidation();
    if (target?.kind === "properties") setPropertyEditor(target.id);
    else if (target?.kind === "packaging") setPackageOpen(true);
    else if (target?.kind === "application") setRenameOpen(true);
    else if (target?.kind === "resource" || target?.kind === "schema") navigateTo({ kind: target.kind, id: target.id });
    else if (taskId && target?.kind === "input") openInputMapping(taskId, activityId, target.field);
    else if (taskId && target?.kind === "group") openSearchLocation({ kind: "group", taskId, id: target.id });
    else if (taskId && target?.kind === "transition") openTransitionConfiguration(taskId, target.id);
    else if (taskId) selectTask(taskId, activityId);
  };
  const newProject = (requestedName?: string) => {
    if (typeof requestedName !== "string") { setCreateName("project"); return; }
    const name = studioObjectName(requestedName);
    if (!name) return;
    const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "project";
    const id = `${base}-${newStudioId()}`;
    const next = structuredClone(initial);
    next.id = id; next.name = name; next.description = ""; next.resources = []; next.schemas = []; next.custom_functions = []; next.properties = structuredClone(envs); next.packaging = { ...next.packaging, artifact_name: base }; next.tasks = [newSubtask()]; next.active_task_id = "main";
    workspace.open({ project: next, saved: false, message: `Created new project ${name}.` });
  };
  const removeSelection = useLatestCallback((event: KeyboardEvent) => {
    if (event.key !== "Delete" && event.key !== "Backspace") return;
    if (eventBelongsToEditableControl(event) || visibleStudioElement(".viewport-modal-layer")) return;
    if (!node && !edge) return;
    event.preventDefault();
    if (edge) void deleteSelectedTransition();
    else void deleteSelectedActivity();
  });
  useEffect(() => {
    window.addEventListener("keydown", removeSelection);
    return () => window.removeEventListener("keydown", removeSelection);
  }, [removeSelection]);
  const shortcuts = useLatestCallback((event: KeyboardEvent) => {
    if (!closed && !event.repeat && (event.ctrlKey || event.metaKey) && !event.altKey && event.shiftKey &&
        event.key.toLowerCase() === "p" && !visibleStudioElement(".viewport-modal-layer")) {
      event.preventDefault();
      setMenu(null);
      setCommandsOpen(true);
      return;
    }
    if (!closed && (event.ctrlKey || event.metaKey) && event.shiftKey && event.key.toLowerCase() === "f" &&
        !visibleStudioElement(".viewport-modal-layer")) {
      event.preventDefault();
      setMenu(null);
      setProjectSearch({});
      return;
    }
    if (closed || eventBelongsToEditableControl(event) || visibleStudioElement(".viewport-modal-layer")) return;
    if (event.ctrlKey || event.metaKey) {
      const key = event.key.toLowerCase();
      // Text selected outside the canvas, such as a log message, is copied as text.
      const text = window.getSelection();
      if (key === "c" && text?.toString().trim() && !text.anchorNode?.parentElement?.closest(".canvas")) return;
      if (key === "a") { event.preventDefault(); setSelectedIds(nodes.map((item) => item.id)); if (nodes[0]) setSelected(nodes[0].id); setSelectedEdge(null); setSelectedResource(null); }
      else if (key === "c") { event.preventDefault(); copySelection(); }
      else if (key === "x") { event.preventDefault(); cutSelection(); }
      else if (key === "v") { event.preventDefault(); pasteSelection(); }
      return;
    }
    const step = !event.altKey && !event.defaultPrevented && selectedIds.length && editorOpen && !task.library_origin && arrowStep(event.key, event.shiftKey);
    const focus = document.activeElement;
    // The arrow keys belong to a menu, tab or list that has the focus.
    if (step && (!focus || focus === document.body || focus.closest(".canvas"))) { event.preventDefault(); moveSelection(...step); }
  });
  useEffect(() => {
    window.addEventListener("keydown", shortcuts);
    return () => window.removeEventListener("keydown", shortcuts);
  }, [shortcuts]);
  const projectFilename = (extension: string) => `${project.name.replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^-|-$/g, "") || project.id}.${extension}`;
  const applyApiBlueprint = async (plan: any) => {
    const folder=packagePath(plan.packagePath);
    const object_packages={...project.object_packages,
      tasks:[...new Set([...(project.object_packages?.tasks||[]),folder])],
      resources:[...new Set([...(project.object_packages?.resources||[]),folder])]};
    const next=seedAddedProtocols(project, normalizeProject({...project,object_packages,resources:[...project.resources,plan.resource],tasks:[...project.tasks,...plan.tasks],active_task_id:plan.tasks[0].id}));
    const response=await putProjectExplicit(project.id,JSON.stringify(next));
    const output=await response.json();
    if(!response.ok)throw new Error(typeof output.detail==="string"?output.detail:JSON.stringify(output.detail||"Unable to save API tasks"));
    const saved=normalizeProject(output);savedProjectSnapshot.current=JSON.stringify(saved);writer.stored={id:saved.id,body:JSON.stringify(saved)};setProject(saved);
    const first=saved.tasks.find(item=>item.id===plan.tasks[0].id)?.activities[0]?.id||"";
    setOpenTaskIds(current=>[...new Set([...current,plan.tasks[0].id])]);setSelected(first);setSelectedIds(first?[first]:[]);setSelectedEdge(null);setSelectedResource(null);
  };
  const hostApiBlueprint = async (taskId:string, warnings: string[] = []) => {
    const attempt = ++executionAttempt.current;
    setLaunchingExecutionMode("run");
    selectedBatchTask.current = ""; setExecutionBatch(null);
    selectTask(taskId); setAutoExecutionPanel(true); setExecutionPanelOpen(true); setMonitorMode("normal");
    setDebugState(null); setRuntimeState({status:"starting"}); setBusy(true);
    setLogs([{level:"INFO",kind:"runtime",message:"Starting API host…"}]);setEndpoints([]);setExecutionOutputs({});
    try {
      setExecutionEnvironment(project.active_environment);
      const response=await fetch(`/api/projects/${project.id}/run`,{method:"POST",headers:{"content-type":"application/json"},body:JSON.stringify({task_id:taskId,environment:project.active_environment,input:{}})});
      const output=await response.json();
      if (attempt !== executionAttempt.current) throw new Error("API hosting was interrupted. The saved API tasks are available to run again.");
      if(!response.ok)throw new Error(typeof output.detail==="string"?output.detail:JSON.stringify(output.detail||"API hosting failed"));
      setLogs([...(output.logs||[]), ...warnings.map(message => ({level:"WARN",kind:"runtime",message}))]);setEndpoints(output.endpoints||[]);setExecutionOutputs(output.activity_outputs||{});setRuntimeState(output);
      return output;
    } catch(error) {
      if (attempt === executionAttempt.current) {
        const entries=[{level:"ERROR",kind:"runtime",message:String(error)}];
        setLogs(entries);setRuntimeState({status:"failed",logs:entries});
      }
      throw error;
    } finally {if (attempt === executionAttempt.current) setBusy(false);}
  };
  const persistProject = async (markSaved = !projectSaveLocation.current) => {
    autosave.cancel();
    const saving = latestProject.current;
    const response = await putProjectExplicit(saving.id, JSON.stringify(normalizeProject(saving)));
    const contentType = response.headers.get("content-type") || "";
    if (!contentType.includes("application/json")) throw new Error(`The project API returned ${contentType || "a non-JSON response"} instead of project JSON (HTTP ${response.status}). Verify the MINA runtime serving ${window.location.origin}/api is running.`);
    const output = await response.json();
    if (!response.ok) throw new Error(typeof output.detail === "string" ? output.detail : String(output.detail?.message || `Project save failed (HTTP ${response.status}).`));
    setAutosaveError("");
    const normalized = normalizeProject(output);
    const snapshot = JSON.stringify(normalized);
    if (markSaved) savedProjectSnapshot.current = snapshot;
    writer.stored = { id: normalized.id, body: snapshot };
    setProject(current => current === saving ? normalized : current);
    return output;
  };
  const fetchProjectFile = async (format: "package" | "json") => {
    const response = await fetch(`/api/projects/${project.id}/${format === "package" ? "export" : "json"}`, { headers: { accept: format === "package" ? "application/zip" : "application/json" } });
    const contentType = response.headers.get("content-type") || "";
    if (!response.ok) throw new Error(`Project ${format === "package" ? "export" : "JSON save"} failed (${response.status}).`);
    if (contentType.includes("text/html")) throw new Error("The server returned the Studio HTML page instead of a project file.");
    if (format === "package" && !contentType.includes("zip") && !contentType.includes("octet-stream")) throw new Error(`Unexpected export type: ${contentType || "unknown"}`);
    if (format === "json" && !contentType.includes("json")) throw new Error(`Unexpected project JSON type: ${contentType || "unknown"}`);
    return response.blob();
  };
  const browserDownload = (blob: Blob, filename: string) => {
    const url = URL.createObjectURL(blob), anchor = document.createElement("a");
    anchor.href = url; anchor.download = filename; document.body.appendChild(anchor); anchor.click(); anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
  };
  const saveProjectFile = async (format: "package" | "json", extensionOverride?: string) => {
    const extension = extensionOverride || (format === "package" ? "mpackage" : "json");
    const filename = projectFilename(extension);
    const mime = format === "package" ? "application/zip" : "application/json";
    const description = format === "package" ? "MINA Project" : "MINA Project JSON";
    setWorkStatus("Exporting project…");
    try {
      const picker = (window as any).showSaveFilePicker;
      let handle: FileSystemFileHandle | undefined;
      if (!window.minaDesktop && picker) {
        try { handle = await picker.call(window, { suggestedName: filename, types: [{ description, accept: { [mime]: [`.${extension}`] } }] }); }
        catch (failure) {
          if (!(failure instanceof DOMException) || !["SecurityError", "NotAllowedError"].includes(failure.name)) throw failure;
        }
      }
      await persistProject(false);
      const blob = await fetchProjectFile(format);
      if (window.minaDesktop) {
        const filePath = await window.minaDesktop.saveFile({ filename, bytes: new Uint8Array(await blob.arrayBuffer()), filters: [{ name: description, extensions: [extension] }] });
        if (!filePath) { setLogs([{ level: "INFO", message: "Project file save cancelled." }]); return; }
        setLogs([{ level: "INFO", message: `Exported complete project to ${filePath}.` }]);
      } else if (handle) {
        const writable = await handle.createWritable(); await writable.write(blob); await writable.close();
        setLogs([{ level: "INFO", message: `Exported complete project to ${handle.name}.` }]);
      } else {
        browserDownload(blob, filename);
        setLogs([{ level: "INFO", message: `Exported complete project as ${filename}.` }]);
      }
    } catch (error: any) {
      if (error?.name === "AbortError") { setLogs([{ level: "INFO", message: "Project file save cancelled." }]); return; }
      setLogs([{ level: "ERROR", message: error?.message || "Project file save failed" }]);
    } finally { setWorkStatus(""); }
  };
  const writeProjectFolder = async (projectView: Project, destination?: string | FileSystemDirectoryHandle, keepLock = true) => {
    const saved: Project = {...projectView, tasks: projectView.tasks.filter((item: Task) => !item.library_origin),
      resources: projectView.resources.filter((item: any) => !item.library_origin),
      schemas: projectView.schemas.filter((item: any) => !item.library_origin)};
    const folderName = projectFilename("").replace(/\.$/, "");
    if (window.minaDesktop) {
      // keepLock: this folder becomes the project's location (Save); Export only locks while writing.
      return window.minaDesktop.saveProjectFolder({ path: typeof destination === "string" ? destination : undefined, folderName, project: saved, keepLock });
    }
    if (!destination || typeof destination === "string") throw new Error("Choose a browser folder for the project.");
    const folder = destination;
    const write = async (parts: string[], value: string | Uint8Array<ArrayBuffer>) => {
      let directory = folder;
      for (const part of parts.slice(0, -1)) directory = await directory.getDirectoryHandle(part, { create: true });
      const file = await directory.getFileHandle(parts[parts.length - 1], { create: true }), writable = await file.createWritable();
      await writable.write(value); await writable.close();
    };
    const taskPaths = saved.tasks.map((item: any) => `tasks/${item.id}.json`);
    const resourcePaths = saved.resources.map((item: any) => `resources/connections/${item.id}.json`);
    const schemaPathsSeen = new Set<string>(), repeatedPaths = new Set<string>();
    for (const item of saved.schemas) {
      const key = (item.source_path || item.name).toLowerCase();
      if (schemaPathsSeen.has(key)) repeatedPaths.add(key);
      schemaPathsSeen.add(key);
    }
    const schemaParts = saved.schemas.map(item => {
      const source = item.source_path || item.name;
      const parts = (repeatedPaths.has(source.toLowerCase()) ? (item.package_path || "Default") + "/" + source : source).split("/");
      if (parts.some(part => !part || part === "." || part === ".." || /[\\:]/.test(part))) throw new Error(`Invalid schema path: ${item.name}`);
      return ["schemas", ...parts];
    });
    const schemaPaths = schemaParts.map(parts => parts.join("/"));
    const pathsWithMetadata = schemaPaths.flatMap(path => [path.toLowerCase(), `${path.toLowerCase()}.meta.json`]);
    const propertyPaths = Object.keys(saved.properties).map((environment) => `properties/${environment}.json`);
    const filePaths = (saved.files || []).map(item => `resources/${item.folder}/${item.name}`);
    const paths = [...pathsWithMetadata, ...taskPaths, ...resourcePaths, ...propertyPaths, ...filePaths];
    if (new Set(paths.map(path => path.toLowerCase())).size !== paths.length)
      throw new Error("Two project objects resolve to the same folder file name.");
    const testFiles = (await import("./projectFolder")).testSuiteFiles(saved.test_suites);
    await folder.getDirectoryHandle("tests", { create: true }); // every project has a Tests folder
    for (const path of fileFolders(saved)) { // and a Files folder
      let directory = folder;
      for (const part of ["resources", ...path.split("/")]) directory = await directory.getDirectoryHandle(part, { create: true });
    }
    await Promise.all((saved.files || []).map((item, index) => write(filePaths[index].split("/"), fileBytes(item))));
    await Promise.all(testFiles.map(item => write(item.path.split("/"), JSON.stringify(item.content, null, 2))));
    const metadata: any = { ...saved, tasks: undefined, resources: undefined, schemas: undefined, properties: undefined, packaging: undefined, process: undefined, test_suites: undefined, files: undefined, layout: { version: 1, tests: testFiles.map(item => item.path), files: filePaths, tasks: taskPaths, resources: resourcePaths, schemas: schemaPaths, properties: propertyPaths, packaging: "packaging/packaging.json" } };
    await Promise.all(saved.tasks.map((item: any) => write(["tasks", `${item.id}.json`], JSON.stringify(item, null, 2))));
    await Promise.all(saved.resources.map((item: any) => write(["resources", "connections", `${item.id}.json`], JSON.stringify(item, null, 2))));
    await Promise.all(saved.schemas.map(async (item, index) => {
      const parts = schemaParts[index];
      const { id, name, source_path, package_path, sample } = item;
      await write(parts, item.content || "");
      await write([...parts.slice(0, -1), `${parts[parts.length - 1]}.meta.json`],
        JSON.stringify({ id, name, source_path, package_path, ...(sample === true ? { sample: true } : {}) }, null, 2));
    }));
    await Promise.all(Object.entries(saved.properties).map(([environment, values]) => write(["properties", `${environment}.json`], JSON.stringify({ environment, values }, null, 2))));
    await write(["packaging", "packaging.json"], JSON.stringify(saved.packaging, null, 2));
    await write(["project.json"], JSON.stringify(metadata, null, 2));
    return folder.name;
  };
  const rememberProjectLocation = (projectId: string, location: ProjectSaveLocation) => {
    if (typeof location.destination === "string") localStorage.setItem(`mina-project-save-location:${projectId}`, JSON.stringify(location));
  };
  const save = async () => {
    setWorkStatus("Saving project…");
    try {
      const location = projectSaveLocation.current;
      const useFolder = location?.format === "folder" || (!location && window.minaDesktop && entry?.saved === false);
      if (location && typeof location.destination !== "string") {
        const handle = location.destination as FileSystemHandle & {requestPermission?: (options: {mode: "readwrite"}) => Promise<PermissionState>};
        if (handle.requestPermission && await handle.requestPermission({mode: "readwrite"}) !== "granted") {
          throw new Error("Studio needs write permission to save to the original project location.");
        }
      }
      const saved = await persistProject(!location && !useFolder);
      let label = "the Studio workspace";
      if (useFolder) {
        const folder = await writeProjectFolder(saved, location?.format === "folder" ? location.destination : undefined);
        if (!folder) { setLogs([{ level: "INFO", message: "Project save cancelled." }]); return false; }
        label = folder;
        // Desktop confirms a remembered folder from an earlier session with a
        // folder dialog; keep whichever folder the user chose.
        if (location && typeof location.destination === "string" && location.destination !== folder) {
          releaseProjectLocation(location);
          projectSaveLocation.current = { ...location, destination: folder };
          rememberProjectLocation(saved.id, projectSaveLocation.current);
        }
        if (!location) {
          projectSaveLocation.current = { format: "folder", destination: folder };
          rememberProjectLocation(saved.id, projectSaveLocation.current);
        }
      } else if (location) {
        const blob = await fetchProjectFile(location.format);
        const destination = location.destination;
        if (typeof destination === "string") {
          // Desktop writes directly only to a file chosen through a native
          // dialog in this session; otherwise it asks to confirm the location.
          const path = await window.minaDesktop?.saveFile({ path: destination, filename: location.filename, bytes: new Uint8Array(await blob.arrayBuffer()) });
          if (!path) { setLogs([{ level: "INFO", message: "Project save cancelled." }]); return false; }
          if (path !== destination) {
            releaseProjectLocation(location);
            projectSaveLocation.current = { ...location, destination: path };
            await lockProjectLocation(projectSaveLocation.current);
            rememberProjectLocation(saved.id, projectSaveLocation.current);
          }
          label = path;
        } else {
          const writable = await destination.createWritable();
          await writable.write(blob);
          await writable.close();
          label = destination.name;
        }
      }
      savedProjectSnapshot.current = JSON.stringify(normalizeProject(saved));
      setLogs([{ level: "INFO", message: `Saved project to ${label}.` }]);
      return true;
    } catch (error: any) {
      if (error?.name !== "AbortError") setLogs([{ level: "ERROR", message: desktopErrorMessage(error, "Project save failed") }]);
      return false;
    } finally { setWorkStatus(""); }
  };
  const exportProjectFolder = async () => {
    const picker = (window as any).showDirectoryPicker;
    if (!window.minaDesktop && !picker) { await saveProjectFile("package"); return; }
    setWorkStatus("Exporting project folder…");
    try {
      let folder: FileSystemDirectoryHandle | undefined;
      if (!window.minaDesktop) {
        const parent: FileSystemDirectoryHandle = await picker.call(window, { mode: "readwrite" });
        folder = await parent.getDirectoryHandle(projectFilename("").replace(/\.$/, ""), { create: true });
      }
      const path = await writeProjectFolder(await persistProject(false), folder, false);
      if (path) setLogs([{ level: "INFO", message: `Exported project folder to ${path}.` }]);
    } catch (error: any) {
      if (error?.name !== "AbortError") setLogs([{ level: "ERROR", message: error?.message || "Project folder export failed" }]);
    } finally { setWorkStatus(""); }
  };
  const exportProject = () => saveProjectFile("package");
  const saveJsonFile = () => saveProjectFile("json");
  const validatePackage = async (settings: Record<string, any>, action: "Package" | "Deployment") => {
    let scope: PackageValidationScope | undefined;
    if (savedArchiveFormat(settings.format).id === "python-engine") {
      const response = await fetch(`/api/projects/${project.id}/package/scope`, {
        method: "POST", headers: {"content-type": "application/json"}, body: JSON.stringify({
          project, starterTaskIds: settings.starterTaskIds,
          environments: settings.environments?.length ? settings.environments : [settings.environment || project.active_environment],
        }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not resolve the Python package task scope.");
      scope = result;
    }
    const issues = validateProjectDefinition(project, scope);
    const count = issues.filter(item => item.severity === "error").length;
    if (count) {
      showValidation(issues);
      throw new Error(`${action} blocked by ${count} ${scope ? "selected package" : "project"} validation error${count === 1 ? "" : "s"}.`);
    }
  };
  // Connection credentials and workstation paths belong only to the current operation.
  const deploymentProject = (settings: Record<string, any>, selectedFormat: string) => {
    const persistedSettings = { ...settings };
    for (const key of ["secretsText", "controlPlaneUrl", "caCertificatePath", "outputPath"]) {
      delete persistedSettings[key];
    }
    return {
      ...project,
      tasks: project.tasks.map(task => ({
        ...task,
        activities: task.activities.map(node => ({
          ...node,
          config: {
            ...node.config,
            inputMappingTypes: activityInputMappingTypes(node, task, project.tasks, project.schemas, project.resources, project.shared_variables),
          },
        })),
      })),
      packaging: { ...project.packaging, ...persistedSettings, format: selectedFormat },
    };
  };
  const buildDeploymentPackage = async (settings: Record<string, any>) => {
    setWorkStatus("Validating and building deployment package…");
    try {
      await validatePackage(settings, "Package");
      const { outputPath, format: requestedFormat } = settings;
      const selectedFormat = savedArchiveFormat(requestedFormat).id;
      const next = deploymentProject(settings, selectedFormat);
      const saved = await putProjectExplicit(project.id, JSON.stringify(next));
      if (!saved.ok) { const detail = await saved.json().catch(() => ({})); throw new Error(errorText(detail, `Unable to save packaging configuration (HTTP ${saved.status}).`)); }
      setProject(normalizeProject(await saved.json()));
      const selectedEnvironments = settings.environments?.length ? settings.environments : [settings.environment || project.active_environment];
      const query = new URLSearchParams({ target: settings.target, environments: selectedEnvironments.join(","), starters: (settings.starterTaskIds || []).join(","), archive: settings.format, artifacts: settings.format.startsWith("python") ? "" : settings.artifacts.join(",") });
      const response = await fetch(`/api/projects/${project.id}/package?${query}`);
      if (!response.ok) { const detail = await response.json().catch(() => ({})); throw new Error(errorText(detail, `Package generation failed (HTTP ${response.status}). Check the project log for details.`)); }
      const blob = await response.blob(), disposition = response.headers.get("content-disposition") || "";
      const filename = disposition.match(/filename="?([^";]+)"?/i)?.[1] || archiveName(settings.artifact_name, settings.version, settings.target, settings.format);
      if (window.minaDesktop) {
        const filePath = await window.minaDesktop.saveFile({ path: outputPath?.trim() || undefined, filename, bytes: new Uint8Array(await blob.arrayBuffer()), filters: [{ name: "MINA Deployment Package", extensions: [filename.endsWith(".tar.gz") ? "tar.gz" : filename.split(".").pop() || "mpkg"] }] });
        if (!filePath) return;
        setLogs([{ level: "INFO", message: `Created ${settings.target} deployment package: ${filePath}` }]);
      } else browserDownload(blob, filename);
      setPackageOpen(false);
    } catch (error: any) {
      setLogs([{ level: "ERROR", kind: "packaging", message: error?.message || "Package generation failed" }]);
      throw error;
    } finally { setWorkStatus(""); }
  };
  const deployDeploymentPackage = async (settings: Record<string, any>) => {
    setWorkStatus("Packaging and deploying to the Sandbox…");
    try {
      await validatePackage({ ...settings, environments: [settings.sandboxProfile] }, "Deployment");
      let secrets: Record<string, string> = {};
      try { secrets = settings.secretsText?.trim() ? JSON.parse(settings.secretsText) : {}; }
      catch { throw new Error("Deployment secrets must be a JSON object of property names and values."); }
      if (!secrets || Array.isArray(secrets) || typeof secrets !== "object" || Object.values(secrets).some(value => typeof value !== "string")) throw new Error("Deployment secrets must be a JSON object with text values.");
      const next = deploymentProject(settings, savedArchiveFormat(settings.format).id);
      const saved = await putProjectExplicit(project.id, JSON.stringify(next));
      if (!saved.ok) throw new Error("Unable to save packaging configuration.");
      setProject(normalizeProject(await saved.json()));
      const response = await fetch(`/api/projects/${project.id}/package/deploy`, {
        method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({
          environment: settings.sandboxProfile, starterTaskIds: settings.starterTaskIds, archive: settings.format, controlPlaneUrl: settings.controlPlaneUrl,
          verifyTls: settings.verifyTls, caCertificatePath: settings.caCertificatePath, instances: settings.sandboxInstances, secrets, start: !!settings.sandboxStart,
        }),
      });
      const result = await response.json().catch(() => ({}));
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Sandbox deployment failed.");
      setLogs([{ level: "INFO", message: `${result.archiveName} deployed to ${result.sandbox}${result.replaced ? ", replacing the previous version" : ""}; ${result.deployment?.application || "the application"} is ${result.deployment?.state || "submitted"}.` }]);
      setPackageOpen(false);
    } catch (error: any) {
      setLogs([{ level: "ERROR", message: error?.message || "Sandbox deployment failed" }]);
      throw error;
    } finally { setWorkStatus(""); }
  };
  const openExecutionSetup = (mode: SetupMode, taskId = editorOpen ? project.active_task_id : "") => {
    if (executionActive) return;
    setLaunchTaskId(taskId);
    setLaunchMode(mode);
  };
  const checkSubtaskInput = async (taskId: string, input?: unknown, format?: SubtaskInputFormat, signal?: AbortSignal) => {
    if (input === undefined) await persistProject();
    const response = await fetch(`/api/projects/${encodeURIComponent(project.id)}/tasks/${encodeURIComponent(taskId)}/test-input`, {
      method: "POST", headers: {"content-type": "application/json"}, signal,
      body: JSON.stringify({input, input_format: format === "xml" ? format : undefined}),
    });
    const result = await response.json();
    if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not validate Start input.");
    return result;
  };
  const runRequest = (taskId: string, environment: string, launch?: LaunchOptions) => ({
    input: launch ? launch.input : {}, environment, task_id: taskId, retain_history_input: launch?.retainHistoryInput ?? false,
    ...(launch?.testSubtask ? {test_subtask: true, input_format: launch.inputFormat === "xml" ? "xml" : undefined} : {}),
    ...(launch?.taskProperties ? {task_properties: launch.taskProperties} : {}),
  });
  const debugRequest = (taskId: string, environment: string, testMode: boolean, launch?: LaunchOptions) => ({
    input: launch?.input ?? {}, environment, task_id: taskId,
    breakpoint_rules: breakpointRules.filter(rule => project.tasks.some(item => item.id === rule.task_id && item.activities.some(node => node.id === rule.activity_id))),
    test_mode: launch?.debugTestMode ?? (testMode || !!launch), pause_at_entry: launch?.pauseAtEntry ?? !!launch,
    retain_history_input: launch?.retainHistoryInput ?? false, capture_trace: launch?.capture ?? true,
    watches: debugWatches, pause_on_error: pauseOnDebugError, pause_on_unhandled: pauseOnDebugError, pause_error_types: debugErrorTypes,
    ...(launch?.taskProperties ? {task_properties: launch.taskProperties} : {}),
    ...(launch?.mockSuite ? { mock_suite: launch.mockSuite, mock_case: launch.mockCase ?? null, mock_only: !!launch.mockOnly } : {}),
  });
  const focusBatchTask = (id: string) => {
    selectedBatchTask.current = id; setBatchTaskId(id); shownState.current = {key:""};
    setDebugState(null); setDebugReview(null); setDebugTraceTab(null); setDebugCommandError(""); setJobDataOpen(false); setDebugToolsOpen(false);
    setRuntimeState(null); setLogs([]); setExecutionOutputs({}); setEndpoints([]);
    selectTask(id); setExecutionPanelOpen(true); setMonitorMode("normal");
  };
  // Show the task whose endpoint received a request as soon as it pauses, unless another task is being debugged.
  const batchStatuses = useRef<Record<string, string>>({});
  useEffect(() => {
    const before = batchStatuses.current, tasks = executionBatch?.tasks || [];
    batchStatuses.current = Object.fromEntries(tasks.map(item => [item.taskId, item.status]));
    const paused = executionBatch?.mode === "debug" && batchStatuses.current[batchTaskId] === "listening"
      && tasks.find(item => item.status === "paused" && before[item.taskId] && before[item.taskId] !== "paused");
    if (paused) focusBatchTask(paused.taskId);
  }, [executionBatch]);
  const runBatch = async (launches: TaskLaunch[]) => {
    const attempt = ++executionAttempt.current;
    const first = launches[0];
    const mode = first.mode === "debug" ? "debug" : "run";
    setLaunchingExecutionMode(mode);
    setExecutionBatch(null);
    focusBatchTask(first.taskId);
    setAutoExecutionPanel(false); setExecutionEnvironment(first.options.environment); setBusy(true);
    const logs = [{level:"INFO", kind:"runtime", message:`Starting ${launches.length} tasks…`}];
    setLogs(logs); setRuntimeState({status:"starting", logs});
    let request: Promise<Response> | undefined;
    try {
      await persistProject();
      if (attempt !== executionAttempt.current) return;
      const tasks = launches.map(({taskId, options}) => mode === "debug"
        ? debugRequest(taskId, options.environment, false, options) : runRequest(taskId, options.environment, options));
      request = fetch(`/api/projects/${encodeURIComponent(project.id)}/execution-batch`, {
        method:"POST", headers:{"content-type":"application/json"}, body:JSON.stringify({mode,tasks}),
      });
      batchStartRequest.current = request;
      const response = await request;
      const result = await response.json();
      if (attempt !== executionAttempt.current) return;
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not launch the selected tasks.");
      setExecutionBatch(result);
    } catch (error) {
      if (attempt !== executionAttempt.current) return;
      selectedBatchTask.current = "";
      const logs = [{level:"ERROR", kind:"runtime", message:error instanceof Error ? error.message : "Failed to start the execution batch."}];
      setLogs(logs); setRuntimeState({status:"failed", logs});
    } finally {
      if (batchStartRequest.current === request) batchStartRequest.current = null;
      if (attempt === executionAttempt.current) setBusy(false);
    }
  };
  const run = async (requestedTaskId?: unknown, launch?: LaunchOptions) => {
      if (!editorOpen && typeof requestedTaskId !== "string") { setLogs([{level: "INFO", message: "Open a task from Project Explorer before running it."}]); return; }
      const taskId = typeof requestedTaskId === "string" ? requestedTaskId : task.id;
      const environment = launch?.environment || project.active_environment;
      if (!studioEnvironmentEnabled(environment)) { setLogs([{level:"ERROR", message:"Production cannot be used for Run or Debug. Select another environment."}]); return; }
      const target = project.tasks.find(item => item.id === taskId);
      if (target?.kind === "subtask" && !launch?.testSubtask) {
        openExecutionSetup("subtask", taskId);
        return;
      }
      const attempt = ++executionAttempt.current;
      selectedBatchTask.current = ""; setExecutionBatch(null);
      setExecutionEnvironment(environment);
      if (!editorOpen || project.active_task_id !== taskId) selectTask(taskId);
      setLaunchingExecutionMode("run");
      rememberStudioRun(taskId, launch);
      setAutoExecutionPanel(!launch?.testSubtask); setExecutionPanelOpen(true); setMonitorMode("normal");
      setDebugState(null); setEndpoints([]); setExecutionOutputs({});
      const startingLogs = [{level:"INFO",kind:"runtime",message:`Starting ${target?.name || taskId}…`}];
      setLogs(startingLogs); setRuntimeState({status:"starting",logs:startingLogs});
      setBusy(true);
      try {
        await persistProject();
        if (attempt !== executionAttempt.current) return;
        const r = await fetch(`/api/projects/${project.id}/run`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(runRequest(taskId, environment, launch)),
        }),
          out = await r.json();
        if (attempt !== executionAttempt.current) return;
        if (!r.ok) throw new Error(typeof out.detail === "string" ? out.detail : "Run startup failed");
        setLogs(out.logs || [{ level: "ERROR", message: out.detail }]);
        setExecutionOutputs(out.activity_outputs || {});
        setEndpoints(out.endpoints || []);
        setRuntimeState(launch?.testSubtask ? {...out, subtaskTest: true} : out);
      } catch (error: any) {
        if (attempt !== executionAttempt.current) return;
        const entries = [{level:"ERROR",kind:"runtime",message:error?.message || "Run failed"}];
        setLogs(entries); setRuntimeState({status:"failed",logs:entries});
      } finally { if (attempt === executionAttempt.current) setBusy(false); }
    },
    debug = async (requestedTaskId?: unknown, testMode = false, launch?: LaunchOptions) => {
      if (!editorOpen && typeof requestedTaskId !== "string") { setLogs([{level: "INFO", message: "Open a task from Project Explorer before debugging it."}]); return; }
      const attempt = ++executionAttempt.current;
      selectedBatchTask.current = ""; setExecutionBatch(null);
      const taskId = typeof requestedTaskId === "string" ? requestedTaskId : task.id;
      const environment = launch?.environment || project.active_environment;
      if (!studioEnvironmentEnabled(environment)) { setLogs([{level:"ERROR", message:"Production cannot be used for Run or Debug. Select another environment."}]); return; }
      setExecutionEnvironment(environment);
      if (!editorOpen || project.active_task_id !== taskId) selectTask(taskId);
      setAutoExecutionPanel(true); setExecutionPanelOpen(true); setMonitorMode("normal");
      setDebugState(null); setExecutionOutputs({});
      setDebugCommandError("");
      setLaunchingExecutionMode("debug");
      rememberStudioRun(taskId, launch);
      const startingLogs = [{level:"INFO",kind:"debug",message:"Starting debugger…"}];
      setLogs(startingLogs); setRuntimeState({status:"starting",logs:startingLogs});
      setBusy(true);
      setEndpoints([]);
      setWorkStatus("Starting debugger…");
      try {
        await persistProject();
        if (attempt !== executionAttempt.current) return;
        const r = await fetch(`/api/projects/${project.id}/debug`, {
          method: "POST",
          headers: { "content-type": "application/json" },
          body: JSON.stringify(debugRequest(taskId, environment, testMode, launch)),
        }),
          out = await r.json();
        if (attempt !== executionAttempt.current) return;
        if (!r.ok) {
          const message = errorText(out, `Debug startup failed (HTTP ${r.status})`);
          setDebugState(null);
          setLogs([{ level: "ERROR", kind: "debug", message }]);
          setRuntimeState({ status: "failed", error: message });
          return;
        }
        if (out.status === "stopped") {
          setDebugState(null);
          setExecutionOutputs({});
          setEndpoints([]);
          setRuntimeState({ status: "stopped", logs: out.logs || [] });
          setLogs(out.logs || []);
          return;
        }
        setDebugReview({ projectId: project.id, sessionId: out.sessionId });
        setDebugState(out);
        setExecutionOutputs(out.activityOutputs || {});
        setLogs(out.logs || [{ level: "ERROR", message: out.detail }]);
        if (testMode) { setDebugToolsSection(5); setDebugToolsOpen(true); }
        setEndpoints(out.endpoints || []);
        setRuntimeState(out);
      } catch (error: any) {
        if (attempt !== executionAttempt.current) return;
        const message = error?.message || "Debug startup failed";
        setDebugState(null);
        setLogs([{ level: "ERROR", kind: "debug", message }]);
        setRuntimeState({ status: "failed", error: message });
      } finally {
        if (attempt === executionAttempt.current) {setBusy(false); setWorkStatus("");}
      }
    },
    debugAction = async (action: string, options: Record<string, any> = {}) => {
      if (!debugState) return;
      const attempt = executionAttempt.current;
      const batchTask = selectedBatchTask.current;
      setDebugCommandError("");
      let out;
      try {
        const response = await fetch(`/api/debug/${debugState.sessionId}/action`, {
          method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action, ...options }),
        });
        out = await response.json();
        if (!response.ok) throw new Error(typeof out.detail === "string" ? out.detail : `Debugger action failed (HTTP ${response.status})`);
      } catch (error) {
        if (attempt === executionAttempt.current && batchTask === selectedBatchTask.current) setDebugCommandError(error instanceof Error ? error.message : "Debugger action failed.");
        return null;
      }
      if (attempt !== executionAttempt.current || batchTask !== selectedBatchTask.current) return null;
      debugActionRevision.current++;
      if (out.status === "stopped") {
        setDebugState(null); setExecutionOutputs({}); setEndpoints([]);
        setRuntimeState({ status: "stopped", logs: out.logs || [] }); setLogs(out.logs || []);
        return out;
      }
      setDebugState(out);
      setExecutionOutputs(out.activityOutputs || {});
      setLogs(out.logs || []);
      setEndpoints(out.endpoints || endpoints);
      if (openTaskIds.length && out.currentTaskId && out.currentTaskId !== project.active_task_id)
        openTaskLocation(out.currentTaskId);
      return out;
    };
  const toggleActivityBreakpoint = (activityId: string, phase: DebugBreakpointPhase | 'both') => {
    const rules = toggleBreakpointRules(breakpointRules, task.id, activityId, phase);
    if (rules.length > 500) { setDebugCommandError("This project already has 500 debugger rules. Remove a rule before adding another."); return; }
    setBreakpointProfile({ projectId: project.id, rules });
    if (debugState && !["completed", "failed", "stopped", "stopping"].includes(debugState.status))
      void debugAction("configure", { breakpoint_rules: rules });
  };
  const logEnvironment = executionEnvironment || project.active_environment;
  const loadSystemLogs = async () => {
    setWorkStatus("Loading saved project logs…");
    try {
      const response = await fetch(`/api/projects/${project.id}/logs?limit=2000&environment=${encodeURIComponent(logEnvironment)}`);
      const output = await response.json();
      if (!response.ok) throw new Error(errorText(output, "Unable to load saved logs"));
      setSystemLogInfo({ ...output, projectId: project.id, requestedEnvironment: logEnvironment });
    } catch (error: any) {
      setLogs((current) => [...current, { level: "ERROR", message: error?.message || "Unable to load saved logs" }]);
    } finally { setWorkStatus(""); }
  };
  const downloadSystemLogs = async () => {
    try {
      const response = await fetch(`/api/projects/${project.id}/logs?limit=10000&environment=${encodeURIComponent(logEnvironment)}`);
      const output = await response.json();
      if (!response.ok) throw new Error(errorText(output, "Unable to download saved logs"));
      const blob = new Blob([(output.entries || []).map((entry: any) => JSON.stringify(entry)).join("\n") + "\n"], { type: "application/x-ndjson" });
      const logName = project.name.replace(/[^A-Za-z0-9_.-]+/g, "-").replace(/^-|-$/g, "") || project.id;
      browserDownload(blob, `${logName}-${logEnvironment}.log`);
      setLogs((current) => [...current, { level: "INFO", message: "Downloaded saved application logs to the browser Downloads folder." }]);
    } catch (error: any) {
      setLogs((current) => [...current, { level: "ERROR", message: error?.message || "Unable to download saved logs" }]);
    }
  };
  const executionActive = busy || (executionBatch ? executionBatch.active : debugState
    ? !["completed", "failed", "stopped"].includes(debugState.status)
    : endpoints.length > 0 || ["running", "listening", "paused"].includes(runtimeState?.status));
  const executionMode = executionBatch?.mode ?? (debugState ? "debug" : busy ? launchingExecutionMode : "run");
  const executionStatus = executionBatch?.view?.status ?? debugState?.status ?? runtimeState?.status;
  const executionStatusLabel = executionStatus === "paused" ? "Paused" : executionStatus === "listening" ? "Listening"
    : executionStatus === "running" ? "Running" : busy || executionStatus === "starting" ? "Starting" : "Execution in progress";
  const traceSessionId = debugReview?.projectId === project.id ? debugReview.sessionId : null;
  const debugPaused = useRef(false);
  useEffect(() => {
    const status = debugState?.status || runtimeState?.status;
    if (debugState?.status === "paused") debugPaused.current = true;
    if (autoExecutionPanel && !busy && ["completed","failed","stopped"].includes(status)) {
      // Keep an error, or a debug session that never paused, on screen: closing would hide the only result.
      const unseen = status === "failed" || (status === "completed" && !!debugState && !debugPaused.current);
      debugPaused.current = false;
      if (!keepExecutionPanelOpen && !unseen) { setExecutionPanelOpen(false); setMonitorMode("normal"); }
      setAutoExecutionPanel(false);
    }
  }, [autoExecutionPanel,busy,keepExecutionPanelOpen,debugState?.status,runtimeState?.status]);
  const inspectActivity = (id: string, ids: string[] = [id]) => {
    setSelected(id); setSelectedIds(ids); setSelectedEdge(null); setSelectedResource(null);
    setExecutionPanelOpen(false); setMonitorMode("normal"); setActiveTab("configuration");
    if (id && !task.library_origin) recordNavigation({ kind: "task", id: task.id, activityId: id });
  };
  const inspectDebugActivity = (taskId: string, activityId: string) => {
    if (!project.tasks.some(item => item.id === taskId && item.activities.some(activity => activity.id === activityId))) return;
    selectTask(taskId, activityId);
    setDebugTraceTab(null);
  };
  // General Studio notices (open, save, copy, etc.) belong in the status area,
  // not in the execution console. The console is reserved for runtime work.
  const executionLogEntries: any[] = debugState?.logs || runtimeState?.logs || logs.filter((entry) =>
    ["activity", "listener", "lifecycle", "debug", "call", "runtime", "packaging"].includes(String(entry.kind || "").toLowerCase()) || !!entry.correlationId || !!entry.runtimeActivityId,
  );
  const savedLogView = systemLogInfo?.projectId === project.id && systemLogInfo.requestedEnvironment === logEnvironment ? systemLogInfo : null;
  const logActivityIndex = useMemo(() => new Map(project.tasks.filter(item => !item.library_origin).map(item => [
    item.id, new Set(item.activities.map(activity => activity.id)),
  ])), [project.tasks]);
  const resolveLogActivity = (entry: ExecutionLogEntry) => {
    const activityId = entry.runtimeActivityId || entry.activityId;
    const taskId = entry.taskId;
    return activityId && taskId && logActivityIndex.get(taskId)?.has(activityId) ? { taskId, activityId } : undefined;
  };
  const failedSteps = useMemo(() => failedActivities(executionLogEntries, task.id), [executionLogEntries, task.id]);
  const loggedSteps = useMemo(() => debugState ? new Set<string>() : executedActivities(executionLogEntries, task.id), [executionLogEntries, task.id, !!debugState]);
  const taskRecords = (debugState?.taskOutputs || runtimeState?.taskOutputs || runtimeState?.task_outputs)?.[task.id]?.activities;
  const activityRan = (id: string) => loggedSteps.has(id) || !!taskRecords?.[id]
    // Without records per task, an id that another task uses too says nothing about this one.
    || !!executionOutputs[id] && !taskRecords && !project.tasks.some(item => item.id !== task.id && item.activities.some(activity => activity.id === id));
  const executedTransitionIds = debugState
    ? new Set<string>((debugState.recentTransitions || []).filter(([taskId]: string[]) => taskId === task.id).map(([, id]: string[]) => id))
    : executedTransitions(executionLogEntries, task, loggedSteps);
  const currentActivityIds = new Set<string>(debugState?.currentTaskId === task.id && ["paused", "running"].includes(debugState.status) && debugState.currentActivityId
    ? [debugState.currentActivityId] : []);
  const currentTransitionIds = new Set(edges.filter((transition) => currentActivityIds.has(transition.target) && executedTransitionIds.has(String(transition.id))).map((transition) => String(transition.id)));
  const designerWork = workStatus || (busy ? executionStatus === "running" ? "Running task" : "Preparing task" : "");
  const debugActivityNames = (debugState?.currentActivityIds || (debugState?.currentActivityId ? [debugState.currentActivityId] : []))
    .map((id:string) => (project.tasks.find(item => item.id === debugState?.currentTaskId) || task).activities.find(item => item.id === id)?.name || id);
  const stopExecution = async () => {
    const attempt = ++executionAttempt.current;
    if (!keepExecutionPanelOpen) { setExecutionPanelOpen(false); setMonitorMode("normal"); }
    setAutoExecutionPanel(false);
    const sessionId = executionBatch ? undefined : debugState?.sessionId;
    const pendingBatch = batchStartRequest.current;
    if (!executionBatch) selectedBatchTask.current = "";
    const before = { busy, debugState, runtimeState, endpoints, executionOutputs };
    // Stop is optimistic in the UI so a busy connector cannot leave the
    // Windows renderer looking active while backend cleanup is in progress.
    setWorkStatus("Stopping application and releasing resources…");
    setBusy(false); setEndpoints([]); setExecutionOutputs({});
    setDebugState((current: any) => current ? { ...current, status: "stopping", currentActivityId: null, currentActivityIds: [] } : current);
    setRuntimeState((current: any) => current ? { ...current, status: "stopping", endpoints: [] } : current);
    try {
      // These endpoints are idempotent and intentionally run together. The
      // project stop must never wait behind a debugger Continue request.
      const requests: Promise<Response>[] = [];
      if (pendingBatch) await pendingBatch.catch(() => undefined);
      if (sessionId) requests.push(fetch(`/api/debug/${sessionId}/action`, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ action: "stop" }) }));
      const projectStopIndex = requests.length;
      requests.push(fetch(`/api/projects/${project.id}/stop`, { method: "POST" }));
      const results = await Promise.allSettled(requests);
      const projectResult = results[projectStopIndex];
      if (projectResult.status === "rejected") throw projectResult.reason;
      const response = projectResult.value;
      // A project the server does not know has nothing that runs.
      if (!response.ok && response.status !== 404)
        throw new Error(errorText(await response.json().catch(() => null), `The server answered HTTP ${response.status}.`));
      const stopped = response.ok ? await response.json() : { status: "stopped", logs: [...logs, { level: "INFO", message: `Application ${project.name} stopped by user` }] };
      const debugResult = sessionId ? results[0] : undefined;
      const debugStop = debugResult?.status === "fulfilled" && debugResult.value.ok
        ? await debugResult.value.json().catch(() => null) : null;
      if (attempt !== executionAttempt.current) return;
      const finalLogs = debugStop?.logs?.length ? debugStop.logs : stopped.logs || [];
      setExecutionBatch(current => current ? {...current, active:false} : current);
      setDebugState(null); setBusy(false); setEndpoints([]); setExecutionOutputs({});
      setRuntimeState({ ...stopped, status: "stopped", logs: finalLogs }); setLogs(finalLogs);
    } catch (error: any) {
      if (attempt !== executionAttempt.current) return;
      // The application may still run: say so, and keep Stop available for another try.
      const entries = [...executionLogEntries, { level: "ERROR", kind: "runtime", message: `${project.name} was not stopped and may still be running. ${error?.message || "Unable to stop execution"}` }];
      setDebugState(before.debugState); setEndpoints(before.endpoints); setExecutionOutputs(before.executionOutputs);
      setRuntimeState({ ...before.runtimeState, status: before.busy ? "running" : before.runtimeState?.status, logs: entries }); setLogs(entries);
      setExecutionPanelOpen(true);
    } finally { if (attempt === executionAttempt.current) setWorkStatus(""); }
  };
  const importProject = async (file: File, destination?: string | FileSystemFileHandle, mypyUnitSuite?: string) => {
    setWorkStatus(`Loading project ${file.name}…`);
    try {
      const data = new FormData();
      data.append("file", file);
      workspace.ids().forEach(id => data.append("open_project_ids", id));
      let r = await fetch("/api/projects/import", {
          method: "POST",
          body: data,
        });
      const contentType = r.headers.get("content-type") || "";
      if (!contentType.includes("application/json")) { setLogs([{ level: "ERROR", message: "Import failed because the runtime returned HTML instead of project JSON." }]); return; }
      let out = await r.json();
      if (r.status === 423 && out.detail?.code === "project_locked") {
        const locked: LockedProject = out.detail;
        if (!await reserveProject(locked.projectId, file.name, locked)) return null;
        r = await fetch("/api/projects/import", { method: "POST", body: data });
        out = await r.json();
      }
      if (r.status === 409 && out.detail?.code === "project_open" && workspace.focusOpen(out.detail.projectId))
        return { id: out.detail.projectId };
      if (r.status === 409 && out.detail?.code === "project_id_conflict") {
        setLogs([{ level: "ERROR", message: String(out.detail.message || "The imported project ID conflicts with an existing project.") }]);
        return null;
      }
      if (r.status === 409 && out.detail?.code === "project_exists") {
        const existing = String(out.detail.projectId || out.detail.importedProjectId || "");
        const choice = await askChoice("Replace existing project?",
          `${out.detail.message || `A project with ID ${existing} already exists in the Studio workspace.`}\n\n` +
          `Replacing it overwrites the stored project "${existing}" with ${file.name}. Studio first saves a backup of the existing project.`,
          [{ id: "overwrite", label: "Replace project", primary: true }]);
        if (choice !== "overwrite") { setLogs([{ level: "INFO", message: `Import of ${file.name} cancelled; project ${existing} was not changed.` }]); return null; }
        data.set("overwrite", "true");
        r = await fetch("/api/projects/import", { method: "POST", body: data });
        out = await r.json().catch(() => ({ detail: `Project import failed (HTTP ${r.status}).` }));
      }
      if (r.ok) {
        rememberProjectRevision(out.id, r);
        const backup = r.headers.get("X-MINA-Project-Backup");
        const normalized = seedAddedProtocols(undefined, normalizeProject(out));
        const format = r.headers.get("X-MINA-Project-Source");
        const location = destination && (format === "package" || format === "json") ? { format, destination, filename: file.name } as const : undefined;
        if (location) rememberProjectLocation(normalized.id, location);
        else if (typeof destination === "string") {
          localStorage.removeItem(`mina-project-save-location:${normalized.id}`);
          localStorage.removeItem(`mina-project-path:${normalized.id}`);
        }
        workspace.open({ project: normalized, saved: true, location, mypyUnitSuite,
          message: (String(out.id).startsWith("bw-") ? String(out.description || "") : `Imported complete project ${out.name}.`) +
            (backup ? ` The previous version was backed up as ${backup}.` : "") });
        return out;
      } else setLogs([{ level: "ERROR", message: typeof out.detail === "string" ? out.detail : String(out.detail?.message || `Project import failed (HTTP ${r.status}).`) }]);
      return null;
    } catch (error: any) {
      setLogs([{ level: "ERROR", message: error?.message || "Project import failed" }]);
      return null;
    } finally { setWorkStatus(""); }
  };
  const importFromFileSystem = async (fileType?: ProjectSource) => {
    setWorkStatus("Opening project from filesystem…");
    try {
      if (window.minaDesktop) {
        const selectedFile = await window.minaDesktop.openProject(fileType as any);
        if (!selectedFile) return;
        if (selectedFile.kind === "folder" && selectedFile.project) {
          const projectValue = selectedFile.project as any;
          if (workspace.focusOpen(projectValue.id) || !await reserveProject(projectValue.id, projectValue.name)) return;
          const response = await putProjectExplicit(projectValue.id, JSON.stringify(projectValue), { serialized: false, allowReload: false });
          const imported = await response.json();
          if (!response.ok) { setLogs([{ level: "ERROR", message: errorText(imported, "Unable to open project folder") }]); return; }
          const location = { format: "folder", destination: selectedFile.path } as const;
          rememberProjectLocation(imported.id, location);
          workspace.open({ project: seedAddedProtocols(undefined, normalizeProject(imported)), saved: true, location,
            message: `Opened complete project folder ${selectedFile.path}.` });
          return;
        }
        if (!selectedFile.bytes) return;
        // Electron sends a Uint8Array view; older builds sent a number array.
        const bytes = selectedFile.bytes instanceof Uint8Array ? selectedFile.bytes : new Uint8Array(selectedFile.bytes);
        await importProject(new File([bytes as BlobPart], selectedFile.name), selectedFile.path);
        return;
      }
      const pickFile = async () => {
        const [file] = await pickLocalFiles(projectFileExtensions(fileType).join(","));
        if (file) await importProject(file);
      };
      const picker = (window as any).showOpenFilePicker;
      if (!picker) { await pickFile(); return; }
      try {
        const [handle] = await picker.call(window, { multiple: false, types: projectPickerTypes(fileType) });
        const file = await handle.getFile();
        await importProject(file, handle);
      } catch (error: any) {
        if (["SecurityError", "NotAllowedError"].includes(error?.name)) await pickFile();
        else throw error;
      }
    } catch (error: any) {
      if (error?.name !== "AbortError") setLogs([{ level: "ERROR", message: desktopErrorMessage(error, "Project import failed") }]);
    } finally { setWorkStatus(""); }
  };
  const importProjectFolder = async () => {
    if (!window.minaDesktop?.openProjectFolder) {
      const files = await pickLocalFiles("", true);
      if (!files.length) return;
      setWorkStatus("Opening project folder…");
      try {
        const { readProjectFolder } = await import("./projectFolder");
        const { name, project: opened, codeFiles } = await readProjectFolder(files);
        if (codeFiles.length && await askChoice("Select the code files again after opening",
          `A browser cannot keep links to code files in a folder. After the project opens, select these again in their activities:\n\n${codeFiles.join("\n")}`,
          [{ id: "continue", label: "Open project", primary: true }]) !== "continue") return;
        await importProject(new File([JSON.stringify(opened)], `${name}.json`, { type: "application/json" }));
      } catch (error: any) {
        setLogs([{ level: "ERROR", message: error?.message || "Project folder import failed" }]);
      } finally { setWorkStatus(""); }
      return;
    }
    setWorkStatus("Opening project folder…");
    try {
      const selected = await window.minaDesktop.openProjectFolder();
      if (!selected?.project) return;
      const projectValue = selected.project as any;
      if (workspace.focusOpen(projectValue.id) || !await reserveProject(projectValue.id, projectValue.name)) return;
      const response = await putProjectExplicit(projectValue.id, JSON.stringify(projectValue), { serialized: false, allowReload: false });
      const imported = await response.json();
      if (!response.ok) throw new Error(errorText(imported, "Unable to open project folder"));
      const location = { format: "folder", destination: selected.path } as const;
      rememberProjectLocation(imported.id, location);
      workspace.open({ project: seedAddedProtocols(undefined, normalizeProject(imported)), saved: true, location,
        message: `Opened complete project folder ${selected.path}.` });
    } catch (error: any) {
      if (error?.name !== "AbortError") setLogs([{ level: "ERROR", message: desktopErrorMessage(error, "Project folder import failed") }]);
    } finally { setWorkStatus(""); }
  };
  const openGenericProject = () => setOpenSourceOpen(true);
  /** Loads an .mlib file into the library catalog, then helps to add it to a project. */
  const importLibraryFile = async () => {
    const [file] = await pickLocalFiles(".mlib");
    if (!file) return;
    setWorkStatus(`Loading library ${file.name}…`);
    try {
      const form = new FormData();
      form.append("file", file);
      const response = await fetch("/api/libraries/install", { method: "POST", body: form });
      const release = await response.json().catch(() => null);
      if (!response.ok || !release) throw new Error(typeof release?.detail === "string" ? release.detail : `Library import failed (HTTP ${response.status}).`);
      setWorkStatus("");
      if (!closed) { openLibraries("install", "", `${release.id}/${release.version}`); return; }
      setLogs([]);
      if (await askChoice("Integration Library loaded",
        `${release.name} ${release.version} is now in the library catalog.\n\nTo use it, open a project and choose Libraries → Import Integration Library. Then select the library and choose Add to project.`,
        [{ id: "projects", label: "Open a saved project", primary: true }]) === "projects") workspace.savedProjects();
    } catch (error: any) {
      setLogs([{ level: "ERROR", message: `${file.name}: ${error?.message || "Library import failed"}` }]);
    } finally { setWorkStatus(""); }
  };
  const exportGenericProject = (type?: string) => {
    if (!type) { setExportSourceOpen(true); return; }
    if (type === "folder") { void exportProjectFolder(); return; }
    if (type === "json") { void saveJsonFile(); return; }
    if (type === "mpkg") { setPackageOpen(true); return; }
    void saveProjectFile("package", type);
  };
  const deleteCurrent = async () => {
      if (executionActive) { setLogs([{ level: "WARN", message: "Stop this project's execution before deleting it." }]); setMenu(null); return; }
      if (
        !confirm(
          `Delete ${project.name} from backend JSON storage? This cannot be undone.`,
        )
      )
        return;
      // An automatic save that is waiting or under way would store the project again after the delete.
      autosave.cancel();
      await writer.finished();
      try {
        const r = await fetch(`/api/projects/${project.id}`, { method: "DELETE" });
        if (!r.ok && r.status !== 404) throw new Error(errorText(await r.json().catch(() => null), `The server answered HTTP ${r.status}.`));
        autosave.cancel();
        projectRevisions.delete(project.id.toLowerCase());
        workspace.close(project.id);
      } catch (error: any) {
        setLogs([{ level: "ERROR", message: `Could not delete ${project.name}: ${error?.message || error}` }]);
      }
    };
  const closeProject = () => {
      if (executionActive) { setLogs([{ level: "WARN", message: "Stop this project's execution before closing its tab." }]); setMenu(null); return; }
      setMenu(null);
      workspace.requestClose(project.id);
    };
  const exitStudio = workspace.exit;
  const discardProject = async (exiting: boolean) => {
    autosave.cancel();
    await writer.finished();
    const baseline = savedProjectSnapshot.current;
    if (writer.stored?.id !== project.id || writer.stored.body === baseline) return;
    const path = `/api/projects/${encodeURIComponent(project.id)}`;
    let response = baseline ? await writer.write(project.id, baseline) : await fetch(path, {method:"DELETE"});
    // Another window stored its own version since. That one stays; only the changes of this window go.
    if (baseline && await projectRevisionConflict(response) !== null || response.status === 423) return;
    if (!baseline && exiting && response.status === 409) {
      const stopped = await fetch(`${path}/stop`, {method:"POST"});
      if (!stopped.ok) throw new Error(`Could not stop ${project.name} before discarding its changes.`);
      response = await fetch(path, {method:"DELETE"});
    }
    if (!response.ok && (baseline || response.status !== 404))
      throw new Error(errorText(await response.json().catch(() => null), `Could not discard changes to ${project.name}.`));
    writer.stored = baseline ? {id:project.id,body:baseline} : null;
  };
  // The workspace keeps these callbacks; they must act on the latest project state.
  const saveLatest = useLatestCallback(save);
  const discardLatest = useLatestCallback(discardProject);
  useEffect(() => {
    if (!closed) workspace.update(project.id, { name: project.name, dirty: projectDirty, active: executionActive,
      isDirty: () => differsFromSaved(latestProject.current), project: () => latestProject.current, save: saveLatest, discard: discardLatest });
  }, [workspace, closed, project, projectDirty, executionActive, saveLatest, discardLatest]);
  const explorerCopy = (type: string, id?: string) => {
    const value = type === "task" ? project.tasks.find((item) => item.id === id)
      : type === "resource" ? project.resources.find((item) => item.id === id)
      : type === "schema" ? project.schemas.find((item) => item.id === id)
      : type === "property" ? { name: id, values: project.properties[id || ""] }
      : null;
    if (value) { explorerClipboard.current = { type, value: structuredClone(value), source: pasteSource(project.id, project) }; setLogs([{ level: "INFO", message: `Copied ${type} ${value.name || ""} to Project Explorer clipboard.` }]); }
  };
  const explorerPasteType = (target: string) => ({ tasks: "task", resources: "resource", "resources-root": "resource", schemas: "schema", properties: "property" } as Record<string, string>)[target];
  // A message in the closed execution panel was never seen.
  const explorerWarning = (message: string) => setLogs([{ level: "WARN", message }]);
  const explorerPaste = (target: string, path?: string) => {
    const copied = explorerClipboard.current;
    if (!copied) { setLogs([{ level: "WARN", message: "Project Explorer clipboard is empty." }]); return; }
    const category = target === "tasks" && copied.type === "task" ? "tasks"
      : (target === "resources" || target === "resources-root") && copied.type === "resource" ? "resources"
      : target === "schemas" && copied.type === "schema" ? "schemas" : null;
    if (category) {
      const elsewhere = copied.source.projectId !== project.id;
      const folder = packagePath(path || (elsewhere ? undefined : copied.value.package_path));
      const original = studioObjectName(copied.value.name), extension = category === "schemas" ? original.match(/\.[^./]+$/)?.[0] || "" : "";
      const base = original.slice(0, original.length - extension.length) + "-Copy";
      let name = elsewhere ? original : base + extension, suffix = 2;
      if (elsewhere && workspaceNameConflict(project, name, folder)) name = base + extension;
      while (workspaceNameConflict(project, name, folder)) name = `${base}-${suffix++}${extension}`;
      const id = `${copied.type}-${newStudioId()}`;
      const { value, missing } = elsewhere ? relinkPasted(copied.value, copied.source, project) : { value: structuredClone(copied.value), missing: [] };
      delete value.library_origin;
      const item = category === "tasks" ? copyTask(repairCopiedTask(value), id, name)
        : { ...value, id, name, ...(category === "schemas" ? { source_path: "" } : {}) };
      setProject(current => ({ ...current, [category]: [...current[category], { ...item, package_path: folder }] }));
      setExplorerFilter("");
      revealExplorer({ kind: copied.type as "task" | "resource" | "schema", id }, category, folder, true);
      if (missing.length) { explorerWarning(`Pasted ${name}. This project does not have: ${missing.join(", ")}. Select replacements in the pasted item.`); return; }
      setLogs([{ level: "INFO", message: `Pasted ${name} into ${folder}.` }]);
      return;
    } else if (target === "properties" && copied.type === "property") {
      setProject(current => {
        const keys = new Set(Object.keys(current.properties).map(studioNameKey)), base = copied.value.name + "-copy";
        let name = base, suffix = 2;
        while (keys.has(studioNameKey(name))) name = `${base}-${suffix++}`;
        return {...current, properties:{...current.properties,[name]:structuredClone(copied.value.values)}};
      });
    } else { setLogs([{ level: "WARN", message: `A ${copied.type} cannot be pasted into ${target}.` }]); return; }
    setLogs([{ level: "INFO", message: `Pasted ${copied.type} into ${target}.` }]);
  };
  const moveInExplorer = (category: PackageCategory, id: string, path: string) => {
    if (!id) { explorerWarning("This item belongs to another project. Copy it there and paste it here."); return; }
    const { project: next, error } = moveExplorerItem(project, category, id, path);
    if (error) { explorerWarning(error); return; }
    if (next === project) return;
    setProject(current => moveExplorerItem(current, category, id, path).project);
    revealExplorer({ kind: ({ tasks: "task", resources: "resource", schemas: "schema" } as const)[category], id }, category, path, true);
    setLogs([{ level: "INFO", message: `Moved to ${path}. References keep working.` }]);
  };
  const explorerDuplicate = (type: string, id: string, target: string, path?: string) => {
    if (type === "test") { if (Object.keys(project.test_suites || {}).length < 32) changeTestSuites(suites => copyTestSuite(suites, id)); return; }
    const held = explorerClipboard.current;
    explorerCopy(type, id);
    explorerPaste(target, path);
    explorerClipboard.current = held;
  };
  const importBwDataFormat = async (file: File, path: string, mode = "auto") => {
    const form = new FormData();
    form.append("file", file);
    try {
      const response = await fetch(`/api/schemas/import-format-assets?mode=${encodeURIComponent(mode)}&retain_document=true`, { method: "POST", body: form });
      const result = await response.json();
      if (!response.ok) throw new Error(errorText(result, "Import failed."));
      const assets = (result.schemas as SchemaDoc[]).map(asset => ({...asset, package_path:path}));
      const conflict = (current: Project) => {
        const names = new Set<string>();
        for (const asset of assets) {
          const name = studioNameKey(asset.name);
          const error = workspaceNameConflict(current, asset.name, path);
          if (error) return error;
          if (names.has(name) || current.schemas.some(existing => existing.id === asset.id)) return `The import contains a duplicate schema: ${asset.name}.`;
          names.add(name);
        }
        return "";
      };
      const message = conflict(project);
      if (message) throw new Error(message);
      const projectId = project.id;
      setProject(current => {
        if (current.id !== projectId || conflict(current)) return current;
        const properties = { ...current.properties };
        for (const [environment, entries] of Object.entries(result.properties || {}) as [string, Property[]][]) {
          const existing = properties[environment] || [];
          const keys = new Set(existing.map(property => property.key));
          properties[environment] = [...existing, ...entries.filter(property => !keys.has(property.key))];
        }
        return { ...current, schemas: [...current.schemas, ...assets], properties };
      });
      setLogs([{level:"INFO",message:result.description || `Imported ${result.formatCount} Data Formats.`}]);
    } catch (error) {
      setLogs([{level:"ERROR",message:error instanceof Error ? error.message : String(error)}]);
    }
  };
  const explorerRename = (type: string, id?: string) => {
    if (type === "application") { setRenameOpen(true); return; }
    if (type === "test") { if (id) openTestSuite(id); return; }
    if (id && (type === "task" || type === "resource" || type === "schema" || type === "property")) setRenameExplorerItem({type,id});
  };
  const renamedCategory = renameExplorerItem?.type === "task" ? "tasks" : renameExplorerItem?.type === "resource" ? "resources" : renameExplorerItem?.type === "schema" ? "schemas" : null;
  const renamedObject = renamedCategory ? project[renamedCategory].find(item => item.id === renameExplorerItem?.id) : null;
  const explorerRemove = async (type: string, id?: string) => {
    if (type === "application") { void deleteCurrent(); return; }
    if (type === "test") { if (id) await removeTestSuite(id, changeTestSuites); return; }
    if (type === "task" && project.tasks.filter(item => !item.library_origin).length === 1) { explorerWarning("A project must keep at least one Task."); return; }
    if (type === "property" && !Object.keys(project.properties).some(name => name !== id && studioEnvironmentEnabled(name))) {
      explorerWarning("Keep at least one environment that is not production, so you can run and debug.");
      return;
    }
    if (!id) return;
    // Deleting a used object leaves broken references; list them before asking.
    const { environmentDeleteReferences, objectDeleteReferences } = await import("./deleteReferences");
    const environment = type === "property", kind = type === "task" ? "task" : type === "resource" ? "connection" : type === "schema" ? "schema" : "environment";
    const name = environment ? id : (type === "task" ? project.tasks : type === "resource" ? project.resources : project.schemas).find(item => item.id === id)?.name || id;
    if (!await askToDelete({
      title: `Delete the ${kind} “${name}”?`,
      message: `${environment ? `Its ${project.properties[id]?.length || 0} property values are deleted. ` : ""}${environment && project.active_environment === id ? "It is the active environment; Studio switches to another one. " : ""}Undo (Ctrl+Z) restores it.`,
      references: environment ? environmentDeleteReferences(project, id) : objectDeleteReferences(project, { kind: type as "task" | "resource" | "schema", id }),
      ...(environment ? { consequence: "These values stay in the tables but nothing reads them." } : {}),
      onOpen: openDeleteReference,
    })) return;
    if (type === "task" && id) {
      // The tab next to the deleted one comes to the front, not the first task of the project.
      const next = latestProject.current.active_task_id === id ? closeTaskEditors(openTaskIds, id, id, "one").activeTaskId : null;
      setProject((current) => { const remaining = current.tasks.filter((item) => item.id !== id), first = remaining.find(item => item.id === next) || remaining.find(item => !item.library_origin); return first ? { ...current, tasks: remaining, process: undefined, active_task_id: current.active_task_id === id ? first.id : current.active_task_id } : current; });
      if (latestProject.current.active_task_id === id) {
        const shown = project.tasks.find(item => item.id === next)?.activities[0]?.id || "";
        setSelected(shown); setSelectedIds(shown ? [shown] : []); setSelectedEdge(null);
      }
    }
    if (type === "resource") setProject((current) => ({ ...current, resources: current.resources.filter((item) => item.id !== id) }));
    if (type === "schema") setProject((current) => ({ ...current, schemas: current.schemas.filter((item) => item.id !== id) }));
    if (type === "property" && id) setProject((current) => { const properties = { ...current.properties }; delete properties[id]; return { ...current, properties, active_environment: current.active_environment === id ? Object.keys(properties).find(studioEnvironmentEnabled) || "local" : current.active_environment }; });
  };
  const explorerRefresh = async () => {
    if ((writer.stored?.id !== project.id || writer.stored.body !== projectSnapshot) &&
      !confirm(`Your latest changes to ${project.name} are not stored yet. Refresh and lose them?`)) return;
    setWorkStatus("Refreshing project workspace…");
    try {
      const response = await fetch(`/api/projects/${encodeURIComponent(project.id)}`, { cache: "no-store" });
      const stored = await response.json().catch(() => null);
      // A failed refresh used to do nothing at all; say why instead.
      if (!response.ok || !stored) throw new Error(typeof stored?.detail === "string" ? stored.detail : `The runtime returned HTTP ${response.status}.`);
      rememberProjectRevision(project.id, response);
      const refreshed = normalizeProject(stored);
      // The stored copy needs no autosave back to storage.
      writer.stored = { id: refreshed.id, body: JSON.stringify(refreshed) };
      setProject(refreshed);
      setLogs([{ level: "INFO", message: "Project Explorer refreshed from saved project storage." }]);
    } catch (error: any) {
      setLogs([{ level: "ERROR", message: `Project Explorer could not refresh ${project.name}: ${error?.message || error}` }]);
    } finally { setWorkStatus(""); }
  };
  // Installed library items are listed under Resources > Libraries, so their folders do not belong in these trees.
  const packageItems = (category: PackageCategory) => (project[category] as { id: string; package_path?: string; library_origin?: unknown }[]).filter(item => !item.library_origin);
  const explorerPackagePaths = (category: PackageCategory) => packagePaths(project.object_packages?.[category], packageItems(category));
  const visiblePackagePaths = (category: PackageCategory) => {
    const paths = packagePaths(project.object_packages?.[category], packageItems(category), false);
    return paths.length ? paths : [DEFAULT_PACKAGE];
  };
  const inExplorer = explorerMatcher(explorerFilter);
  const explorerFolders = ["Tasks", "Resources", "Connections", "Libraries", "LookupTables", "SharedVariables", "TaskVariables", "Packaging", "Schemas", "Properties", "Tests", ...fileFolders(project).map(folder => `files:${folder}`)];
  const explorerOpen = (folder: string) => !!inExplorer || !!open[folder];
  const toggleFolder = (folder: string, shown?: boolean) => setOpen(current => ({ ...current, [folder]: shown ?? !current[folder] }));
  const folderRow = (folder: string) => `tree-row${selectedFolder === folder ? " active" : ""}`;
  const setExplorerFolders = (shown: boolean) => {
    setOpen(current => Object.fromEntries([...Object.keys(current), ...explorerFolders].map(folder => [folder, shown])) as typeof current);
    setCollapsedPackages(current => ({ ...Object.fromEntries(Object.entries(current).filter(([key]) => !key.startsWith(`${project.id}:`))),
      ...(shown ? {} : Object.fromEntries((["tasks", "resources", "schemas"] as const).flatMap(category => visiblePackagePaths(category).map(path => [`${project.id}:${category}:${path}`, true])))) }));
  };
  const explorerItems = {
    tasks: project.tasks.filter(item => !item.library_origin && (!inExplorer || inExplorer(packagePath(item.package_path), item.name))),
    resources: project.resources.filter(item => !item.library_origin && (!inExplorer || inExplorer(packagePath(item.package_path), item.name, item.type))),
    schemas: project.schemas.filter(item => !item.library_origin && (!inExplorer || inExplorer(packagePath(item.package_path), item.name))),
  };
  const explorerEnvironments = Object.keys(project.properties).filter(name => !inExplorer || inExplorer(`${name}.properties`));
  const explorerFiles = (project.files || []).filter(item => !inExplorer || inExplorer(item.folder, item.name));
  const explorerSuites = Object.keys(project.test_suites || {}).filter(name => !inExplorer || inExplorer(name));
  const libraryConnections = project.resources.filter(item => item.library_origin?.public && (!inExplorer || inExplorer(item.name, item.type))).map(item =>
    <button type="button" key={item.id} className="tree-row" title={`${item.name} · Imported from library ${item.library_origin!.alias} ${item.library_origin!.version} · Read only`}
      onClick={() => openLibraries("install", item.library_origin!.alias)}
      onContextMenu={event => { event.preventDefault(); setMenu({ type: "library-resource", id: item.id, alias: item.library_origin!.alias, x: event.clientX, y: event.clientY }); }}>
      <ResourceVendorIcon type={item.type} role={item.config?.connectorMode}/>
      <span className="explorer-item-name">{item.name}</span><small className="task-variable-owner-name">Library · {item.library_origin!.alias}</small>
    </button>);
  const changeTestSuites = (apply: (suites: ProjectTestSuites) => ProjectTestSuites) => setProject(current => {
    const suites = apply(current.test_suites || {}), next = { ...current };
    if (Object.keys(suites).length) next.test_suites = suites;
    else delete next.test_suites;
    return next;
  });
  /** Opens a suite of the Tests folder; an empty name starts a new one. */
  const openTestSuite = (name: string) => {
    if (executionActive) { explorerWarning("Stop the running execution before you open a test suite."); return; }
    const unsaved = mypyUnitDraft && mypyUnitDraft.source !== mypyUnitDraft.baseline;
    if (unsaved && mypyUnitDraft.selected === name && name) { setMypyUnitSuite(undefined); setMypyUnitOpen(true); return; }
    if (unsaved && !confirm(`The suite ${mypyUnitDraft.name || "you were editing"} has edits that are not in the project yet. Discard them?`)) return;
    setMypyUnitDraft(undefined); setMypyUnitSuite(name); setMypyUnitOpen(true);
  };
  const packageTreeProps = (category: PackageCategory) => ({
    category,
    accepts: (event: React.DragEvent) => carriesExplorerItem(event, category),
    onDropItem: (event: React.DragEvent, path: string) => moveInExplorer(category, droppedExplorerItem(event, category, project.id), path),
    selectedPath: shownLocation?.kind === "package" && shownLocation.category === category ? shownLocation.path : undefined,
    paths: inExplorer ? packagePaths([], explorerItems[category], false) : visiblePackagePaths(category),
    isCollapsed: (path: string) => !inExplorer && !!collapsedPackages[`${project.id}:${category}:${path}`],
    toggle: (path: string) => {
      const key = `${project.id}:${category}:${path}`;
      setCollapsedPackages(current => ({...current, [key]: !current[key]}));
    },
    onSelect: (path: string) => { setSelectedFolder(""); recordNavigation({ kind: "package", category, path }); },
    onMenu: (event: React.MouseEvent, path: string) => setMenu({type: category, path, x: event.clientX, y: event.clientY}),
  });
  const removeObjectPackage = async (category: PackageCategory, path: string) => {
    const { moved, error } = removePackage(project, category, path);
    if (error) { explorerWarning(error); return; }
    if (moved && !await askToDelete({ title: `Remove the package “${path}”?`, confirmLabel: "Remove",
      message: `Its ${moved} item${moved === 1 ? "" : "s"} will move to ${pathAfterRemoval(path, path)}. Nothing in the package is deleted, and references keep working.` })) return;
    setNavigation(history => ({ ...history, entries: history.entries.map(entry => entry.kind === "package" && entry.category === category
      ? { ...entry, path: pathAfterRemoval(entry.path, path) } : entry) }));
    setProject(current => removePackage(current, category, path).project);
  };
  const packageDestinationConflict = (path: string) => {
    if (!objectPackageDialog) return "";
    const {category, itemId, renaming} = objectPackageDialog;
    for (const item of project[category]) {
      if (item.library_origin) continue;
      const previous = packagePath(item.package_path);
      const destination = item.id === itemId ? path : renaming ? renamedPackagePath(previous,renaming,path) : previous;
      if (studioNameKey(previous) === studioNameKey(destination)) continue;
      const error = workspaceNameConflict(project,item.name,destination,{category,id:item.id});
      if (error) return error;
    }
    return "";
  };
  const saveObjectPackage = (path: string) => {
    if (!objectPackageDialog || packageDestinationConflict(path)) return;
    const {category, itemId, renaming} = objectPackageDialog;
    if (renaming) setNavigation(history => ({
      ...history, entries: history.entries.map(entry => entry.kind === "package" && entry.category === category ?
        { ...entry, path: renamedPackagePath(entry.path, renaming, path) } : entry),
    }));
    setProject(current => {
      const rewrite = (value: string) => renaming ? renamedPackagePath(value, renaming, path) : value;
      return {
        ...current,
        ...(itemId || renaming ? {[category]: current[category].map(item => {
          if (item.library_origin) return item;
          const previous = packagePath(item.package_path);
          const next = item.id === itemId ? path : rewrite(previous);
          return next !== previous ? {...item, package_path: next} : item;
        })} : {}),
        object_packages: {...current.object_packages, [category]: [...new Set([...(current.object_packages?.[category] || []).map(rewrite), path])]},
      };
    });
    setCollapsedPackages(current => {
      const next = {...current};
      const prefix = `${project.id}:${category}:`;
      if (renaming) {
        for (const [key, collapsed] of Object.entries(current)) {
          if (!key.startsWith(prefix)) continue;
          const previous = key.slice(prefix.length), renamed = renamedPackagePath(previous, renaming, path);
          if (renamed !== previous) { delete next[key]; next[prefix + renamed] = collapsed; }
        }
      } else path.split("/").forEach((_, index, parts) => { delete next[prefix + parts.slice(0, index + 1).join("/")]; });
      return next;
    });
    setOpen(current => ({...current, ...(category === "tasks" ? {Tasks:true} : category === "schemas" ? {Schemas:true} : {Resources:true, Connections:true})}));
    setObjectPackageDialog(null);
  };
  const exportLatest = useLatestCallback(() => exportProject());
  const projectFileShortcuts = useLatestCallback((event: KeyboardEvent) => {
      if (closed) return;
      const saveKey = (event.ctrlKey || event.metaKey) && !event.altKey && event.key.toLowerCase() === "s";
      if (visibleStudioElement(".viewport-modal-layer")) {
        // Otherwise the browser saves the web page, or reloads Studio, behind the open dialog.
        if (saveKey || (event.key === "F5" && !event.ctrlKey && !event.shiftKey)) event.preventDefault();
        return;
      }
      const step = debugState?.status === "paused" && debugShortcut(event);
      if (step && !eventBelongsToEditableControl(event)) {
        event.preventDefault();
        const session = debugState.sessionId;
        if (event.repeat || keyboardDebugAction.current === session || (step.action === "step_out" && (debugState.callStack?.length || 0) < 2)) return;
        keyboardDebugAction.current = session;
        void debugAction(step.action).finally(() => {
          if (keyboardDebugAction.current === session) keyboardDebugAction.current = null;
        });
        return;
      }
      if (!event.ctrlKey && !event.metaKey && !event.altKey && !event.shiftKey && ["F5", "F6"].includes(event.key)) {
        event.preventDefault();
        if (!event.repeat) openExecutionSetup(event.key === "F5" ? "run" : "debug");
        return;
      }
      // An editor with its own Ctrl+S (a text file) has already handled it.
      if (!saveKey || event.defaultPrevented) return;
      event.preventDefault();
      if (event.repeat) return;
      // Some fields apply their text when they lose the focus. Tell them to apply it, and leave the cursor where it is.
      const field = editableControlFromEvent(event);
      if (field) flushSync(() => { field.dispatchEvent(new FocusEvent("focusout", { bubbles: true })); });
      window.setTimeout(() => void (event.shiftKey ? exportLatest() : saveLatest()), 0);
  });
  useEffect(() => {
    window.addEventListener("keydown", projectFileShortcuts);
    return () => window.removeEventListener("keydown", projectFileShortcuts);
  }, [projectFileShortcuts]);
  const openExecutionMonitor = () => { setExecutionPanelOpen(true); setMonitorMode("normal"); };
  // The same tabs in the configuration section and above the execution pane, so each is one click from the other.
  const executionTabLabel = executionMode === "debug" ? "Debug" : "Run";
  const executionTab = (executionActive || debugState || runtimeState) && <button type="button" className={`execution-tab${executionPanelOpen ? " active" : ""}`}
    data-status={executionStatus || "idle"} aria-current={executionPanelOpen ? "true" : undefined} title={`${executionTabLabel}: logs, endpoints and outputs`}
    onClick={() => { setExecutionPanelOpen(true); setMonitorMode("normal"); }}><i aria-hidden="true"/>{executionTabLabel}</button>;
  const openConfigTab = (tab: typeof activeTab) => { setActiveTab(tab); setExecutionPanelOpen(false); setMonitorMode("normal"); };
  const configurationTabs = node ? (["configuration", "input", "map_test", "output", "advanced", "errors", "documentation"] as const).filter((tab) =>
              (tab !== "input" || !hideActivityInput) &&
              (tab !== "map_test" || ["mapper", "transform", "ai_transform", "script_transform"].includes(node.type)),
            ).map(
              (tab) => (
                <button
                  key={tab}
                  className={!executionPanelOpen && visibleActivityTab === tab ? "active" : ""}
                  aria-current={!executionPanelOpen && visibleActivityTab === tab ? "true" : undefined}
                  onClick={() => openConfigTab(tab)}
                >
                  {tab === "configuration" ? "Configuration" : tab === "map_test" ? "Map & Test" : tab[0].toUpperCase() + tab.slice(1)}
                </button>
              ),
            ) : executionPanelOpen
    ? <button type="button" onClick={() => openConfigTab("configuration")}>Configuration</button> : <span className="configuration-tab-label">Configuration</span>;
  const executionConsole = executionPanelOpen ? <ExecutionDock mode={monitorMode}>
        <div className="pane-title"><div className="tabs execution-tabs">{editorOpen && configurationTabs}{executionTab || <span>{executionTabLabel}</span>}</div><span className="monitor-actions">
          <button title="Execution analytics" aria-label="Execution analytics" onClick={() => setAnalyticsOpen(true)}><Activity/></button>
          <button title="Execution history" aria-label="Execution history" onClick={() => setHistoryProject(project.id)}><BookOpen/></button>
          <button title="Stop execution" aria-label="Stop execution" disabled={!executionActive} onClick={stopExecution}><Square/></button>
          <button title="Close execution panel" onClick={() => { setExecutionPanelOpen(false); setMonitorMode("normal"); }}>×</button>
          <button title="Load saved project logs" onClick={loadSystemLogs}><HardDrive/></button>
          {savedLogView && <button type="button" onClick={() => setSystemLogInfo(null)}>Return to execution logs</button>}
          <button title="Download saved project logs" onClick={downloadSystemLogs}><Download/></button>
          <button title={monitorMode === "expanded" ? "Restore execution panel" : "Expand execution panel"} onClick={() => setMonitorMode((mode) => mode === "expanded" ? "normal" : "expanded")}><Maximize2/></button>
          <button title={monitorMode === "fullscreen" ? "Exit full screen" : "Open execution panel full screen"} onClick={() => setMonitorMode((mode) => mode === "fullscreen" ? "normal" : "fullscreen")}>{monitorMode === "fullscreen" ? <Minimize2/> : <Square/>}</button>
        </span></div>
        <div className="run-state" data-status={debugState?.status || runtimeState?.status || (busy ? "starting" : "idle")}>
          <span />{" "}
          {debugState
            ? `${debugState.status} · ${logEnvironment} · stack ${debugState.callStack?.length || 0}`
            : `${runtimeState?.status || (busy ? "starting" : "Runtime")} · ${logEnvironment}`}
          {debugState?.currentActivityId && executionActive && <button type="button"
            onClick={() => inspectDebugActivity(debugState.currentTaskId, debugState.currentActivityId)}>Go to {debugActivityNames[0] || "current activity"}</button>}
          <label className="keep-execution-panel"><input type="checkbox" checked={keepExecutionPanelOpen}
            onChange={event => setKeepExecutionPanelOpen(event.target.checked)}/>Keep open after execution</label>
        </div>
        <div className="execution-console-content"><div className="execution-summary">
        {runtimeState?.subtaskTest && runtimeState.status === "completed" && <section className="subtask-test-output">
          <label>Subtask test output<textarea readOnly spellCheck={false} value={JSON.stringify(runtimeState.output ?? {}, null, 2)}/></label>
        </section>}
        {savedLogView && <div className="system-log-info"><b>SYSTEM LOG · {String(savedLogView.environment || project.active_environment).toUpperCase()}</b><span title={savedLogView.path}>{savedLogView.path}</span><small>{savedLogView.configuredDirectory ? "Configured by runtime.logDirectory" : "Default Studio data directory"} · {(Number(savedLogView.maxBytes || 0) / 1024 / 1024).toFixed(0)} MB · {savedLogView.backupCount} rolling archives</small></div>}
        {runtimeState?.lastExecution && <section className="runtime-job-summary">
          <header><b>LAST EXECUTION</b><button title="Copy correlation ID" onClick={() => navigator.clipboard.writeText(runtimeState.lastExecution.correlationId)}><ClipboardCopy/></button></header>
          <dl><div><dt>Correlation ID</dt><dd>{runtimeState.lastExecution.correlationId}</dd></div><div><dt>Started</dt><dd>{runtimeState.lastExecution.startedAt || "—"}</dd></div><div><dt>Ended</dt><dd>{runtimeState.lastExecution.endedAt || "—"}</dd></div><div><dt>Duration</dt><dd>{Number(runtimeState.lastExecution.durationMs || 0).toFixed(1)} ms</dd></div></dl>
        </section>}
        <TrackedFieldChips fields={debugState ? debugState.trackedFields : runtimeState?.tracked_fields || runtimeState?.lastExecution?.trackedFields}/>
        <ExecutionEndpoints endpoints={endpoints} selectedTaskId={executionBatch ? batchTaskId : undefined} onDownload={browserDownload}
          onSelectTask={executionBatch ? focusBatchTask : undefined}/>
        {(() => {
          const visible = Object.values(executionOutputs).filter((record: any) => !["start", "end", "log"].includes(record.type));
          return !!visible.length && <details className="runtime-outputs" open>
          <summary>EXECUTED PATH OUTPUTS <b>{visible.length}</b></summary>
          {visible.map((record: any) => <RuntimeOutputRow key={record.activityId} record={record}/>)}
        </details>})()}
        </div><ExecutionLogView
          key={savedLogView ? "saved" : "execution"}
          entries={savedLogView ? savedLogView.entries || [] : executionLogEntries}
          active={executionActive && !savedLogView}
          dropped={savedLogView ? 0 : debugState?.logEntriesDropped || 0}
          resolveActivity={resolveLogActivity}
          taskName={taskId => project.tasks.find(item => item.id === taskId)?.name}
          onOpenActivity={selectTask}
          onDownload={report => browserDownload(new Blob([report], { type: "application/x-ndjson" }), "MINA-execution-metadata.ndjson")}
        /></div>
  </ExecutionDock> : null;

  // Why a command is not available now; the menus and Studio Commands show the text.
  const whileRunning = executionActive && "Stop the current run or debug session first";
  const noTask = !editorOpen && "Open a task first";
  const notEditable = noTask || !!task.library_origin && "This task comes from a library and is read-only";
  const editCommands: StudioCommand[] = [
      { label: "Project Search", detail: "Find project objects and their references", icon: Search, shortcut: "Ctrl+Shift+F", action: () => setProjectSearch({}) },
      { label: "Search in Contents", detail: "Find text in mappings, conditions, settings and property values", icon: TextSearch, action: () => setProjectSearch({ mode: "content" }) },
      { label: "Find and Replace", detail: "Preview and replace text across settings, mappings, conditions and property values · one Undo", icon: Replace,
        action: () => setProjectSearch({ mode: "replace" }), disabled: whileRunning },
      { label: "Undo", detail: "Restore an earlier Studio change · up to 100 levels", icon: Undo2, shortcut: "Ctrl+Z", action: undoStudio, disabled: history.past.length === 0 && !history.pendingBase && "Nothing to undo yet" },
      { label: "Redo", detail: "Restore the most recently undone change", icon: Redo2, shortcut: "Ctrl+Y", action: redoStudio, disabled: history.future.length === 0 && "Nothing to redo" },
      { label: "Add Note", detail: "Put a note on the canvas of the open task", icon: StickyNote, action: () => addCanvasNote(), disabled: notEditable },
      { label: "HTTP Request from cURL", detail: "Paste a cURL command to add the request and its connection", icon: Globe, action: () => setCurlOpen(true), disabled: notEditable || !restInvoke && "The HTTP activities are not installed in this Studio" },
      { label: "Rename Application", detail: project.name, icon: Pencil, action: () => setRenameOpen(true) },
      { label: "Edit Environment Properties", detail: `${project.active_environment}.properties`, icon: PropertiesIcon, action: () => setPropertyEditor(project.active_environment) },
  ];
  const viewCommands: StudioCommand[] = [
      { label: paletteOpen ? "Hide Activity Palette" : "Show Activity Palette", detail: "Toggle the draggable activity library", icon: Activity, action: () => setPaletteOpen((value) => !value) },
      { label: "Expand Project Explorer", detail: "Open every project folder", icon: FolderOpen, action: () => setExplorerFolders(true) },
      { label: "Collapse Project Explorer", detail: "Close every project folder", icon: Folder, action: () => setExplorerFolders(false) },
      { label: "Fit Task", detail: "Show the entire task in the designer", icon: Maximize, action: () => fitCanvas(false), disabled: noTask || !canFitTask && "This task has no activities yet" },
      { label: "Fit Selection", detail: "Frame the selected activities or transition", icon: Focus, action: () => fitCanvas(true), disabled: noTask || !canFitSelection && "Select an activity or a transition first" },
      { label: overviewOpen ? "Hide Task Overview" : "Show Task Overview", detail: "A small map of the whole task; click in it to move the canvas", icon: MapIcon, action: () => showOverview(!overviewOpen), disabled: noTask },
      { label: ribbonHidden ? "Show Ribbon" : "Hide Ribbon", detail: "The row of buttons below the menus. Every command stays in the menus and in Commands", icon: ribbonHidden ? PanelTopOpen : PanelTopClose, action: () => {
          localStorage.setItem("mina-ribbon-hidden", ribbonHidden ? "0" : "1"); setRibbonHidden(!ribbonHidden); } },
        { label: configHidden ? "Show Settings Panel" : "Hide Settings Panel", detail: "The settings below the canvas. Hide them to give the canvas the whole height", icon: configHidden ? PanelBottomOpen : PanelBottomClose, action: () => setConfigHidden(value => !value), disabled: noTask },
      { label: "Reset Canvas Zoom", detail: "Return designer to 100%", icon: Workflow, action: () => zoomCanvas(1), disabled: noTask },
  ];
  // The Insights menu: understand the open project and tidy it up.
  const insightCommands: StudioCommand[] = [
      { label: "MINA Review", detail: "Check the whole application: mapping issues, problems and suggestions", icon: ClipboardCheck, action: () => setReport("review") },
      { label: "Call Map", detail: "See which task calls which Subtask, and Subtasks no Starter reaches", icon: Network, action: () => setCallMapOpen(true) },
      { label: "Design Document", detail: "Download task diagrams, steps and connections as one HTML page", icon: BookOpen, action: () => void downloadDesignDocument() },
      { label: "Task Picture", detail: "Download the open task as a PNG picture", icon: ImageDown, action: () => void downloadTaskPicture(), disabled: noTask || !nodes.length && "This task has no activities yet" },
      { label: "Property Usage", detail: "Every property, its value, and each place that reads it", icon: ListTree, action: () => setReport("properties") },
      { label: "Compare Environments", detail: "See missing and different property values side by side", icon: GitCompare, action: () => setEnvironmentCompareOpen(true) },
      { label: "External Systems", detail: "Hosts and ports this project connects to, per environment · CSV for firewall requests", icon: Server, action: () => setReport("systems") },
      { label: "Failure Handling", detail: "Retries and error paths of every call to another system", icon: ShieldAlert, action: () => setReport("failures") },
      { label: "Unused Items", detail: "Connections, schemas, Subtasks and properties nothing refers to", icon: Unlink, action: () => setProjectSearch({ mode: "unused" }) },
      { label: "Arrange Task", detail: "Line up activities and loops from left to right in execution order · one Undo", icon: Workflow, action: () => void arrangeCurrentTask().catch(() => setLogs([{ level: "ERROR", message: "Studio could not load Arrange Task. Try again." }])),
        disabled: notEditable || !nodes.length && "This task has no activities yet" || whileRunning },
      { label: "Version History", detail: "Saved versions of this project: compare with the current project, restore, or name a checkpoint", icon: HistoryIcon, action: () => setVersionsOpen(true) },
      { label: "Activity Snippets", detail: "Save selected activities as a reusable snippet or insert a saved one", icon: ClipboardCopy, action: () => setSnippetsOpen(true) },
  ];
  // Reached from View → Themes, and searchable in Studio Commands.
  const themeCommands: StudioCommand[] = [
      { label: animatedThemes ? "Disable animated themes" : "Enable animated themes", detail: "Show or hide dynamic themes for this user", icon: Sparkles, action: () => setAnimatedThemes(value => !value) },
      ...themeOptions.filter(option => animatedThemes || !isDynamicTheme(option.value))
        .map(option => ({ label: `Theme · ${option.label}`, detail: option.detail, icon: option.value === theme ? CheckCircle2 : Workflow, action: () => setTheme(option.value) })),
  ];
  const runCommands: StudioCommand[] = [
      { section: "RUN AND DEBUG", label: "Run Task", detail: "Choose a task and environment to run", icon: Zap, shortcut: "F5", action: () => openExecutionSetup("run"), disabled: whileRunning },
      { label: "Start Debugging", detail: "Choose a task to debug with configured breakpoints", icon: Bug, shortcut: "F6", action: () => openExecutionSetup("debug"), disabled: whileRunning },
      { label: "Continue", detail: "Resume the paused debug session", icon: CirclePlay, action: () => debugAction("continue"), disabled: debugState?.status !== "paused" && "No debug session is paused" },
      { label: "Stop Execution", detail: "Stop the active run, listener deployment, or debug session", icon: Square, action: stopExecution, disabled: !executionActive && "Nothing is running" },
      { label: "Test Subtask", detail: "Validate Start input and run a Subtask directly", icon: CirclePlay, action: () => openExecutionSetup("subtask"), disabled: whileRunning || !project.tasks.some(item => item.kind === "subtask" && !item.library_origin) && "This project has no Subtask of its own" },
      { label: "Debug with Input", detail: "Start a task paused with a JSON payload", icon: Bug, action: () => openExecutionSetup("debug-input"), disabled: whileRunning },
      { label: "Start Activity Testing", detail: "Start paused; provide test data without automatically starting listeners", icon: Bug, action: () => debug(undefined, true), disabled: whileRunning || noTask },
      { label: "Execution Setup", detail: "Choose a task and environment and review execution readiness", icon: Settings2, action: () => openExecutionSetup("run"), disabled: whileRunning },
      { label: "Debug Breakpoints", detail: "Configure task breakpoints, hit counts, and logpoints", icon: Bug,
        action: () => { setDebugToolsSection(0); setDebugToolsOpen(true); } },
      { section: "RESULTS", label: "Execution & Debug", detail: "Open runtime output", icon: Bug, action: () => { setExecutionPanelOpen(true); window.setTimeout(() => focusStudioPanel(".monitor"), 0); } },
      { label: "Execution History", detail: "Open previous Run and Debug executions", icon: BookOpen, action: () => setHistoryProject(project.id) },
      { label: "Debug Trace & Metrics", detail: "Inspect the latest debug session's paths and timings", icon: Activity, action: () => setDebugTraceTab("threads"), disabled: !traceSessionId && "Debug a task first to see its trace" },
      { label: "Execution Analytics", detail: "Timings, bottlenecks and graph reports", icon: Activity, action: () => setAnalyticsOpen(true) },
      { section: "TEST AND VALIDATE", label: "Attention", detail: "See everything still to set up before this project can run", icon: AlertTriangle, action: () => setAttentionOpen(true), disabled: closed },
      { label: "MYPYUnit", detail: "Run automated flow suites with mocks and invocation checks", icon: ShieldCheck, action: () => setMypyUnitOpen(true), disabled: whileRunning },
      { label: "Test All Connections", detail: "Check every shared connection with one environment's values", icon: ShieldCheck, action: () => setConnectionTestOpen("") },
      { label: "Validate Current Task", detail: "Check flow, mappings, connections, and configuration", icon: ShieldCheck, action: () => runValidation("task"), disabled: noTask },
      { label: "Validate Project", detail: "Check every task, environment, mapping, and package", icon: ShieldCheck, action: () => runValidation("project") },
      { label: "Review Findings", detail: "Recheck the last validation scope and resume the review", icon: ShieldCheck, action: refreshValidation, disabled: !currentValidation && "Validate a task or the project first" },
  ];
  const windowCommands: StudioCommand[] = [
      { label: "Project Explorer", detail: "Move focus to the project tree", icon: FolderOpen, action: () => focusStudioPanel(".explorer") },
      { label: "Canvas", detail: "Move focus to the canvas of the open task", icon: PencilRuler, action: () => focusStudioPanel(".canvas"), disabled: noTask },
      { label: "Configuration", detail: "Move focus to activity configuration", icon: Settings2, action: () => focusStudioPanel(".config"), disabled: noTask || executionPanelOpen && "Close the Execution panel to see the configuration" },
      { label: "Reopen Closed Task Tab", detail: lastClosedTask ? lastClosedTask.name : "No recently closed task tabs", icon: Undo2, action: reopenTaskTab, disabled: !lastClosedTask },
  ];
  const toolCommands: StudioCommand[] = [
      { label: "XML Editor", detail: "Open, edit, and format XML, XSD, and WSDL files", icon: CodeXml, action: () => setDeveloperTool("xml") },
      { label: "JSON Editor", detail: "Open, edit, and format JSON files", icon: Braces, action: () => setDeveloperTool("json") },
      { label: "Compare Files", detail: "Side-by-side text or binary file comparison", icon: Scissors, action: () => setDeveloperTool("compare") },
      { label: "Large File Viewer", detail: "Open large logs, text, and binary files in bounded windows", icon: FolderOpen, action: () => setDeveloperTool("text") },
      { label: "URL Inspector", detail: "Inspect HTTP URLs and decode query parameters locally", icon: Globe, action: () => setDeveloperTool("url") },
      { label: "CSV Preview", detail: "Preview comma-, semicolon-, and tab-delimited records", icon: Database, action: () => setDeveloperTool("csv") },
      { label: "Schedule Lab", detail: "List the next runs of a cron schedule in any time zone", icon: CalendarClock, action: () => setDeveloperTool("schedule") },
      { label: "Payload Budget", detail: "Measure UTF-8 or file bytes and check Base64 overhead against a message limit", icon: Ruler, action: () => setDeveloperTool("budget") },
      { label: "Payload Masking", detail: "Mask selected JSON fields locally before sharing test data", icon: Shield, action: () => setDeveloperTool("mask") },
      { label: "Event Fixture Lab", detail: "Build CloudEvents JSON and HTTP test fixtures", icon: Radio, action: () => setDeveloperTool("event") },
      { label: "Encoding Lab", detail: "Convert UTF-8 text, Base64, Base64URL, and hex", icon: Binary, action: () => setDeveloperTool("encoding") },
      { label: "Retry Planner", detail: "Estimate retry timing, backoff, and deadline headroom", icon: Clock, action: () => setDeveloperTool("retry") },
      { label: "Timestamp Converter", detail: "Convert offset timestamps and Unix seconds or milliseconds", icon: Clock, action: () => setDeveloperTool("timestamp") },
      { label: "JSON Lines Validator", detail: "Validate JSONL and NDJSON by line and export valid records", icon: ShieldCheck, action: () => setDeveloperTool("json-lines") },
      { label: "Password Encryption", detail: "Encrypt passwords or decrypt values saved by this Studio runtime", icon: Shield, action: () => setDeveloperTool("password") },
      { label: "Developer Toolkit", detail: "Decode JWTs, encode text, hash, convert times, explain cron, convert JSON/XML/YAML, infer schemas, test regex, and diff payloads locally", icon: Wrench, action: () => setDeveloperTool("toolkit") },
  ].sort((left, right) => left.label.localeCompare(right.label, "en"));
  const menuToolCommands: StudioCommand[] = [
      { label: "TCP Port Check", detail: "Check whether a hostname or IP address accepts a TCP connection on a port", icon: Cable, action: () => setDeveloperTool("tcp-port") },
      { label: "JSON Pointer Inspector", detail: "Find and copy the exact JSON value at a field path", icon: Braces, action: () => setDeveloperTool("json-pointer") },
      { label: "Line Ending Converter", detail: "Count mixed line endings and convert UTF-8 text to LF or CRLF", icon: ArrowDown, action: () => setDeveloperTool("line-endings") },
      { label: "Query String Builder", detail: "Encode URL parameters with repeated names and empty values", icon: Link2, action: () => setDeveloperTool("query") },
      { label: "Checksum", detail: "Calculate and verify SHA-2 hashes for text or files", icon: Hash, action: () => setDeveloperTool("checksum") },
      { label: "UUID Generator", detail: "Generate random version 4 UUIDs for test data and correlation IDs", icon: Fingerprint, action: () => setDeveloperTool("uuid") },
      { label: "Record Join Preview", detail: "Match a batch against reference rows using a key", icon: Link2, action: () => setDeveloperTool("record-join") },
      { label: "Record Set Diff", detail: "Find inserted, updated and deleted records between snapshots", icon: Database, action: () => setDeveloperTool("record-diff") },
      ...toolCommands,
  ].sort((left, right) => left.label.localeCompare(right.label, "en"));
  const helpCommands: StudioCommand[] = [
      { label: "MINA Documentation", detail: "Searchable product reference, activity tabs and downloadable PDF", icon: BookOpen, action: () => window.open("/help/index.html", "_blank", "noopener") },
      { label: "Function Reference", detail: "Find any mapping or XPath function and try it with your own values", icon: SquareFunction, action: () => setFunctionReference(true) },
      { label: "Keyboard Shortcuts", detail: "Designer and runtime commands", icon: Settings2, action: () => setHelpDialog("shortcuts") },
      ...(paletteGroupsUserManaged() ? [{ label: "Transports and Connectors", detail: "Choose the transports shown in the activity palette", icon: Cable, action: () => setHelpDialog("transports") }] : []),
      { label: "Diagnostic Reporting", detail: "Anonymous email reporting status", icon: Activity, action: () => setHelpDialog("diagnostics") },
      { label: "About MINA", detail: "Product and project information", icon: Workflow, action: () => setHelpDialog("about") },
      { label: "Third-party licenses", detail: "Licenses, notices and software inventory", icon: BookOpen, action: () => window.open("/legal/index.html", "_blank", "noopener,noreferrer") },
  ];
  const applyJiraStory = (change: JiraStoryChange, origin = "Jira story") => {
    if (executionActive) throw new Error("Stop the active execution before changing the design.");
    if (change.scope === "project") {
      const name = studioObjectName(change.draft.name);
      const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "jira-integration";
      const suffix = Array.from(crypto.getRandomValues(new Uint8Array(8)), byte => byte.toString(16).padStart(2, "0")).join("");
      const next = seedAddedProtocols(undefined, normalizeProject({
        ...change.draft, id: `${base}-${suffix}`, packaging: { ...change.draft.packaging, artifact_name: base },
      }));
      setJiraStoryOpen(false);
      workspace.open({ project: next, saved: false, message: `Created ${name} from a Jira story. Validate the project and save it.` });
      return;
    }

    const target = project.tasks.find(item => item.id === change.taskId);
    const transition = jiraInsertionTransitions(target).find(item => item.id === change.transitionId);
    if (project !== change.baseline || !target || !transition) throw new Error("The flow changed. Generate a new preview.");
    const fragment = change.draft.tasks[0];
    if (!fragment?.activities.length) throw new Error("The draft contains no activities to insert.");

    const resourceNames = new Set(project.resources.map(item => item.name.toLowerCase()));
    const resourceIds = new Set(project.resources.map(item => item.id.toLowerCase()));
    const connectionIds = new Map<string, string>();
    const resources: Resource[] = [];
    for (const item of change.draft.resources) {
      const binding = change.connectionBindings[item.id];
      if (binding) {
        const existing = project.resources.find(resource => resource.id === binding && resource.type === item.type && !resource.library_origin);
        if (!existing) throw new Error("The selected connection is unavailable. Generate a new preview.");
        connectionIds.set(item.id, existing.id);
        continue;
      }
      const id = uniqueActivityName(`jira-${item.id}`, resourceIds);
      connectionIds.set(item.id, id);
      resources.push({ ...item, id, name: uniqueActivityName(studioObjectName(item.name), resourceNames) });
    }
    const schemas = change.draft.schemas;
    const sameSchemaName = (left: SchemaDoc, right: SchemaDoc) =>
      packagePath(left.package_path).toLowerCase() === packagePath(right.package_path).toLowerCase() &&
      studioNameKey(left.name) === studioNameKey(right.name);
    if (schemas.some((schema, index) =>
      [...project.schemas, ...schemas.slice(0, index)].some(item => item.id === schema.id || sameSchemaName(item, schema))
    )) throw new Error("A draft schema conflicts with a workspace schema. Refine the story to avoid adding that schema.");

    const used = new Set(target.activities.flatMap(item => [item.id.toLowerCase(), item.name.toLowerCase()]));
    const draftNames = new Set(fragment.activities.flatMap(item => [item.id.toLowerCase(), item.name.toLowerCase()]));
    const aliases = new Map<string, string>();
    const names = fragment.activities.map(item => {
      const base = activityReferenceName(item.name);
      const name = uniqueActivityName(used.has(base.toLowerCase()) ? `Jira-${base}` : base, used);
      const finalName = name !== item.id && draftNames.has(name.toLowerCase())
        ? uniqueActivityName(`Jira-${name}`, new Set([...used, ...draftNames])) : name;
      used.add(finalName.toLowerCase());
      aliases.set(item.id, finalName);
      aliases.set(item.name, finalName);
      return finalName;
    });
    const rewriteConfig = (value: unknown): any => {
      if (Array.isArray(value)) return value.map(rewriteConfig);
      if (value && typeof value === "object") return Object.fromEntries(Object.entries(value).map(([key, item]) => [
        key, key === "resourceId" && typeof item === "string" && connectionIds.has(item) ? connectionIds.get(item) : rewriteConfig(item),
      ]));
      return value;
    };
    const y = target.activities.reduce((bottom, item) => Math.max(bottom, item.position.y + 140), 120);
    const activities = fragment.activities.map((item, index) => ({
      ...item, id: names[index], name: names[index], position: { x: 80 + 190 * index, y },
      config: rewriteConfig(rewriteReferences(shortActivityReferences(item.config, () => true), Object.fromEntries(aliases))),
    }));
    const transitionIds = new Set(target.transitions.map(item => item.id.toLowerCase()));
    const insertedEdges: Edge[] = activities.map((item, index) => ({
      id: uniqueActivityName(`${transition.id}-jira-${index + 1}`, transitionIds),
      source: item.id, target: activities[index + 1]?.id ?? transition.target, type: "success", color: transition.color,
    }));
    const next = seedAddedProtocols(project, {
      ...project, active_task_id: target.id, resources: [...project.resources, ...resources], schemas: [...project.schemas, ...schemas],
      tasks: project.tasks.map(item => item.id === target.id ? {
        ...target, activities: [...target.activities, ...activities],
        transitions: [...target.transitions.map(edge => edge.id === transition.id ? { ...edge, target: activities[0].id } : edge), ...insertedEdges],
      } : item),
    });
    setProject(next);
    setOpenTaskIds(current => [...new Set([...current, target.id])]);
    setSelected(activities[0].id); setSelectedIds([activities[0].id]); setSelectedResource(null); setSelectedEdge(null);
    setJiraStoryOpen(false);
    setAiFlowRequirement(null);
    setLogs([{ level: "INFO", message: `Inserted ${activities.length} activities from ${origin} into ${target.name}. Validate the task before running.` }]);
  };
  const commandGroups = commandsOpen ? [
    { label: "Project", commands: [
      { label: "New Project", detail: "Create a MINA application", icon: Plus, action: newProject },
      { label: "Jira Story", detail: "Draft an integration from a Jira issue or pasted story", icon: Ticket, action: () => setJiraStoryOpen(true), disabled: executionActive },
      { label: "Open Project", detail: "Browse a package or project folder", icon: FolderOpen, action: openGenericProject },
      { label: "Explore Samples", detail: "Browse installed examples", icon: Blocks, action: () => setSampleGalleryOpen(true) },
      { label: "Save Project", detail: "Save to the project’s current location", icon: Save, shortcut: "Ctrl+S", action: save },
      { label: "Package Project", detail: "Configure a deployment archive", icon: Package, action: () => setPackageOpen(true) },
    ] },
    { label: "Edit", commands: editCommands },
    { label: "View", commands: [...viewCommands, ...themeCommands] },
    { label: "Insights", commands: insightCommands },
    { label: "Run", commands: runCommands },
    { label: "Window", commands: windowCommands },
    { label: "Help", commands: helpCommands },
  ] : [];

  if (closed)
    return (
      <><ProjectWelcome
        createProject={newProject}
        buildProject={() => setHomeBuildOpen(true)}
        importProject={importProject}
        importFromFileSystem={importFromFileSystem}
        importProjectFolder={importProjectFolder}
        importLibraryFile={importLibraryFile}
        importError={logs[logs.length - 1]?.level === "ERROR" ? String(logs[logs.length - 1].message) : ""} clearImportError={() => setLogs([])}
        openSavedProjects={workspace.savedProjects}
        openDeployments={workspace.deployments}
        appearance={appearance}
        runtimeWork={workStatus}
        onTryTool={openToolExample}
      />
      {developerTool && <DeveloperToolDialogs key={developerTool.tool} {...developerTool} onClose={closeDeveloperTool} onDownload={browserDownload}/>}
      {studioChoiceDialog}
      {homeBuildOpen && <HomeProjectBuildDialog onClose={() => setHomeBuildOpen(false)} onDownload={browserDownload}
        onJiraApply={change => { applyJiraStory(change); setHomeBuildOpen(false); }}
        onCreate={(draft, source) => {
          const name = studioObjectName(draft.name);
          const base = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "project";
          const next = seedAddedProtocols(undefined, normalizeProject({
            ...draft, name, id: `${base}-${newStudioId()}`,
            packaging: { ...draft.packaging, artifact_name: base },
          }));
          workspace.open({ project: next, saved: false, message: `Created ${name} from ${source}.` });
          setHomeBuildOpen(false);
        }}/>}</>
    );
  return (
    <div className="app monitor-hidden" style={{ "--explorer-width": `${explorerWidth}px` } as React.CSSProperties} onClick={() => setMenu(null)}>
      <nav className="menu-bar">
        <StudioMenu label="File" file open={menu === "file"} toggle={() => setMenu(menu === "file" ? null : "file")} close={() => setMenu(null)}>
          <FileMenu ApplicationIcon={IntegrationApplicationIcon} dismiss={() => setMenu(null)} newProject={newProject} exitStudio={exitStudio} save={save} saveJson={saveJsonFile} exportProject={exportGenericProject} importProject={openGenericProject} importProjectFolder={importProjectFolder} openLibraries={openLibraries} openProjects={workspace.savedProjects} deployments={workspace.deployments} sampleProjects={() => setSampleGalleryOpen(true)} catchAI={openCatchAI} closeProject={closeProject} deleteProject={deleteCurrent}/>
        </StudioMenu>
        {([["Edit", "edit", editCommands], ["View", "view", viewCommands], ["Insights", "insights", insightCommands], ["Run", "run", runCommands],
          ["Tools", "tools", menuToolCommands], ["Window", "window", windowCommands], ["Help", "help", helpCommands]] as const).map(([label, id, commands]) =>
          <StudioMenu key={id} label={label} open={menu === id} toggle={() => setMenu(menu === id ? null : id)} close={() => setMenu(null)}>
            <MenuCommands commands={commands} dismiss={() => setMenu(null)}/>
            {id === "view" && <StudioSubMenu label="Themes" detail={`Current: ${themeOptions.find(option => option.value === theme)?.label ?? "Default"}`} icon={Palette}>
              <button type="button" onClick={() => { setMenu(null); themeCommands[0].action(); }}>
                <Sparkles/><span><b>{themeCommands[0].label}</b><small>{themeCommands[0].detail}</small></span></button>
              {themeOptions.filter(option => animatedThemes || !isDynamicTheme(option.value)).map(option =>
                <button type="button" key={option.value} aria-pressed={option.value === theme} onClick={() => { setMenu(null); setTheme(option.value); }}>
                  {option.value === theme ? <CheckCircle2/> : <Palette/>}<span><b>{option.label}</b><small>{option.detail}</small></span></button>)}
            </StudioSubMenu>}
          </StudioMenu>)}
        <button className="studio-commands-trigger" type="button" title="Studio Commands (Ctrl+Shift+P)" aria-label="Studio Commands"
          aria-haspopup="dialog" aria-keyshortcuts="Control+Shift+P Meta+Shift+P" onClick={() => setCommandsOpen(true)}><Search aria-hidden="true"/><span>Commands</span></button>
        <label className="menu-environment" title="The property values that mappings, connection tests, Run and Debug use">Environment
          <select value={project.active_environment} onChange={event => { const name = event.target.value; setProject(current => ({ ...current, active_environment: name })); }}>
            {Object.keys(project.properties).map(name => <option key={name} value={name} disabled={!studioEnvironmentEnabled(name)}>{name.toUpperCase()}</option>)}
          </select></label>
        <span className="menu-spacer" />
        <FontControl scope="Screen" value={screenFont} onChange={setScreenFont} />
        <ThemePicker appearance={appearance} />
      </nav>
      <div className={`studio-ribbon-stack${ribbonHidden ? " ribbon-hidden" : ""}`}>
      <StudioRibbon
        selectedCount={selectedIds.length}
        newProject={newProject}
        openProject={workspace.savedProjects}
        deployments={workspace.deployments}
        importProject={openGenericProject}
        openProjectSource={openGenericProject}
        importProjectFolder={importProjectFolder}
        openLibraries={openLibraries}
        save={save}
        exportProject={exportGenericProject}
        packageProject={() => setPackageOpen(true)}
        sampleProjects={() => setSampleGalleryOpen(true)}
        closeProject={closeProject}
        run={() => openExecutionSetup("run")}
        debug={() => openExecutionSetup("debug")}
        debugBreakpoints={() => { setDebugToolsSection(0); setDebugToolsOpen(true); }}
        stop={stopExecution}
        executionMonitor={openExecutionMonitor}
        executionHistory={() => setHistoryProject(project.id)}
        executionAnalytics={() => setAnalyticsOpen(true)}
        mypyUnit={() => setMypyUnitOpen(true)}
        executionSetup={() => openExecutionSetup("run")}
        navigation={navigationActions}
        projectSearch={() => setProjectSearch({})}
        executionActive={executionActive}
        aiBuild={() => setAiBuilderOpen(true)}
        jiraStory={() => setJiraStoryOpen(true)}
        apiBlueprint={() => setApiBlueprintOpen(true)}
        eventContracts={() => setEventContractsOpen(true)}
        tools={toolCommands}
        catchAI={openCatchAI}
        validateTask={() => runValidation("task")}
        validateProject={() => runValidation("project")}
        reviewValidation={currentValidation ? refreshValidation : undefined}
        undo={undoStudio}
        cut={cutSelection}
        copy={copySelection}
        paste={pasteSelection}
        alignVertical={() => alignSelection("vertical")}
        alignHorizontal={() => alignSelection("horizontal")}
        moveUp={() => moveSelection(0, -24)}
        moveDown={() => moveSelection(0, 24)}
      />
      {debugState && !["completed", "failed", "stopped"].includes(debugState.status) && <DebugRibbon state={debugState} act={debugAction} stop={stopExecution} openLogs={() => { setExecutionPanelOpen(true); setMonitorMode("normal"); }} openJobData={() => setJobDataOpen(true)} openTools={(section: number) => { setDebugToolsSection(section); setDebugToolsOpen(true); }} runToSelected={() => selected && debugAction("run_to", { activity_id: selected, task_id: task.id })} canRunTo={!!selected} setNextToSelected={() => selected && debugAction("set_next", { activity_id: selected, task_id: task.id })} canSetNext={!!selected && task.id === debugState.currentTaskId && selected !== debugState.currentActivityId} openTrace={setDebugTraceTab} inspectCurrent={() => inspectDebugActivity(debugState.currentTaskId, debugState.currentActivityId)} />}
      {debugState && debugCommandError && <div className="debug-command-error" role="alert">{debugCommandError}<button type="button" onClick={() => setDebugCommandError("")} aria-label="Dismiss debugger message">×</button></div>}
      {executionBatch && <label className="execution-batch-select">Execution task
        <select value={batchTaskId} onChange={event => focusBatchTask(event.target.value)}>
          {executionBatch.tasks.map(item => <option key={item.taskId} value={item.taskId}>{item.packagePath ? `${item.packagePath} / ` : ""}{item.name} · {item.status}</option>)}
        </select>
      </label>}
      </div>
      <aside className="explorer">
        <div className="explorer-width-splitter" title="Drag left or right to resize Project Explorer" onPointerDown={(event) => { event.preventDefault(); event.stopPropagation(); explorerSplit.current = { x: event.clientX, width: explorerWidth }; }}><span /></div>
         <div className="pane-title">PROJECT EXPLORER</div>
        <ExplorerFilter query={explorerFilter} onQuery={setExplorerFilter} tree={explorerTree}
          onExpand={() => setExplorerFolders(true)} onCollapse={() => { setExplorerFilter(""); setExplorerFolders(false); }}/>
        <div ref={explorerTree} className="tree project-tree" style={{ height: treeHeight }}
          onClickCapture={event => { const row = (event.target as Element).closest(".tree-row"); if (row && !row.hasAttribute("aria-expanded")) setSelectedFolder(""); }}
          onDragOver={event => { if (event.dataTransfer.types.includes("Files")) { event.preventDefault(); event.dataTransfer.dropEffect = "none"; } }}
          onKeyDown={event => explorerKeyDown(event, {
            rename: item => explorerRename(item.type, item.id), renameProject: () => setRenameOpen(true),
            remove: item => void explorerRemove(item.type, item.id), copy: item => explorerCopy(item.type, item.id),
            duplicate: (item, target) => explorerDuplicate(item.type, item.id, target.root, target.path), paste: target => explorerPaste(target.root, target.path),
          })}>
          {inExplorer && ![...Object.values(explorerItems), explorerEnvironments, explorerSuites, explorerFiles].some(items => items.length) &&
            <p className="explorer-filter-empty" role="status">No task, connection, file, schema, environment or test matches “{explorerFilter.trim()}”.</p>}
          <div className="explorer-application">
            <button
              className="tree-row application-row"
              data-navigation-key="project"
              title={project.name}
              onClick={() => navigateTo({ kind: "project" })}
              onDoubleClick={() => setRenameOpen(true)}
              onContextMenu={(e) => { e.preventDefault(); setMenu({ type: "application", x: e.clientX, y: e.clientY }); }}
            >
              <IntegrationApplicationIcon className="folder" />
              <b className="explorer-item-name">{project.name}</b>
            </button>
            <button type="button" className="explorer-rename-application" aria-label="Rename application"
              title="Rename application" onClick={() => setRenameOpen(true)}><Settings2 /></button>
          </div>
          <TreeLevel>
          <TreeNode>
          <button
            className={folderRow("Tasks")}
            aria-expanded={explorerOpen("Tasks")}
            data-explorer-root="tasks"
            title="Right-click to create a task"
            onClick={folderClick(() => setSelectedFolder("Tasks"), () => toggleFolder("Tasks"))}
            onContextMenu={(e) => {
              e.preventDefault();
              setMenu({ type: "tasks", x: e.clientX, y: e.clientY });
            }}
          >
            <TreeBox open={explorerOpen("Tasks")}/>
            <Network aria-hidden="true" /> Tasks <small>{explorerItems.tasks.length}</small>
          </button>
          {explorerOpen("Tasks") &&
            <PackageTree {...packageTreeProps("tasks")} items={explorerItems.tasks} renderItem={t => {
              const mode = taskEntryMode(t);
              return (
                <button
                  key={t.id}
                  data-navigation-key={locationKey({ kind: "task", id: t.id })}
                  data-explorer-package={packagePath(t.package_path)}
                  draggable
                  onDragStart={event => startExplorerDrag(event, "tasks", project.id, t.id)}
                  className={`tree-row explorer-task-row ${mode} ${editorOpen && t.id === task.id ? "active" : ""}`}
                  onClick={() => selectTask(t.id)}
                  onDoubleClick={(e) => { e.preventDefault(); e.stopPropagation(); setRenameExplorerItem({type:"task",id:t.id}); }}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    setMenu({ type: "task", id: t.id, path: packagePath(t.package_path), x: e.clientX, y: e.clientY });
                  }}
                >
                  <TaskEntryIcon mode={mode} />
                  <span className="explorer-item-name" title={t.name}>{t.name}</span>{taskChangeDot(t.id)}
                </button>
              );
            }}/>}
          </TreeNode>
          <TreeNode>
          <button
            className={folderRow("Resources")}
            aria-expanded={explorerOpen("Resources")}
            data-explorer-root="resources-root"
            onClick={folderClick(() => setSelectedFolder("Resources"), () => toggleFolder("Resources"))}
            onContextMenu={(e) => { e.preventDefault(); setMenu({ type: "resources-root", x: e.clientX, y: e.clientY }); }}
          >
            <TreeBox open={explorerOpen("Resources")}/>
            <Boxes /> Resources
          </button>
          {explorerOpen("Resources") && (
            <TreeLevel>
              <TreeNode>
              <button
                className={folderRow("Connections")}
                aria-expanded={explorerOpen("Connections")}
                data-explorer-root="resources"
                title="Right-click to create a shared connection"
                onClick={folderClick(() => setSelectedFolder("Connections"), () => toggleFolder("Connections"))}
                onContextMenu={(e) => {
                  e.preventDefault();
                  setMenu({ type: "resources", x: e.clientX, y: e.clientY });
                }}
              >
                <TreeBox open={explorerOpen("Connections")}/>
                <Cable /> Connections <small>{project.resources.filter(item => (!item.library_origin || item.library_origin.public) && (!inExplorer || inExplorer(item.library_origin ? "" : packagePath(item.package_path), item.name, item.type))).length}</small>
              </button>
              {explorerOpen("Connections") &&
                <PackageTree {...packageTreeProps("resources")} items={explorerItems.resources} renderItem={r => (
                  <button
                    className={`tree-row ${!selectedFolder && selectedResource === r.id || (shownLocation?.kind === "resource" && shownLocation.id === r.id) ? "active" : ""}`}
                    key={r.id}
                    data-navigation-key={locationKey({ kind: "resource", id: r.id })}
                    data-explorer-package={packagePath(r.package_path)}
                    draggable
                    onDragStart={event => startExplorerDrag(event, "resources", project.id, r.id)}
                    onContextMenu={(e) => { e.preventDefault(); setMenu({ type: "resource", id: r.id, path: packagePath(r.package_path), x: e.clientX, y: e.clientY }); }}
                    onClick={() => navigateTo({ kind: "resource", id: r.id })}
                  >
                    <ResourceVendorIcon type={r.type} role={r.config?.connectorMode}/>
                    <span className="explorer-item-name" title={r.name}>{r.name}</span>
                    <small>{r.type}</small>
                  </button>
                )}>{libraryConnections}</PackageTree>}
              </TreeNode>
              <ResourceFolders project={project} open={open} matches={inExplorer} readOnly={executionActive}
                toggle={toggleFolder} selected={selectedFolder} select={setSelectedFolder}
                onLibraries={openLibraries} onLookups={setLookupOpen} onSharedVariables={setSharedVariablesOpen}
                onTaskVariables={openTaskVariables} onReferences={target => setProjectSearch({target})} onOpenReference={openDeleteReference}
                onChange={apply => setProject(current => apply(current))}/>
              <ExplorerFiles project={project} matches={inExplorer || undefined} readOnly={executionActive} open={open} toggle={toggleFolder} selected={selectedFolder} select={setSelectedFolder}
                dialog={filesDialog} setDialog={setFilesDialog} onChange={apply => setProject(current => apply(current))} onOpenReference={openDeleteReference} onDownload={browserDownload}
                notify={(level, message) => level === "WARN" ? explorerWarning(message) : setLogs(current => [...current, { level, message }])}/>
            </TreeLevel>
          )}
          </TreeNode>
          <TreeNode>
          <button
            className={folderRow("Packaging")}
            aria-expanded={explorerOpen("Packaging")}
            onClick={folderClick(() => setSelectedFolder("Packaging"), () => toggleFolder("Packaging"))}
            onContextMenu={(e) => { e.preventDefault(); setMenu({ type: "packaging", x: e.clientX, y: e.clientY }); }}
          >
            <TreeBox open={explorerOpen("Packaging")}/>
            <Package /> Packaging
          </button>
          {open.Packaging && !inExplorer && (
            <TreeLevel><TreeNode><button className="tree-row" onClick={() => setPackageOpen(true)}
              onContextMenu={event => { event.preventDefault(); setMenu({type:"artifact", x:event.clientX, y:event.clientY}); }}>
              <Package />
              <span className="explorer-item-name">{project.packaging?.artifact_name || project.id}-{project.packaging?.version || "1.0.0"}</span>
            </button></TreeNode></TreeLevel>
          )}
          </TreeNode>
          <TreeNode>
          <button
            className={folderRow("Schemas")}
            aria-expanded={explorerOpen("Schemas")}
            data-explorer-root="schemas"
            title="Right-click to create a schema"
            onClick={folderClick(() => setSelectedFolder("Schemas"), () => toggleFolder("Schemas"))}
            onContextMenu={(e) => { e.preventDefault(); setMenu({ type: "schemas", x: e.clientX, y: e.clientY }); }}
          >
            <TreeBox open={explorerOpen("Schemas")}/>
            <CodeXml /> Schemas <small>{explorerItems.schemas.length}</small>
          </button>
          {explorerOpen("Schemas") &&
            <PackageTree {...packageTreeProps("schemas")} items={explorerItems.schemas} renderItem={s => (
              <button
                className={`tree-row ${shownLocation?.kind === "schema" && shownLocation.id === s.id ? "active" : ""}`}
                key={s.id}
                data-navigation-key={locationKey({ kind: "schema", id: s.id })}
                data-explorer-package={packagePath(s.package_path)}
                draggable
                onDragStart={event => startExplorerDrag(event, "schemas", project.id, s.id)}
                onClick={() => navigateTo({ kind: "schema", id: s.id })}
                onContextMenu={(e) => { e.preventDefault(); setMenu({ type: "schema", id: s.id, path: packagePath(s.package_path), x: e.clientX, y: e.clientY }); }}
              >
                <CodeXml />
                <span className="explorer-item-name" title={s.name}>{s.name}</span>
              </button>
            )}/>}
          </TreeNode>
          <TreeNode>
          <button
            className={folderRow("Properties")}
            aria-expanded={explorerOpen("Properties")}
            data-explorer-root="properties"
            title="Right-click to create an environment"
            onClick={folderClick(() => setSelectedFolder("Properties"), () => toggleFolder("Properties"))}
            onContextMenu={(e) => { e.preventDefault(); setMenu({ type: "properties", x: e.clientX, y: e.clientY }); }}
          >
            <TreeBox open={explorerOpen("Properties")}/>
            <PropertiesIcon aria-hidden="true"/> Properties
          </button>
          {explorerOpen("Properties") && <TreeLevel>
            {explorerEnvironments.map((name) => (
              <TreeNode key={name}><button
                title={studioEnvironmentEnabled(name) ? name : `${name} · edit only, not available for Run or Debug`}
                className={`tree-row property-file ${project.active_environment === name ? "environment-active" : ""}`}
                data-explorer-property={name}
                onContextMenu={(e) => { e.preventDefault(); setMenu({ type: "property", id: name, x: e.clientX, y: e.clientY }); }}
                onClick={() => {
                  if (studioEnvironmentEnabled(name)) setProject((p) => ({ ...p, active_environment: name }));
                  setPropertyEditor(name);
                }}
              >
                <PropertiesIcon aria-hidden="true"/>
                <span className="explorer-item-name">{name}.properties</span>
                <small>{studioEnvironmentEnabled(name) ? "" : "Edit only · "}{project.properties[name].length}</small>
              </button></TreeNode>
            ))}</TreeLevel>}
          </TreeNode>
          {(!inExplorer || explorerSuites.length > 0) && <ProjectTests suites={project.test_suites || {}} open={explorerOpen("Tests")} matches={inExplorer} readOnly={executionActive}
            toggle={() => toggleFolder("Tests")} selected={selectedFolder === "Tests"} select={() => setSelectedFolder("Tests")} onOpen={openTestSuite} onChange={changeTestSuites}/>}
          </TreeLevel>
        </div>
        <div
          className="pane-splitter"
          title="Drag up or down to resize the project tree and activity palette"
          onPointerDown={(e) => {
            e.preventDefault();
            split.current = { y: e.clientY, height: treeHeight };
          }}
        >
          <span />
        </div>
        <div className={`palette ${paletteOpen ? "" : "collapsed"}`}>
          <button
            className="pane-title palette-toggle"
            onClick={() => setPaletteOpen((x) => !x)}
          >
            {paletteOpen ? <ChevronDown /> : <ChevronRight />} ACTIVITY PALETTE{" "}
            <small>{paletteOpen ? "CLICK OR DRAG" : "OPEN"}</small>
          </button>
          {paletteOpen && <ActivityPalette packs={visiblePacks} enabled={editorOpen} open={open} onAdd={item => addActivity(item)}
            onToggle={name => setOpen(current => ({ ...current, [name]: !current[name] }))}/>}
        </div>
      </aside>
      <main className={configHidden && !executionPanelOpen ? "config-hidden" : undefined}
        style={{ "--config-height": configHidden && !executionPanelOpen ? "0px" : `${configHeight}px` } as React.CSSProperties}>
        <nav className="task-editor-tabs" aria-label="Open task editors">
          {openTaskIds.map((taskId) => {
            const openTask = project.tasks.find((item) => item.id === taskId);
            if (!openTask || openTask.library_origin) return null;
            const active = taskId === project.active_task_id;
            const mode = taskEntryMode(openTask);
            return <div key={taskId} className={`task-editor-tab ${active ? "active" : ""}`} onContextMenu={(event) => { event.preventDefault(); event.stopPropagation(); setTaskTabMenu({ taskId, x: event.clientX, y: event.clientY }); }}>
              <button className="task-tab-title" title={openTask.name} onClick={() => selectTask(taskId)}>
                <TaskEntryIcon mode={mode} />
                <span>{openTask.name}</span>{taskChangeDot(taskId)}
              </button>
              <button className="task-tab-more" aria-label={`Task tab options for ${openTask.name}`} onClick={(event) => { event.stopPropagation(); const bounds = event.currentTarget.getBoundingClientRect(); setTaskTabMenu({ taskId, x: bounds.right - 8, y: bounds.bottom + 4 }); }}>•••</button>
              <button className="task-tab-close" aria-label={`Close ${openTask.name} tab`} onClick={(event) => { event.stopPropagation(); void closeTaskTabs(taskId, "one"); }}>×</button>
            </div>;
          })}
          {executionActive && <div className="studio-execution-indicator">
            <span role="status">{executionMode === "debug" ? "Debug mode" : "Run mode"} · {executionStatusLabel}</span>
            <button type="button" className="active-execution-stop" onClick={stopExecution} title="Stop execution"><Square aria-hidden="true"/> Stop</button>
          </div>}
          {!!openTaskIds.length && <button className="task-tabs-close-all" onClick={() => void closeTaskTabs(project.active_task_id, "all")}>Close All</button>}
        </nav>
        {taskTabMenu && <ViewportMenu className="task-tab-context" aria-label="Task tab commands" role="group"
          x={taskTabMenu.x} y={taskTabMenu.y} close={() => setTaskTabMenu(null)}>
          <button onClick={() => void closeTaskTabs(taskTabMenu.taskId, "one")}>Close Tab</button>
          <button onClick={() => void closeTaskTabs(taskTabMenu.taskId, "others")}>Close Other Tabs</button>
          <button onClick={() => void closeTaskTabs(taskTabMenu.taskId, "all")}>Close All Tabs</button>
          <button disabled={openTaskIds.indexOf(taskTabMenu.taskId) === 0} onClick={() => void closeTaskTabs(taskTabMenu.taskId, "left")}>Close Tabs to the Left</button>
          <button disabled={openTaskIds.indexOf(taskTabMenu.taskId) === openTaskIds.length - 1} onClick={() => void closeTaskTabs(taskTabMenu.taskId, "right")}>Close Tabs to the Right</button>
          {lastClosedTask && <button onClick={reopenTaskTab}>Reopen Closed Task Tab</button>}
        </ViewportMenu>}
        {editorOpen ? <><div className="canvas-toolbar">
          <span title={entryMode === "unconfigured" ? "Add a Start or event activity as the task entry point" : undefined}>
            <PencilRuler aria-hidden="true"/> Canvas{entryMode === "unconfigured" && <small>Add a Start or event activity as the task entry point</small>}
          </span>
          {!task.library_origin && <button type="button" className="group-selected-button"
            onClick={() => openTaskVariables(task.id)} title="Open Task Variables in Resources"><TaskVariableIcon aria-hidden="true"/> Task Variables</button>}
          {!task.library_origin && <button type="button" className="group-selected-button tracked-fields-button" onClick={() => setTrackedFieldsFor(task.id)}
            title={task.tracked_fields?.length ? `Business keys: ${task.tracked_fields.map(field => field.name).join(", ")}` : "Record business keys (order number, customer id…) for every job of this task"}
            aria-label={`Tracked fields${task.tracked_fields?.length ? ` (${task.tracked_fields.length})` : ""}`}>
            <Tags aria-hidden="true"/> Tracked fields{!!task.tracked_fields?.length && <span className="tracked-fields-count">{task.tracked_fields.length}</span>}</button>}
          <button className="group-selected-button" disabled={!selectedIds.length} onClick={createGroup} title="Create an executable loop from the selected activities"><Workflow/> Loops</button>
          <span className="zoom canvas-view-tools" role="group" aria-label="Canvas view">
            <button type="button" className="config-panel-toggle" title={configHidden ? "Show the settings panel" : "Hide the settings panel and give the canvas its height"}
              aria-label="Settings panel" aria-pressed={!configHidden} disabled={executionPanelOpen} onClick={() => setConfigHidden(!configHidden)}>{configHidden ? <PanelBottomOpen/> : <PanelBottomClose/>}</button>
            <CanvasMagnifier canvas={canvas} zoom={zoom} taskId={task.id} />
            <button type="button" className="canvas-overview-toggle" title="Task overview" aria-label="Task overview" aria-pressed={overviewOpen} onClick={() => showOverview(!overviewOpen)}><MapIcon/></button>
            <button type="button" title="Fit task" aria-label="Fit task" disabled={!canFitTask} onClick={() => fitCanvas(false)}><Maximize/></button>
            <button type="button" title="Fit selection" aria-label="Fit selection" disabled={!canFitSelection} onClick={() => fitCanvas(true)}><Focus/></button>
            <button type="button" title="Zoom out" aria-label="Zoom out" disabled={zoom <= MIN_MANUAL_CANVAS_ZOOM} onClick={() => zoomCanvas(Math.max(MIN_MANUAL_CANVAS_ZOOM, zoom - 0.1))}>
              −
            </button>
            <button type="button" title="Reset zoom to 100%" aria-label={`Reset zoom to 100% (current ${(zoom * 100).toFixed(zoom < 0.1 ? 1 : 0)}%)`} onClick={() => zoomCanvas(1)}>
              {(zoom * 100).toFixed(zoom < 0.1 ? 1 : 0)}%
            </button>
            <button type="button" title="Zoom in" aria-label="Zoom in" disabled={zoom >= MAX_CANVAS_ZOOM} onClick={() => zoomCanvas(Math.min(MAX_CANVAS_ZOOM, zoom + 0.1))}>
              +
            </button>
          </span>
        </div>
        {debugState && jobDataOpen && <DebugJobData state={debugState} tasks={project.tasks} onClose={() => setJobDataOpen(false)} />}
        {debugToolsOpen && <DebugToolsDialog tasks={project.tasks} onDownload={browserDownload} initialSection={debugToolsSection} state={debugState || {status:"idle"}} offline={!debugState} activities={nodes} rules={breakpointRules} watches={debugWatches} pauseOnError={pauseOnDebugError} pauseErrorTypes={debugErrorTypes} act={debugAction} onApply={(next: any) => { setBreakpointProfile({ projectId: project.id, rules: next.rules }); setDebugWatches(next.watches); setPauseOnDebugError(next.pauseOnError); setDebugErrorTypes(next.pauseErrorTypes); }} onClose={() => setDebugToolsOpen(false)} />}
        <div
          className={`canvas ${edgeRewire ? "edge-moving" : ""}`}
          ref={canvas}
          onScroll={event => {
            if (event.target !== event.currentTarget || pendingCanvasView.current) return;
            const { scrollLeft, scrollTop } = event.currentTarget, { left, top } = canvasScrolledTo.current;
            if (Math.abs(scrollLeft - left) > 1 || Math.abs(scrollTop - top) > 1) canvasAutoFocus.current = false;
          }}
          onDragOver={(e) => e.preventDefault()}
          onDrop={(e) => {
            const raw = e.dataTransfer.getData("activity");
            const droppedTask = carriesExplorerItem(e, "tasks");
            if (!raw && !droppedTask || !canvas.current) return;
            e.preventDefault();
            const r = canvas.current.getBoundingClientRect();
            const place = {
              x: (e.clientX - r.left + canvas.current.scrollLeft) / zoom - 55,
              y: (e.clientY - r.top + canvas.current.scrollTop) / zoom - 40,
            };
            if (raw) { addActivity(JSON.parse(raw), place); return; }
            const called = project.tasks.find(item => item.id === droppedExplorerItem(e, "tasks", project.id));
            const call = visiblePacks.flatMap(pack => pack.items).find(item => item.type === "call_task");
            if (!called || !call) explorerWarning("Copy this task into this project before you call it.");
            else if (called.kind !== "subtask") explorerWarning(`${called.name} is a Starter Task. Only a Sub Task can be called.`);
            else if (called.id === task.id) explorerWarning(`${called.name} cannot call itself from here. Drop another Sub Task.`);
            else addActivity(call, place, undefined, called.id);
          }}
          onContextMenu={(e) => {
            e.preventDefault();
            const bounds = e.currentTarget.getBoundingClientRect();
            setMenu({
              type: "canvas",
              x: e.clientX,
              y: e.clientY,
              cx: (e.clientX - bounds.left + e.currentTarget.scrollLeft) / zoom,
              cy: (e.clientY - bounds.top + e.currentTarget.scrollTop) / zoom,
            });
          }}
          onPointerDownCapture={() => {
            // Delete and Ctrl+C belong to the canvas again, not to the explorer row that had the focus.
            if (explorerTree.current?.contains(document.activeElement)) (document.activeElement as HTMLElement).blur();
          }}
          onPointerDown={(event) => {
            const target = event.target as Element;
            // The visual canvas is mostly the nested canvas-content/SVG rather
            // than this scrolling element itself. Any blank orchestrator click
            // should clear the active activity or transition selection.
            if (event.button !== 0 || target.closest(".node") || target.closest(".wires g")) return;
            if (!canvas.current) return;
            const bounds = canvas.current.getBoundingClientRect();
            const x = (event.clientX - bounds.left + canvas.current.scrollLeft) / zoom;
            const y = (event.clientY - bounds.top + canvas.current.scrollTop) / zoom;
            const additive = event.ctrlKey || event.metaKey || event.shiftKey;
            canvasSelectionPointer.current = event.pointerId;
            setSelectionBox({ startX: x, startY: y, x, y, pointerId: event.pointerId, baseIds: additive ? selectedIds : [] });
            if (!additive) { setSelectedIds([]); setSelected(""); }
            setSelectedEdge(null); setSelectedResource(null);
            event.currentTarget.setPointerCapture(event.pointerId);
          }}
          onPointerMove={(event) => {
            if (!selectionBox || selectionBox.pointerId !== event.pointerId || !canvas.current) return;
            const bounds = canvas.current.getBoundingClientRect();
            const x = (event.clientX - bounds.left + canvas.current.scrollLeft) / zoom;
            const y = (event.clientY - bounds.top + canvas.current.scrollTop) / zoom;
            const left = Math.min(selectionBox.startX, x), right = Math.max(selectionBox.startX, x);
            const top = Math.min(selectionBox.startY, y), bottom = Math.max(selectionBox.startY, y);
            const hits = nodes.filter((item) => item.position.x < right && item.position.x + 104 > left && item.position.y < bottom && item.position.y + 94 > top).map((item) => item.id);
            const nextIds = [...new Set([...selectionBox.baseIds, ...hits])];
            setSelectionBox((current) => current ? { ...current, x, y } : null);
            setSelectedIds(nextIds);
            setSelected((current) => current && nextIds.includes(current) ? current : nextIds[0] || "");
          }}
          onPointerUp={(event) => {
            if (!selectionBox || selectionBox.pointerId !== event.pointerId) return;
            if (!selectionBox.baseIds.length && Math.hypot(selectionBox.x - selectionBox.startX, selectionBox.y - selectionBox.startY) * zoom < 4) {
              setExecutionPanelOpen(false); setMonitorMode("normal"); setActiveTab("configuration");
            }
            if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
            canvasSelectionPointer.current = null;
            setSelectionBox(null);
          }}
          onPointerCancel={(event) => {
            if (!selectionBox || selectionBox.pointerId !== event.pointerId) return;
            if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
            canvasSelectionPointer.current = null;
            setSelectionBox(null);
          }}
        >
          {overviewOpen && nodes.length > 0 && <React.Suspense fallback={null}><CanvasOverview canvas={canvas} zoom={zoom} size={canvasSize} activities={nodes} arrows={edges}
            loops={(task.groups || []).map(group => ({ id: group.id, ...groupBounds[group.id] }))} selected={selectedIds} onClose={() => showOverview(false)}/></React.Suspense>}
          <div
            className="canvas-content"
            style={{ transform: `scale(${zoom})`, ...canvasSize }}
          >
            {!!task.notes?.length && <React.Suspense fallback={null}><CanvasNotes key={task.id} notes={task.notes} zoom={zoom} readOnly={!!task.library_origin} focusId={newNote} onFocused={noteFocused}
              onChange={(id, change) => mutateTask(current => changeNote(current, id, change))} onRemove={id => mutateTask(current => removeNote(current, id))}/></React.Suspense>}
            {(task.groups || []).map((group) => {
              const bounds = groupBounds[group.id];
              const {depth, members:memberIds} = groupLayout.get(group.id)!;
              return <section key={group.id} className={`execution-group depth-${Math.min(depth, 3)} ${loopsUnderDrag.has(group.id) ? "loop-drop" : ""} ${debugState?.currentGroupIds?.includes(group.id) ? "debug-active" : ""}`} style={{ left: bounds.x, top: bounds.y, width: bounds.width, height: bounds.height }} onPointerDown={(event) => event.stopPropagation()}>
                <div className="execution-group-header" title="Drag to move the loop. Double-click to edit it, right-click for more" onDoubleClick={() => setGroupEditor(group.id)} onContextMenu={event => { event.preventDefault(); event.stopPropagation(); setMenu({ type: "loop", id: group.id, x: event.clientX, y: event.clientY }); }} onPointerDown={(event) => { if (event.button !== 0 || drag.current || (event.target as Element).closest("button")) return; event.preventDefault(); event.stopPropagation(); const ids = [...memberIds], positions = Object.fromEntries(nodes.filter((item) => memberIds.has(item.id)).map((item) => [item.id, { ...item.position }])); drag.current = { ids, positions, startX: event.clientX, startY: event.clientY, pointerId: event.pointerId, captureTarget: event.currentTarget, loop: true }; event.currentTarget.setPointerCapture(event.pointerId); setSelectedIds(ids); setSelected(ids[0] || ""); }}><Workflow/><b>{group.name}</b><small>{groupCatalog[group.type].label}</small>{loopSummary(group) && <span className="loop-summary" title={loopSummary(group)}>{loopSummary(group)}</span>}{debugState?.groupIterations?.[group.id] !== undefined && <em>iteration {Number(debugState.groupIterations[group.id]) + 1}</em>}{loopProblems.get(group.id)?.length ? <button className="loop-problem" aria-label={`${group.name} is not ready: ${loopProblems.get(group.id)!.join(" ")}`} title={loopProblems.get(group.id)!.join("\n")} onPointerDown={event => event.stopPropagation()} onClick={() => setGroupEditor(group.id)}>!</button> : null}<button className="group-edit" title="Edit loop" aria-label={`Edit loop ${group.name}`} onPointerDown={(event) => event.stopPropagation()} onClick={() => setGroupEditor(group.id)}><Settings2/></button></div>
              </section>;
            })}
            <svg className="wires" style={{ width: Math.max(1400, ...nodes.map((n) => n.position.x + 260)), height: Math.max(750, ...nodes.map((n) => n.position.y + 150)) }}>
              <defs>
                <marker id="transition-arrow" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" /></marker>
                <marker id="transition-arrow-active" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path fill="#35e6b0" d="M 0 0 L 10 5 L 0 10 z" /></marker>
                <marker id="transition-arrow-current" viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path fill="#ffe27a" d="M 0 0 L 10 5 L 0 10 z" /></marker>
              </defs>
              {edges.map((e, edgeIndex) => {
                const a = byId[e.source],
                  b = byId[e.target];
                if (!a || !b) return null;
                const lane = wireLanes[edgeIndex];
                const wire = activityWireGeometry(a, b, lane), d = wire.d;
                const visualLabel = e.label?.trim();
                const traversed = executedTransitionIds.has(String(e.id)), current = currentTransitionIds.has(String(e.id));
                const customColor = /^#[0-9a-f]{6}$/i.test(e.color || "") ? e.color : undefined;
                const wireColor = current ? "#ffe27a" : traversed ? "#35e6b0" : customColor || (e.type === "error" ? "#ef6070" : e.type === "success_condition" ? "#e5ac45" : e.type === "success_no_match" ? "#9a77d7" : selectedEdge === e.id ? "var(--accent)" : "var(--wire, #5b7590)");
                const markerId = `transition-color-arrow-${canvasId}-${edgeIndex}`;
                return (
                  <g
                    key={e.id}
                    className={`transition-edge ${e.type || "success"} ${selectedEdge === e.id ? "selected" : ""} ${traversed ? "runtime-traversed" : ""} ${current ? "runtime-current" : ""}`}
                    style={{ "--transition-color": wireColor } as React.CSSProperties}
                    onClick={() => {
                      setSelectedEdge(e.id);
                      setSelected("");
                      setSelectedIds([]);
                      setSelectedResource(null);
                      setActiveTab("configuration");
                    }}
                  >
                    <path className="edge-hit" d={d} />
                    <defs><marker id={markerId} viewBox="0 0 10 10" refX="10" refY="5" markerWidth="7" markerHeight="7" orient="auto"><path d="M 0 0 L 10 5 L 0 10 z" style={{ fill: wireColor }} /></marker></defs>
                    <path id={`edge-path-${e.id}`} className="edge-line" d={d} style={{ markerEnd: `url(#${markerId})` }} />
                    {visualLabel && <g className="edge-label" pointerEvents="none"><rect x={wire.label.x - Math.max(25, visualLabel.length * 3.5)} y={wire.label.y - 9} width={Math.max(50, visualLabel.length * 7)} height="14" rx="5" fill="#0d1724" opacity=".9"/><text x={wire.label.x} y={wire.label.y + 1} textAnchor="middle">{visualLabel}</text></g>}
                  </g>
                );
              })}
              {connectionDraft && byId[connectionDraft.source] && (
                <path
                  className="draft-connection"
                  d={`M${byId[connectionDraft.source].position.x + 104},${byId[connectionDraft.source].position.y + 38} C${byId[connectionDraft.source].position.x + 136},${byId[connectionDraft.source].position.y + 38} ${connectionDraft.x - 32},${connectionDraft.y} ${connectionDraft.x},${connectionDraft.y}`}
                />
              )}
              {quickAddDrag && byId[quickAddDrag.source] && <><path className="quick-add-draft" d={`M${byId[quickAddDrag.source].position.x + 104},${byId[quickAddDrag.source].position.y + 60} C${byId[quickAddDrag.source].position.x + 145},${byId[quickAddDrag.source].position.y + 60} ${quickAddDrag.x - 38},${quickAddDrag.y} ${quickAddDrag.x},${quickAddDrag.y}`}/><circle className="quick-add-drop" cx={quickAddDrag.x} cy={quickAddDrag.y} r="11"/><path className="quick-add-drop-plus" d={`M${quickAddDrag.x - 5},${quickAddDrag.y}H${quickAddDrag.x + 5}M${quickAddDrag.x},${quickAddDrag.y - 5}V${quickAddDrag.y + 5}`}/></>}
              {edgeRewire && byId[edgeRewire.fixedId] && <path className="draft-connection edge-rewire-draft" d={edgeRewire.endpoint === "target" ? `M${byId[edgeRewire.fixedId].position.x + 104},${byId[edgeRewire.fixedId].position.y + 38} C${byId[edgeRewire.fixedId].position.x + 136},${byId[edgeRewire.fixedId].position.y + 38} ${edgeRewire.x - 32},${edgeRewire.y} ${edgeRewire.x},${edgeRewire.y}` : `M${edgeRewire.x},${edgeRewire.y} C${edgeRewire.x + 32},${edgeRewire.y} ${byId[edgeRewire.fixedId].position.x - 32},${byId[edgeRewire.fixedId].position.y + 38} ${byId[edgeRewire.fixedId].position.x},${byId[edgeRewire.fixedId].position.y + 38}`} />}
            </svg>
            {selectedWire && !edgeRewire && !task.library_origin && <svg className="wire-ends" width="1" height="1">
              {(["source", "target"] as const).map(endpoint => {
                const point = endpoint === "source" ? selectedWire.wire.start : selectedWire.wire.end;
                return <circle key={endpoint} className={`edge-rewire-handle ${endpoint}`} cx={point.x} cy={point.y} r="7" onPointerDown={event => {
                  if (event.button !== 0) return;
                  event.preventDefault(); event.stopPropagation();
                  setEdgeRewire({ edgeId: selectedWire.edge.id, endpoint, fixedId: selectedWire.edge[endpoint === "source" ? "target" : "source"], x: point.x, y: point.y });
                }}><title>{endpoint === "source" ? "Drag to start this arrow at another activity" : "Drag to point this arrow at another activity"}</title></circle>;
              })}
            </svg>}
            {selectionBox && <div className="canvas-selection-box" style={{ left: Math.min(selectionBox.startX, selectionBox.x), top: Math.min(selectionBox.startY, selectionBox.y), width: Math.abs(selectionBox.x - selectionBox.startX), height: Math.abs(selectionBox.y - selectionBox.startY) }} />}
            {nodes.map((n) => {
              return (
                <button
                  key={n.id}
                  data-node-id={n.id}
                  className={`node ${selectedIds.includes(n.id) ? "selected" : ""} ${selectedIds.length > 1 && selectedIds.includes(n.id) ? "multi-selected" : ""} ${currentActivityIds.has(n.id) ? "debug-current" : ""} ${failedSteps.has(n.id) ? "runtime-failed" : activityRan(n.id) ? "runtime-executed" : ""}`}
                  style={{ left: n.position.x, top: n.position.y }}
                  onPointerDown={(e) => {
                    if (e.button !== 0 || drag.current) return;
                    e.preventDefault();
                    e.stopPropagation();
                    if (connectionDraft?.picking) return;
                    const additive = e.ctrlKey || e.metaKey || e.shiftKey;
                    const nextIds = additive ? (selectedIds.includes(n.id) ? selectedIds : [...selectedIds, n.id]) : (selectedIds.includes(n.id) && selectedIds.length > 1 ? selectedIds : [n.id]);
                    const positions = Object.fromEntries(nodes.filter((item) => nextIds.includes(item.id)).map((item) => [item.id, { ...item.position }]));
                    drag.current = {
                      ids: nextIds,
                      positions,
                      startX: e.clientX,
                      startY: e.clientY,
                      pointerId: e.pointerId,
                      captureTarget: e.currentTarget,
                      // Pressing keeps a multiple selection, so that it can be dragged. Only a click changes it.
                      clicked: !selectedIds.includes(n.id) || selectedIds.length < 2 ? undefined : () => {
                        const ids = additive ? toggledSelection(selectedIds, n.id) : [n.id];
                        inspectActivity(additive ? ids[0] : n.id, ids);
                      },
                    };
                    e.currentTarget.setPointerCapture(e.pointerId);
                    inspectActivity(n.id, nextIds);
                  }}
                  onClick={event => {
                    if (event.detail !== 0) return;
                    if (connectionDraft?.picking) {
                      connectActivities(connectionDraft.source, n.id);
                      setConnectionDraft(null);
                    } else inspectActivity(n.id);
                  }}
                  onContextMenu={(e) => {
                    e.preventDefault();
                    e.stopPropagation();
                    // The commands work on every selected activity.
                    inspectActivity(n.id, selectedIds.includes(n.id) ? selectedIds : [n.id]);
                    setMenu({ type: "activity", id: n.id, x: e.clientX, y: e.clientY });
                  }}
                  onDoubleClick={() => {
                    if (n.type === "call_task") {
                      const target = calledTask(n);
                      if (target && !target.library_origin) { selectTask(target.id); return; }
                    }
                    toggleActivityBreakpoint(n.id, 'before');
                  }}
                >
                  <span className="node-icon">
                    {ai(activityIconAsset(n, canvasDefinitions))}
                  </span>
                  {taskBreakpoints.get(n.id)?.map(({phase, mode}) => {
                    const label = `${phase === "before" ? "Before" : "After"} ${mode === "pause" ? "breakpoint" : "logpoint"}`;
                    return <i key={phase} className="node-breakpoint" data-phase={phase} data-mode={mode} role="img" aria-label={label} title={label}/>;
                  })}
                  {failedSteps.has(n.id) ? <i className="runtime-failed-dot" role="img" aria-label={`Activity failed: ${failedSteps.get(n.id)}`} title={failedSteps.get(n.id)}>!</i>
                      : activityRan(n.id) && <i className="runtime-complete-dot" aria-label="Activity executed" />}
                  <strong>{n.name}</strong>
                  {/* End is the last activity: nothing can be added or connected after it. */}
                  {n.type !== "end" && <><span
                    className="connect-handle"
                    role="button"
                    tabIndex={0}
                    aria-label={`Connect ${n.name} to another activity`}
                    aria-pressed={connectionDraft?.picking === true && connectionDraft.source === n.id}
                    title="Click, then choose the target activity, or drag to connect"
                    onPointerDown={(event) => {
                      if (event.button !== 0) return;
                      event.preventDefault(); event.stopPropagation();
                      if (connectionDraft?.picking && connectionDraft.source === n.id) { setConnectionDraft(null); return; }
                      setConnectionDraft({ source: n.id, x: n.position.x + 104, y: n.position.y + 38 });
                    }}
                    onClick={event => {
                      event.stopPropagation();
                      if (event.detail === 0) setConnectionDraft({ source: n.id, x: n.position.x + 104, y: n.position.y + 38, picking: true });
                    }}
                    onKeyDown={event => {
                      if (event.key !== "Enter" && event.key !== " ") return;
                      event.preventDefault(); event.stopPropagation();
                      setConnectionDraft({ source: n.id, x: n.position.x + 104, y: n.position.y + 38, picking: true });
                    }}
                  ><ChevronRight /></span>
                  <span
                    className={`quick-add-handle ${quickAddDrag?.source === n.id ? "dragging" : ""}`}
                    role="button"
                    tabIndex={0}
                    aria-label={`Add and connect an activity after ${n.name}`}
                    title="Click or drag to add and connect the next activity"
                    onPointerDown={(event) => {
                      if (event.button !== 0) return;
                      event.preventDefault(); event.stopPropagation();
                      if (!canvas.current) return;
                      quickAddDragged.current = false;
                      event.currentTarget.setPointerCapture(event.pointerId);
                      const box = canvas.current.getBoundingClientRect();
                      setMenu(null); setConnectionDraft(null);
                      setQuickAddDrag({ source: n.id, startClientX: event.clientX, startClientY: event.clientY, x: (event.clientX - box.left + canvas.current.scrollLeft) / zoom, y: (event.clientY - box.top + canvas.current.scrollTop) / zoom, pointerId: event.pointerId });
                    }}
                    onClick={(event) => {
                      event.preventDefault(); event.stopPropagation();
                      if (!quickAddDragged.current || event.detail === 0) openQuickAdd(n, event.currentTarget);
                    }}
                    onKeyDown={event => {
                      if (event.key !== "Enter" && event.key !== " ") return;
                      event.preventDefault(); event.stopPropagation();
                      openQuickAdd(n, event.currentTarget);
                    }}
                  ><Plus /></span></>}
                </button>
              );
            })}
          </div>
        </div>
        <div
          className="config-splitter"
          title={executionPanelOpen ? "Drag to resize execution and logs" : "Drag up or down to resize configuration. Double-click to hide or show it"}
          onDoubleClick={() => { if (!executionPanelOpen) setConfigHidden(!configHidden); }}
          onPointerDown={(event) => {
            event.preventDefault();
            // Start from the rendered height: short windows cap the panel below the saved height.
            const panel = event.currentTarget.nextElementSibling;
            const rendered = (panel?.querySelector(":scope > .config-host > .config") || panel)?.getBoundingClientRect().height;
            configSplit.current = { y: event.clientY, height: configHidden && !executionPanelOpen ? 0 : rendered ? Math.round(rendered) : configHeight };
          }}
        ><span /></div>
        {executionPanelOpen ? executionConsole : <ConfigDock>{fullScreenButton => <section className="config" onPointerDown={(event) => event.stopPropagation()} onClick={(event) => event.stopPropagation()}>
          <div className="tabs">
            {/* The built-in activity; the user's own name is in Display name. */}
            {!edge && !resource && node
              ? <b className="config-activity-name" title={`Activity: ${builtInActivityLabel(node, canvasDefinitions)}`}>{ai(activityIconAsset(node, canvasDefinitions))}<span>{builtInActivityLabel(node, canvasDefinitions)}</span></b>
              : <b><Settings2 /> {edge ? "Transition" : resource ? "Connection" : "Task"}</b>}
            {configurationTabs}{executionTab}
            {fullScreenButton}<FontControl scope="Configuration" value={configFont} onChange={setConfigFont} />
            {node && !task.library_origin && <button className="delete-selected-activity" title="Delete selected activity (Delete or Backspace)" onClick={() => void deleteSelectedActivity()}><Trash2/> Delete Activity</button>}
          </div>
          {node ? (
            <PropertyContext.Provider value={{ properties: project.properties[project.active_environment] || [], owner: node.name,
              environment: project.active_environment, functions: project.custom_functions || [],
              lastInput: lastStudioRun.current?.taskId === task.id ? lastStudioRun.current.input : undefined,
              create: task.library_origin ? undefined : createSettingProperty }}><LookupContext.Provider value={lookups}><ActivityEditor
              projectId={project.id}
              node={node}
              task={task}
              inputTargetRequest={inputTarget?.projectId === project.id && inputTarget.taskId === task.id && inputTarget.activityId === node.id ? inputTarget : undefined}
              removedInputTargets={currentSampleWarnings?.issues.flatMap(issue => issue.taskId === task.id && issue.activityId === node.id && issue.target?.kind === "input" && issue.target.field?.removed ? [issue.target.field] : [])}
              resources={project.resources.filter(item => !item.library_origin || item.library_origin.public)}
              tasks={project.tasks.filter(item => !item.library_origin || item.library_origin.public)}
              schemas={project.schemas.filter(item => !item.library_origin || item.library_origin.public)}
              sharedVariables={task.library_origin ? undefined : project.shared_variables}
              manageSharedVariables={task.library_origin ? undefined : () => {setOpen(current => ({...current, Resources: true, SharedVariables: true})); setSharedVariablesOpen(sharedVariableForConfig(node?.config || {}, project.shared_variables || [])?.id || "");}}
              customFunctions={project.custom_functions || []}
              updateCustomFunctions={(customFunctions: any[]) => setProject((current) => ({ ...current, custom_functions: customFunctions }))}
              properties={project.properties[project.active_environment] || []}
              tab={visibleActivityTab}
              update={(c: any) => {
                if (c.name !== undefined) return renameActivity(selected, c.name);
                mutateTask((t) => ({ ...t, activities: t.activities.map((n) => n.id === selected ? { ...n, ...c } : n) }));
              }}
              handleExceptions={(types: string[]) => createExceptionHandlers(node.id, types)}
              navigateTask={selectTask}
              createConnection={createConnectionForField}
            /></LookupContext.Provider></PropertyContext.Provider>
          ) : edge ? (
            <EdgeConfig
              key={JSON.stringify([project.id, task.id, edge.id])}
              edge={edge}
              project={project}
              task={task}
              update={(c: any) =>
                mutateTask((t) => ({
                  ...t,
                  transitions: t.transitions.map((e) =>
                    e.id === edge.id ? { ...e, ...c } : e,
                  ),
                }))
              }
              onDelete={deleteSelectedTransition}
            />
          ) : resource ? (
            <ConnectionConfig key={resource.id} resource={resource} readOnly={!!resource.library_origin}
              onEdit={() => navigateTo({ kind: "resource", id: resource.id })} onTest={() => setConnectionTestOpen(resource.id)}
              onChange={config => setProject(p => ({ ...p, resources: p.resources.map(r => r.id === resource.id ? { ...r, config } : r) }))}/>
          ) : !task.library_origin ? (
            <div className="task-variable-config">
              <b className="resource-icon-label"><TaskVariableIcon aria-hidden="true"/>Task Variables</b>
              <button type="button" onClick={() => openTaskVariables(task.id)}>Manage in Resources</button>
            </div>
          ) : (
            <div className="empty">
              Select an activity, transition, or shared connection.
            </div>
          )}
        </section>}</ConfigDock>}</> : <><div className="orchestrator-empty"><Workflow/><b>No task editors open</b><span>Select a task in Project Explorer to open it.</span>
          {lastClosedTask && <button type="button" onClick={reopenTaskTab}>Reopen {lastClosedTask.name}</button>}</div>{executionConsole}</>}
      </main>
      {commandsOpen && <StudioCommands groups={commandGroups} onClose={() => setCommandsOpen(false)}/>}
      {projectSearch && <ProjectSearch key={project.id} project={project} initialTarget={projectSearch.target} initialMode={projectSearch.mode}
        onOpen={openSearchLocation} onClose={() => setProjectSearch(null)}
        onOpenTaskVariables={(taskId, name) => { setProjectSearch(null); openTaskVariables(taskId, name); }}
        onRefactor={executionActive ? undefined : (apply, summary) => { setProject(current => apply(current)); setLogs([{ level: "INFO", message: summary }]); }}/>}
      {functionReference && <FunctionReferenceDialog onClose={() => setFunctionReference(false)}/>}
        {callMapOpen && <CallMapDialog tasks={project.tasks} onClose={() => setCallMapOpen(false)}
        onOpen={(id, activityId) => { setCallMapOpen(false); selectTask(id, activityId); }}/>}
      {connectionTestOpen !== null && <ConnectionTestDialog key={connectionTestOpen} autoTest={connectionTestOpen} connections={project.resources} files={project.files} properties={project.properties} active={project.active_environment}
        environments={Object.keys(project.properties).filter(studioEnvironmentEnabled)} typeLabel={item => item.type.toUpperCase().replace(/_/g, " ")}
        missingFields={missingConnectionFields} onClose={() => setConnectionTestOpen(null)}
        onEdit={(id, environment) => {
          const connection = project.resources.find(item => item.id === id);
          if (!connection) return;
          // A library connection is read-only here; its settings are the library's.
          if (connection.library_origin) { setConnectionTestOpen(null); openLibraries("install", connection.library_origin.alias); return; }
          setConnectionReviewProfile({ id, environment });
          setEditingConnection(connection);
        }}/>}
      {report === "review" && <ProjectReviewDialog project={project as any} rules={reviewRules} prepare={normalizeProject as any} onClose={() => setReport("")}
        onOpen={({ issue, location }) => { setReport(""); if (issue) openFinding(issue); else if (location) openSearchLocation(location); }}/>}
      {report && report !== "review" && <ProjectReportDialog report={report} project={project as any} onClose={() => setReport("")}
        onOpen={location => { setReport(""); openSearchLocation(location); }}/>}
      {environmentCompareOpen && <EnvironmentCompareDialog properties={project.properties} environments={Object.keys(project.properties)} runnable={studioEnvironmentEnabled}
        active={project.active_environment} readOnly={executionActive} onClose={() => setEnvironmentCompareOpen(false)}
        onEdit={environment => { setEnvironmentCompareOpen(false); setPropertyEditor(environment); }}
        onApply={(properties, added) => { setProject(current => ({ ...current, properties })); setLogs([{ level: "INFO", message: `Added ${added} missing properties. Undo (Ctrl+Z) removes them.` }]); }}/>}
      {versionsOpen && <ProjectVersionsDialog key={project.id} projectId={project.id} current={project as any} readOnly={executionActive}
        dirty={projectDirty} normalize={normalizeProject as any} activityLabel={(activity: any) => builtInActivityLabel(activity, canvasDefinitions)}
        onClose={() => setVersionsOpen(false)}
        onRestore={(restored: any, version: any, only?: string) => {
          const next = normalizeProject({ ...restored, id: project.id });
          setProject({ ...next, active_task_id: next.tasks.some(item => item.id === project.active_task_id) ? project.active_task_id : next.active_task_id });
          setOpenTaskIds(current => taskTabsAfterRestore(current, project.tasks, next.tasks.some(item => item.id === project.active_task_id) ? project : next));
          setVersionsOpen(false);
          setLogs([{ level: "INFO", message: `Restored ${only ? `the task ${only} from ` : ""}the version saved ${new Date(version.savedAt).toLocaleString()}${version.label ? ` (${version.label})` : ""}. Undo (Ctrl+Z) returns to the previous project.` }]);
        }}/>}
      {curlOpen && <CurlRequestDialog taskName={task.name} resources={project.resources} blocked={!editorOpen ? "Open a task in the designer first." : task.library_origin ? "Library tasks are read-only." : ""}
        onAdd={request => void addCurlRequest(request)} onClose={() => setCurlOpen(false)}/>}
      {snippetsOpen && <SnippetsDialog taskName={task.name}
        selection={editorOpen && selectedIds.length ? (() => {
          const ids = new Set(selectedIds);
          return { activities: structuredClone(nodes.filter(item => ids.has(item.id))) as any, transitions: structuredClone(edges.filter(item => ids.has(item.source) && ids.has(item.target))) as any,
            groups: structuredClone(groupsWithinSelection(task.groups || [], ids)) as any };
        })() : null}
        canInsert={!editorOpen ? "Open a task in the designer to insert a snippet." : task.library_origin ? "Library tasks are read-only." : ""}
        onInsert={snippet => insertActivities(snippet as any, snippet.name)}
        onClose={() => setSnippetsOpen(false)}/>}
      {libraryDialogMode && <IntegrationLibraries key={libraryDialogMode} project={project} initialMode={libraryDialogMode} initialAlias={libraryAlias} initialRelease={libraryRelease}
        onOpenLocation={location => { setLibraryDialogMode(null); openSearchLocation(location); }}
        onChange={updated => {
          setProject(current => current.id === updated.id ? normalizeProject(updated) : current);
          setOpen(o => ({...o, Resources: true, Libraries: true, Connections: true}));
        }}
        onClose={() => setLibraryDialogMode(null)} />}
      {eventContractsOpen && <EventContracts onClose={() => setEventContractsOpen(false)} onDownload={browserDownload}
        onApply={node?.type === "basic" && node.config.operation === "asyncapi_validate" ? configuration => {
          mutateTask(current => ({...current, activities: current.activities.map(activity => activity.id === node.id
            ? {...activity, config: {...activity.config, ...configuration}} : activity)}));
          setActiveTab("configuration");
          setEventContractsOpen(false);
        } : undefined}/>}
      {mypyUnitOpen && <MypyUnitDialog onClose={() => setMypyUnitOpen(false)} taskId={project.active_task_id} tasks={project.tasks} retryProperties={project.properties} environment={project.active_environment} environments={Object.keys(project.properties).filter(studioEnvironmentEnabled)}
        initialSuite={mypyUnitSuite === undefined ? entry?.mypyUnitSuite : undefined} openSuite={mypyUnitSuite} draft={mypyUnitDraft} projectSuites={project.test_suites ?? {}}
        setProjectSuites={suites => changeTestSuites(() => suites)}
        example={!entry?.mypyUnitSuite && project.active_task_id === 'Route-Order' && project.tasks.some(task => task.id === 'Route-Order' && task.activities.some(item => item.id === 'Lookup'))}
        close={draft => {setMypyUnitDraft(draft); setMypyUnitSuite(undefined); setMypyUnitOpen(false);}} run={async (suite, options) => {
        const current = latestProject.current;
        const saved = await writer.write(current.id, JSON.stringify(current), { autosave: true });
        if (await projectRevisionConflict(saved) !== null) throw new Error('The project was changed elsewhere. Save it to reload or overwrite the stored version, then run the suite again.');
        if (!saved.ok) throw new Error('Unable to synchronize the project with the runtime');
        const response = await fetch(`/api/projects/${encodeURIComponent(current.id)}/mypyunit`, {
          method: 'POST', headers: {'content-type': 'application/json'},
          body: JSON.stringify({suite, ...options}),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Unable to run the MYPYUnit suite');
        return result;
      }} lastRun={lastStudioRun.current} caseTools={async (action, body) => {
        const current = latestProject.current;
        const saved = await writer.write(current.id, JSON.stringify(current), { autosave: true });
        if (await projectRevisionConflict(saved) !== null) throw new Error('The project was changed elsewhere. Save it to reload or overwrite the stored version, then try again.');
        if (!saved.ok) throw new Error('Unable to synchronize the project with the runtime');
        const response = await fetch(`/api/projects/${encodeURIComponent(current.id)}/mypyunit/${action}`, {
          method: 'POST', headers: {'content-type': 'application/json'}, body: JSON.stringify(body),
        });
        const result = await response.json();
        if (!response.ok) throw new Error(typeof result.detail === 'string' ? result.detail : 'Unable to build MYPYUnit cases');
        return result;
      }}/>}
      {analyticsOpen && <ExecutionAnalytics key={project.id} projectId={project.id} projectName={project.name} tasks={project.tasks} logs={logs} runtimeState={runtimeState} debugState={debugState} onClose={() => setAnalyticsOpen(false)} onInspect={(taskId: string, activityId: string) => { const target = project.tasks.find(item => item.id === taskId && item.activities.some(activity => activity.id === activityId)) || project.tasks.find(item => item.activities.some(activity => activity.id === activityId)); if (target) { selectTask(target.id, activityId); setAnalyticsOpen(false); } }}/>}
      {historyProject === project.id && <ExecutionHistory key={project.id} projectId={project.id}
        taskIds={project.tasks.filter(item => !item.library_origin).map(item => item.id)} environments={Object.keys(project.properties).filter(studioEnvironmentEnabled)} busy={executionActive}
        onClose={() => setHistoryProject(undefined)} onInspect={(taskId, activityId) => {
          if (!logActivityIndex.get(taskId)?.has(activityId)) return false;
          selectTask(taskId, activityId); setHistoryProject(undefined); return true;
        }} onReplay={(mode, taskId, options) => {
          if (executionActive) return;
          setHistoryProject(undefined);
          if (mode === "debug") void debug(taskId, false, options);
          else void run(taskId, options);
        }}/>}
      {launchMode && <ExecutionSetupDialog key={project.id} project={project} initialTask={launchTaskId}
        initialMode={launchMode} activeEnvironment={project.active_environment} busy={executionActive}
        checkSubtaskInput={checkSubtaskInput}
        validate={(taskIds, environment) => project.tasks.filter(item => taskIds.includes(item.id)).flatMap(item => validateTaskDefinition(project, item, environment))}
        onFinding={issue => {setLaunchMode(null); openFinding(issue);}}
        onConnection={(id, environment) => {
          setLaunchMode(null);
          navigateTo({kind:"resource", id});
          setConnectionReviewProfile({id, environment});
        }}
        onProperties={environment => {setLaunchMode(null); setPropertyEditor(environment);}}
        savedInputs={launchInputs.current.get(project.id)} onRemember={inputs => launchInputs.current.set(project.id, inputs)}
        onClose={() => setLaunchMode(null)}
        onStart={launches => {
          if (executionActive) return;
          setLaunchMode(null);
          setAttentionLaunch({ launches, start: () => {
            if (launches.length > 1) { void runBatch(launches); return; }
            const {mode, taskId, options} = launches[0];
            if (mode !== "debug") void run(taskId, options);
            else void debug(taskId, false, options);
          } });
        }}/>}
      {debugTraceTab && traceSessionId && <DebugTraceDialog key={traceSessionId} sessionId={traceSessionId}
        activeThreadId={debugState?.sessionId === traceSessionId ? debugState.activeThreadId : undefined}
        live={debugState?.sessionId === traceSessionId && !["completed", "failed", "stopped"].includes(debugState.status)}
        tasks={project.tasks} initialTab={debugTraceTab} onClose={() => setDebugTraceTab(null)} onInspect={inspectDebugActivity}/>}
      {developerTool && <DeveloperToolDialogs key={developerTool.tool} {...developerTool} onClose={closeDeveloperTool} onDownload={browserDownload}/>}
      {studioChoiceDialog}
      <footer className="studio-status-bar">
        <span className="status-context">{project.name}{editorOpen ? ` · ${task.name}` : ""}</span>
        <StudioNotice logs={logs}/>
        <span className="status-spacer"/>
        {autosaveError && <button type="button" className="sample-mapping-warning-button" role="alert"
          title={`Autosave failed: ${autosaveError}. Click to retry.`}
          onClick={() => { void persistProject(false).catch((error: any) => { if (error?.name !== "AbortError") setAutosaveError(error?.message || "Project save failed"); }); }}>
          <AlertTriangle aria-hidden="true"/> Autosave failed · Retry</button>}
        {currentSampleWarnings && <button type="button" className="sample-mapping-warning-button" onClick={() => setSampleWarnings({ ...currentSampleWarnings, open: true })}><AlertTriangle aria-hidden="true"/> Sample mapping warnings</button>}
        {!closed && <AttentionCenter key={project.id} project={project} rules={attentionRules} open={attentionOpen} setOpen={setAttentionOpen} launch={attentionLaunch} setLaunch={setAttentionLaunch}
          locate={findingLocation} onFix={openFinding} onTestConnections={() => setConnectionTestOpen("")}/>}
        <span className="status-environment" title="Environment in use. Change it beside Commands in the menu bar.">{project.active_environment.toUpperCase()}</span>
        <RuntimeStatus work={designerWork} projectId={project.id} watching={executionActive} debugStatus={debugState?.status} debugActivities={debugActivityNames}/>
      </footer>
      <input hidden ref={bwDataFormatInput} type="file" accept=".xsd,.json,.schema,.xml,.avsc,.dataformat,.dataformatresource,.dataformatsharedresource,.zip"
        onChange={event => { const file = event.target.files?.[0]; event.target.value = ""; if (file) void importBwDataFormat(file, bwDataFormatPackage.current, schemaImportMode.current); }}/>
      {typeof menu === "object" && menu && (
        <Context
          menu={menu}
          projectActivity={(id: string) => nodes.find((item) => item.id === id)}
          taskBreakpoints={taskBreakpoints}
          addActivity={addActivity}
          createTask={(kind: "starter" | "subtask") => setTaskDialog({kind, path:menu.path})}
          createConnection={(kind: ConnectionKind) => setConnectionDialog({kind, path:menu.path})}
          actions={{
            newProject, importProject: openGenericProject, exportProject, save, refresh: explorerRefresh,
            taskDetails: setTaskDetailsFor, rename: explorerRename, duplicate: explorerDuplicate, testConnection: setConnectionTestOpen, copy: explorerCopy, paste: explorerPaste, remove: explorerRemove,
            openLibrary: (alias: string) => openLibraries("install", alias),
            references: (kind: AssetReferenceTarget["kind"], id: string) => setProjectSearch({ target: { kind, id } }),
            activityReferences: (id: string) => setProjectSearch({ target: { kind: "activity", taskId: task.id, id } }),
            newResourceFolder: () => setFilesDialog({ kind: "folder", parent: "" }),
            newObjectPackage: (category: PackageCategory) => setObjectPackageDialog({category, parent:menu.path}),
            renameObjectPackage: (category: PackageCategory) => {
              const path = menu.path;
              if (path) setObjectPackageDialog({category, renaming:path, parent:path.includes("/") ? path.slice(0, path.lastIndexOf("/")) : undefined});
            },
            removeObjectPackage: (category: PackageCategory) => { if (menu.path) removeObjectPackage(category, menu.path); },
            canPaste: (target: string) => explorerPasteType(target) === explorerClipboard.current?.type,
            renameArtifact: () => setRenameArtifactOpen(true),
            moveToPackage: (category: PackageCategory) => setObjectPackageDialog({category, itemId:menu.id, moving:packagePath(menu.path)}),
            run: (id?: string) => openExecutionSetup("run", id), debug: (id?: string) => openExecutionSetup("debug", id), validate: (id?: string) => { if (id) selectTask(id); runValidation(id ? "task" : "project", id); },
            properties: (type: string, id?: string) => { if (type === "application") setRenameOpen(true); else if (type === "task" && id) selectTask(id); else if (type === "activity" && id) { inspectActivity(id); } else if (type === "resource" && id) navigateTo({ kind: "resource", id }); else if (type === "schema" && id) navigateTo({ kind: "schema", id }); else if (type === "property" && id) setPropertyEditor(id); else if (type === "packaging" || type === "artifact") setPackageOpen(true); },
            selectConnected, copyActivity: copySelection, cutActivity: cutSelection, pasteActivity: pasteSelection,
            deleteActivity: () => void deleteSelectedActivity(),
            toggleBreakpoint: toggleActivityBreakpoint,
            loops: task.groups || [], editLoop: setGroupEditor, deleteLoop: (id: string) => void removeLoop(id),
            selectLoop: (id: string) => { const ids = nodes.filter(item => groupLayout.get(id)?.members.has(item.id)).map(item => item.id); setSelectedIds(ids); setSelected(ids[0] || ""); setSelectedEdge(null); setSelectedResource(null); },
            leaveLoop: (id: string) => {
              const loop = task.groups?.find(item => item.member_activity_ids.includes(id));
              if (!loop || taskReadOnly()) return;
              const box = groupBounds[loop.id];
              mutateTask(current => ({ ...current, groups: leaveLoop(current.groups || [], id), activities: current.activities.map(item => item.id === id ? { ...item, position: { ...item.position, y: box.y + box.height + 24 } } : item) }));
              setLogs([{ level: "INFO", message: `Took ${id} out of the loop ${loop.name}. Check its arrows; Undo (Ctrl+Z) puts it back.` }]);
            },
            groupActivity: createGroup, addNote: task.library_origin ? undefined : addCanvasNote,
            newSchema: () => { setSchemaPackage(packagePath(menu.path)); setSchemaEditor("new"); },
            importBwDataFormat: (mode: "auto" | "sample" | "schema" = "auto") => { schemaImportMode.current = mode; bwDataFormatPackage.current = packagePath(menu.path); bwDataFormatInput.current?.click(); },
            newEnvironment: () => setCreateName("environment"), package: () => setPackageOpen(true),
          }}
          close={() => setMenu(null)}
        />
      )}{" "}
      {objectPackageDialog && <ObjectPackageDialog paths={objectPackageDialog.moving ? explorerPackagePaths(objectPackageDialog.category) : visiblePackagePaths(objectPackageDialog.category)}
        parent={objectPackageDialog.parent} moving={objectPackageDialog.moving} renaming={objectPackageDialog.renaming} validateDestination={packageDestinationConflict}
        onClose={() => setObjectPackageDialog(null)} onSave={saveObjectPackage}/>}
      {renameArtifactOpen && <ObjectPackageDialog paths={[]} artifact renaming={project.packaging?.artifact_name || project.id}
        onClose={() => setRenameArtifactOpen(false)} onSave={name => {
          setProject(current => ({...current, packaging:{...current.packaging, artifact_name:name}}));
          setRenameArtifactOpen(false);
        }}/>}
      {taskDetailsFor && <TaskDetailsDialog key={taskDetailsFor} tasks={project.tasks} taskId={taskDetailsFor} onClose={() => setTaskDetailsFor("")}
        onOpen={(id, activityId) => { setTaskDetailsFor(""); selectTask(id, activityId); }}
        onSave={description => setProject(current => ({ ...current, tasks: current.tasks.map(item => item.id === taskDetailsFor ? { ...item, description } : item) }))}/>}
      {taskDialog && (
        <TaskDialog
          kind={taskDialog.kind}
          packages={explorerPackagePaths("tasks")}
          initialPackage={packagePath(taskDialog.path)}
          validateName={(name, path) => workspaceNameConflict(project, name, path)}
          resources={project.resources}
          schemas={project.schemas}
          createConnection={createConnectionForField}
          connectionOpen={!!connectionDialog}
          onClose={() => setTaskDialog(null)}
          onCreate={(
            name: string,
            starter: Def | undefined,
            path: string,
            endpoint?: EndpointConfig,
          ) => {
            const id = `task-${Date.now()}`, base = { ...newSubtask(id, name), package_path: path };
            let t: Task = base;
            if (starter) {
              // An activity's id is its name.
              const event = uniqueActivityName(activityReferenceName(starter.label), new Set(["end"]));
              t = { ...base, kind: "starter",
                activities: [{ ...base.activities[0], id: event, name: event, type: starter.type, config: { ...newActivityConfig(starter, id), ...endpoint } }, ...base.activities.slice(1)],
                transitions: base.transitions.map(edge => ({ ...edge, source: event })) };
            }
            setProject((p) => ({
              ...p,
              tasks: [...p.tasks, endpoint ? withHttpResponse(t) : t],
              process: undefined,
              active_task_id: id,
            }));
            setOpenTaskIds(current => [...current, id]);
            recordNavigation({ kind: "task", id });
            setSelected(t.activities[0].id); setSelectedIds([t.activities[0].id]);
            setSelectedEdge(null); setSelectedResource(null);
            setExplorerFilter("");
            revealExplorer({ kind: "task", id }, "tasks", path);
            setTaskDialog(null);
          }}
        />
      )}
      {pendingEndpoint && (
        <HttpEndpointSetup
          label={pendingEndpoint.definition.label}
          resources={project.resources}
          schemas={project.schemas}
          createConnection={createConnectionForField}
          connectionOpen={!!connectionDialog}
          onClose={() => setPendingEndpoint(null)}
          onCreate={config => {
            addActivity(pendingEndpoint.definition, pendingEndpoint.position, config);
            setPendingEndpoint(null);
          }}
        />
      )}
      {connectionDialog && (
        <SharedConnectionDialog
          type={["http_client", "http_server"].includes(connectionDialog.kind) ? "http" : connectionDialog.kind === "jboss" ? "jms" : connectionDialog.kind}
          initialProvider={connectionDialog.kind === "jboss" ? DEFAULT_JBOSS_PROVIDER : undefined}
          initialRole={connectionDialog.kind === "http_client" ? "client" : connectionDialog.kind === "http_server" ? "server" : undefined}
          requireInitialRole={!!connectionDialog.select}
          validateName={(name: string) => workspaceNameConflict(project, name, packagePath(connectionDialog.path))}
          properties={project.properties[project.active_environment] || []}
          projectFiles={project.files}
          {...connectionDialogProps(["http_client", "http_server"].includes(connectionDialog.kind) ? "http" : connectionDialog.kind === "jboss" ? "jms" : connectionDialog.kind, true)}
          onSapSchemaFetched={(idoc: any) => upsertSapIdocSchema(idoc)}
          onClose={() => setConnectionDialog(null)}
          onCreate={(r: Resource) => {
            const resource = {...r, package_path:packagePath(connectionDialog.path)};
            setProject((p) => ({ ...p, resources: [...p.resources, resource] }));
            setConnectionDialog(null);
            if (connectionDialog.select) connectionDialog.select(resource);
            else { setSelectedResource(r.id); recordNavigation({ kind: "resource", id: r.id }); }
          }}
        />
      )}
      {editingConnection && (
        <SharedConnectionDialog
          key={editingConnection.id}
          navigation={navigationActions}
          type={editingConnection.type}
          {...connectionDialogProps(editingConnection.type)}
          projectFiles={project.files}
          initial={editingConnection}
          validateName={(name: string) => workspaceNameConflict(project, name, packagePath(editingConnection.package_path), {category:"resources",id:editingConnection.id})}
          reviewEnvironment={connectionReviewProfile?.id === editingConnection.id ? connectionReviewProfile.environment : undefined}
          properties={project.properties[connectionReviewProfile?.id === editingConnection.id ? connectionReviewProfile.environment : project.active_environment] || []}
          onSapSchemaFetched={(idoc: any) => upsertSapIdocSchema(idoc)}
          onClose={() => {setEditingConnection(null); setConnectionReviewProfile(null);}}
          onCreate={(updated: Resource) => {
            setProject((current) => ({ ...current, resources: current.resources.map((item) => item.id === editingConnection.id ? {...updated, package_path:packagePath(item.package_path)} : item) }));
            setSelectedResource(null);
            setEditingConnection(null);
            setConnectionReviewProfile(null);
          }}
        />
      )}
      {taskVariableOwner && <TaskVariablesDialog key={taskVariableOwner.id}
        taskName={taskVariableOwner.name} variables={taskVariableOwner.task_variables || []}
        initialVariable={variableFocus} taskOwner={{
          id: taskVariableOwner.id,
          choices: taskVariableOwners.map(owner => ({id: owner.id, label: `${packagePath(owner.package_path)}/${owner.name}`})),
          onChange: setTaskVariablesFor,
        }}
        schemas={project.schemas.filter(asset => !asset.library_origin || asset.library_origin.public)} readOnly={executionActive}
        referenceOwners={name => taskVariableReferenceOwners(taskVariableOwner, name)}
        references={async name => (await import("./deleteReferences")).objectDeleteReferences(project, { kind: "variable", taskId: taskVariableOwner.id, id: name })}
        onClose={() => setTaskVariablesFor(null)}
        onSave={(variables, originals) => saveTaskVariables(taskVariableOwner.id, variables, originals)}/>}
      {(() => {
        const owner = trackedFieldsFor ? project.tasks.find(item => item.id === trackedFieldsFor && !item.library_origin) : undefined;
        return owner && <TrackedFieldsDialog key={owner.id} task={owner} project={project} readOnly={executionActive}
          onClose={() => setTrackedFieldsFor(null)}
          onSave={fields => {
            setProject(current => ({...current, process: undefined, tasks: current.tasks.map(item => item.id === owner.id && !item.library_origin
              ? {...item, tracked_fields: fields.length ? fields : undefined} : item)}));
            setTrackedFieldsFor(null);
          }}/>;
      })()}
      {lookupOpen !== null && <LookupResources project={project} initialTable={lookupOpen} close={()=>setLookupOpen(null)} save={(lookup_tables: LookupTables,tasks:Project["tasks"],custom_functions:Project["custom_functions"])=>{
        setProject(current=>({...current,process:tasks===current.tasks?current.process:undefined,lookup_tables,tasks,custom_functions}));setLookupOpen(null);
      }}/>}
      {sharedVariablesOpen !== null && <TaskVariablesDialog shared initialVariable={sharedVariablesOpen} taskName={project.name} variables={project.shared_variables || []}
        schemas={project.schemas.filter(asset => !asset.library_origin || asset.library_origin.public)} readOnly={executionActive}
        referenceOwners={(_name, _scope, id) => project.tasks.filter(task => !task.library_origin).flatMap(task => task.activities
          .filter(activity => {
            if (!isSharedVariableActivity(activity)) return false;
            const declaration = sharedVariableForConfig(activity.config || {}, project.shared_variables || []);
            return declaration && sharedVariableKey(declaration) === id;
          })
          .map(activity => `${task.name} / ${activity.name}`))}
        references={async (_name, id) => (await import("./deleteReferences")).objectDeleteReferences(project, { kind: "sharedVariable", id })}
        onClose={() => setSharedVariablesOpen(null)}
        onSave={variables => {
          setProject(current => {
            const declared: SharedVariable[] = variables.map(variable => ({...variable, scope: variable.scope || "application"}));
            const tasks = current.tasks.map(task => {
              if (task.library_origin) return task;
              const activities = task.activities.map(activity => {
                if (!isSharedVariableActivity(activity) || activity.config.sharedVariableId) return activity;
                const declaration = sharedVariableForConfig(activity.config, current.shared_variables || []) ||
                  sharedVariableForConfig(activity.config, declared);
                return declaration ? {...activity, config: bindSharedVariableConfig(activity.config, declaration)} : activity;
              });
              return activities.some((activity, index) => activity !== task.activities[index]) ? {...task, activities} : task;
            });
            return {...current, shared_variables: declared, tasks};
          });
          setSharedVariablesOpen(null);
        }}/>}
      {schemaEditor && (
        <SchemaStudio
          key={schemaEditor === "new" ? "new" : schemaEditor.id}
          navigation={schemaEditor === "new" ? undefined : navigationActions}
          schema={schemaEditor === "new" ? undefined : schemaEditor}
          assets={project.schemas}
          validateName={name => workspaceNameConflict(project, name, schemaEditor === "new" ? schemaPackage : packagePath(schemaEditor.package_path),
            schemaEditor === "new" ? undefined : {category:"schemas",id:schemaEditor.id})}
          onClose={() => setSchemaEditor(null)}
          onSave={(s, signal) => {
            const save = (prepared?: { asset: SchemaDoc; apply: (tasks: Project['tasks']) => Project['tasks'] }) => {
              if (signal?.aborted) return;
              const asset = prepared?.asset ?? s;
              const refreshTasks = prepared?.apply;
              const refreshed = refreshTasks?.(project.tasks);
              if (refreshed && refreshed !== project.tasks) {
                const schemas = project.schemas.map(item => item.id === s.id ? { ...item, ...asset } : item);
                const issues = sampleMappingImpact(project, refreshed, schemas);
                if (issues.length) setSampleWarnings({ projectId: project.id, name: s.name, issues, open: true });
              }
              setProject((p) => p.id !== project.id ? p : ({
                ...p,
                tasks: p.tasks === project.tasks && refreshed ? refreshed : refreshTasks ? refreshTasks(p.tasks) : p.tasks,
                schemas: [...p.schemas.filter((x) => x.id !== s.id), {
                  ...asset,
                  source_path: p.schemas.find(x => x.id === s.id)?.source_path || "",
                  package_path: schemaEditor === "new" ? schemaPackage : packagePath(schemaEditor.package_path),
                }],
              }));
              recordNavigation({ kind: "schema", id: s.id });
              setSchemaEditor(null);
            };
            const refresh = schemaEditor === "new" || s.id !== schemaEditor.id ? undefined : prepareSampleContractRefresh(project.tasks, schemaEditor, s, signal, project.schemas);
            return refresh ? refresh.then(save) : save();
          }}
        />
      )}
      {propertyEditor && (
        <PropertyEditor
          initialProperty={propertySearchKey.current}
          environment={propertyEditor}
          properties={project.properties[propertyEditor] || []}
          project={project}
          onClose={() => { propertySearchKey.current = undefined; setPropertyEditor(null); }}
          onSave={(apply, summary) => {
            setProject(p => apply(p));
            if (summary) setLogs([{ level: "INFO", message: summary }]);
            propertySearchKey.current = undefined;
            setPropertyEditor(null);
          }}
        />
      )}
      {packageOpen && <PackageDialog key={project.id} defaultArtifactName={project.name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "")} packaging={project.packaging} environments={Object.keys(project.properties)} properties={project.properties} tasks={project.tasks} onClose={() => setPackageOpen(false)} onPackage={buildDeploymentPackage} onDeploy={deployDeploymentPackage}/>}
      {groupEditor && (groupEditor === "new" ? newGroup : task.groups?.some(item => item.id === groupEditor)) && <GroupEditor key={groupEditor === "new" ? newGroup?.draft.id : groupEditor}
        isNew={groupEditor === "new"} group={groupEditor === "new" ? newGroup?.draft : (task.groups || []).find(item => item.id === groupEditor)}
        groups={(task.groups || []).map(item => groupEditor === "new" && newGroup?.children.includes(item.id)
          ? { ...item, parent_group_id: newGroup.draft.id } : item)}
        resources={project.resources} activities={nodes} task={task} tasks={project.tasks} schemas={project.schemas} sharedVariables={project.shared_variables}
        properties={project.properties[project.active_environment] || []} customFunctions={project.custom_functions || []}
        onClose={() => { setGroupEditor(null); setNewGroup(null); }}
        onSave={(updated: GroupDefinition) => {
          const children = groupEditor === "new" ? newGroup?.children ?? [] : [];
          mutateTask(current => {
            const groups = (current.groups || []).map(item => item.id === updated.id ? updated :
              children.includes(item.id) ? { ...item, parent_group_id: updated.id } : item);
            return { ...current, groups: groupEditor === "new" ? [...groups, updated] : groups };
          });
          setGroupEditor(null);
          setNewGroup(null);
        }}
        onDelete={removeLoop}/>}
      {sampleGalleryOpen && <SampleGallery {...galleryServices}
        onClose={() => setSampleGalleryOpen(false)}
        onImport={importProject}
        onTryTool={openToolExample}
      />}
      {apiBlueprintOpen && <ApiBlueprint resources={project.resources} tasks={project.tasks} packages={explorerPackagePaths("tasks")} projectId={project.id} onPrepareUpdate={persistProject} onUpdated={(updated,warnings,revision)=>{const saved=normalizeProject(updated);if(revision)projectRevisions.set(String(saved.id).toLowerCase(),revision);savedProjectSnapshot.current=JSON.stringify(saved);writer.stored={id:saved.id,body:JSON.stringify(saved)};setProject(saved);setLogs([{level:"INFO",message:"API contract updated. Start an API task to host the updated routes."},...(warnings||[]).map(message=>({level:"WARN",message}))]);}} onClose={() => setApiBlueprintOpen(false)} onApply={applyApiBlueprint} onHost={hostApiBlueprint}/>}
      {jiraStoryOpen && <JiraStoryDialog project={project} preferredTransition={selectedEdge || undefined} onClose={() => setJiraStoryOpen(false)} onApply={applyJiraStory} onDownload={browserDownload}
        renderProjectBuilder={(seed, back) => <ModalLayer>
          <div className="runtime-modal home-project-build" role="dialog" aria-modal="true" aria-label="Build Jira project"
            onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); setJiraStoryOpen(false); } }}>
            <header><b>Build Jira project</b><button type="button" aria-label="Close project builder" onClick={() => setJiraStoryOpen(false)}>×</button></header>
            <div className="home-build-panel"><NewAIProjectBuilder seed={seed} onClose={back}
              onCreate={draft => applyJiraStory({scope: "project", draft})}/></div>
          </div>
        </ModalLayer>}/>}
      {aiFlowRequirement !== null && <JiraStoryDialog initialRequirement={aiFlowRequirement}
        project={project} preferredTransition={selectedEdge || undefined} onClose={() => setAiFlowRequirement(null)}
        onApply={change => applyJiraStory(change, "AI Build")} onDownload={browserDownload}/>}
      {aiBuilderOpen && <AIBuilderDialog currentTask={task} project={project} packages={explorerPackagePaths("tasks")} onClose={() => setAiBuilderOpen(false)}
        onReviewFlow={requirement => { setAiBuilderOpen(false); setAiFlowRequirement(requirement); }}
        prepare={(proposal: AIProposal, mode, destination) => {
          if (mode === "task" && task.kind === "subtask" && proposal.project.tasks[0]?.kind === "starter" &&
              project.tasks.some(item => item.activities.some(activity => calledTask(activity)?.id === task.id))) {
            throw new Error("This subtask is called by another task. Generate a separate starter task to keep those calls valid.");
          }
          return prepareAiDraft(project, task, proposal, mode, destination);
        }}
        onApply={(draft: AIProjectDraft) => {
          const id = draft.project.active_task_id;
          setOpenTaskIds(draft.scope === "project" ? [id] : [...new Set([...openTaskIds, id])]);
          setProject(draft.project);
          setSelected(""); setSelectedIds([]); setSelectedEdge(null); setAiBuilderOpen(false);
          setLogs([{ level: "INFO", message: `Applied AI Build design. ${draft.issues.length} validation findings remain in the draft.` }]);
        }}/>}
      {helpDialog === "diagnostics" ? <StudioDiagnosticsDialog onClose={() => setHelpDialog(null)}/>
        : helpDialog === "transports" ? <TransportsDialog installed={installedGroupNames} onClose={() => setHelpDialog(null)}/>
        : helpDialog && <HelpDialog mode={helpDialog} onClose={() => setHelpDialog(null)}/>}
      {currentValidation && <ValidationReview key={currentValidation.taskId ?? "project"}
        title={currentValidation.title} open={currentValidation.open}
        issues={currentValidation.open ? currentValidation.issues.map(issue => ({ issue, location: findingLocation(issue) })) : []}
        onClose={closeValidation} onRefresh={refreshValidation} onOpen={openFinding}/>}
      {currentSampleWarnings && <ValidationReview key={`sample-warnings:${currentSampleWarnings.name}`} sampleWarnings
        title={`Sample mapping warnings · ${currentSampleWarnings.name}`} open={currentSampleWarnings.open}
        issues={currentSampleWarnings.open ? currentSampleWarnings.issues.map(issue => ({ issue, location: findingLocation(issue) })) : []}
        onClose={() => setSampleWarnings({ ...currentSampleWarnings, open: false })}
        onOpen={issue => {
          setSampleWarnings({ ...currentSampleWarnings, open: false });
          if (issue.taskId && issue.target?.kind === "input") openInputMapping(issue.taskId, issue.activityId, issue.target.field);
        }}/>}
      {catchAIOpen && <CatchAIDialog key={`${project.id}:${task.id}:${catchAIOpen}:${catchAIOptions.join("|")}`} logs={executionLogEntries} tasks={project.tasks} task={task} schemas={project.schemas || []} handled={catchAIHandled} options={catchAIOptions} onClose={() => setCatchAIOpen(null)} onApply={(types: string[]) => { createExceptionHandlers(catchAIOpen, types); setCatchAIOpen(null); }}/>}
      {openSourceOpen && <OpenProjectSourceDialog onClose={() => setOpenSourceOpen(false)} onFile={(type: any) => { setOpenSourceOpen(false); void importFromFileSystem(type); }} onFolder={() => { setOpenSourceOpen(false); void importProjectFolder(); }} onLibrary={() => { setOpenSourceOpen(false); void importLibraryFile(); }}/>}
      {exportSourceOpen && <OpenProjectSourceDialog title="Export MINA project" actionLabel="Export" onClose={() => setExportSourceOpen(false)} onFile={(type: any) => { setExportSourceOpen(false); exportGenericProject(type); }} onFolder={() => { setExportSourceOpen(false); exportGenericProject("folder"); }} exportMode/>}
      {createName === "project" && <RenameApplication creating name="New-Integration-Application"
        onClose={() => setCreateName(null)} onSave={(name: string) => { setCreateName(null); newProject(name); }}/>}
      {createName === "environment" && <RenameApplication creating entity="environment" name=""
        normalizeName={(value: string) => studioObjectName(value).toLowerCase()}
        validateName={(name: string) => Object.keys(project.properties).some(key => studioNameKey(key) === studioNameKey(name)) ? "An environment with this name already exists." : ""}
        onClose={() => setCreateName(null)} onSave={(name: string) => {
          setProject(current => ({...current, properties: {...current.properties, [name]: [
            ...newEnvironmentProperties([
              ...current.resources.filter(resource => !resource.library_origin).map(resource => resource.type),
              ...current.tasks.flatMap(task => task.activities.map(activity => activity.type)),
            ]),
            ...structuredClone((current.libraries || []).flatMap(pin => (pin.profile_defaults || []).map(({ key, value, data_type }) => ({ key, value, data_type })))),
          ]}}));
          setCreateName(null);
        }}/>}
      {renameOpen && (
        <RenameApplication
          name={project.name}
          onClose={() => setRenameOpen(false)}
          onSave={(name: string) => {
            const artifactName = name.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "integration-application";
            setProject((p) => ({
              ...p,
              name,
              packaging: {
                ...p.packaging,
                artifact_name: !p.packaging?.artifact_name || p.packaging.artifact_name === p.id || p.packaging.artifact_name === p.name.toLowerCase().replace(/[^a-z0-9]+/g, "-") ? artifactName : p.packaging.artifact_name,
              },
            }));
            setRenameOpen(false);
          }}
        />
      )}
      {renameExplorerItem && (
        <RenameApplication
          entity={renameExplorerItem.type === "resource" ? "connection" : renameExplorerItem.type === "property" ? "environment" : renameExplorerItem.type}
          name={renamedObject?.name || renameExplorerItem.id}
          normalizeName={renamedCategory === "schemas" ? (value: string) => schemaObjectName(value, renamedObject?.name) : studioObjectName}
          validateName={(name: string) => renamedCategory && renamedObject
            ? workspaceNameConflict(project, name, packagePath(renamedObject.package_path), {category:renamedCategory,id:renamedObject.id})
            : !studioEnvironmentEnabled(name) && !Object.keys(project.properties).some(key => key !== renameExplorerItem.id && studioEnvironmentEnabled(key))
              ? "Keep at least one environment that is not production, so you can run and debug."
            : Object.keys(project.properties).some(key => key !== renameExplorerItem.id && studioNameKey(key) === studioNameKey(name)) ? "An environment with this name already exists." : ""}
          onClose={() => setRenameExplorerItem(null)}
          onSave={(name: string) => {
            const id = renameExplorerItem.id;
            setProject(current => {
              if (renamedCategory === "schemas") {
                const schema = current.schemas.find(item => item.id === id);
                if (!schema) return current;
                return { ...current, tasks: relinkRenamedSchema(current.tasks, schema, name, current.schemas),
                  schemas: current.schemas.map(item => item.id === id ? { ...item, name } : item) };
              }
              if (renamedCategory === "tasks") return {...current, tasks: pinTaskCalls(current.tasks, id).map(item => item.id === id ? {...item, name} : item)};
              if (renamedCategory) return {...current, [renamedCategory]:current[renamedCategory].map(item => item.id === id ? {...item,name} : item)};
              const properties = {...current.properties};
              if (name === id || !properties[id]) return current;
              properties[name] = properties[id]; delete properties[id];
              return {...current, properties, active_environment: current.active_environment !== id ? current.active_environment
                : studioEnvironmentEnabled(name) ? name : Object.keys(properties).find(studioEnvironmentEnabled) || "local"};
            });
            setRenameExplorerItem(null);
          }}
        />
      )}
    </div>
  );
}
function GroupExpressionTarget({ label, value, onChange, placeholder, help, kind = "expression" }: any) {
  const display = typeof value === "string" ? value : value === undefined ? "" : JSON.stringify(value);
  const accept = (event: React.DragEvent) => {
    event.preventDefault();
    const expression = event.dataTransfer.getData("expression");
    if (!expression) return;
    if (expression.startsWith("__mina_constant__:")) {
      try { onChange(JSON.parse(expression.slice("__mina_constant__:".length))); }
      catch { onChange(expression); }
    } else onChange(expression);
  };
  return <label className="group-expression-target wide" onDragOver={(event) => { event.preventDefault(); event.dataTransfer.dropEffect = "copy"; }} onDrop={accept}><span><b>{label}</b><small>{help}</small></span><div><input value={display} onChange={(event) => onChange(event.target.value)} placeholder={placeholder}/><i>{kind === "boolean" ? "BOOL" : kind === "collection" ? "[ ]" : "fx"}</i></div></label>;
}

function groupConfigDefaults(type: GroupDefinition["type"]) {
  const maxIterations = "${properties.advanced.groupMaxIterations}";
  if (type === "repeat_on_error") return { retryCount: "${properties.advanced.retryCount}", retryIntervalSeconds: "${properties.advanced.retryIntervalSeconds}", stopCondition: "false", indexVariable: "index" };
  if (type === "parallel_for_each") return { maxConcurrency: 4, batchSize: 1, maxIterations, indexVariable: "index", currentElementName: "currentElement" };
  if (type === "scatter_gather" || type === "async") return { maxConcurrency: 4 };
  if (["while", "repeat", "iterate", "for_each"].includes(type)) return { maxIterations, indexVariable: "index", ...(["iterate", "for_each"].includes(type) ? { currentElementName: "currentElement", itemVariable: "currentElement", ...(type === "for_each" ? { iterationMode: "collection" } : {}) } : {}) };
  return {};
}

function GroupEditor({ group, isNew, groups, resources, activities, task, tasks, schemas, sharedVariables, properties, customFunctions, onClose, onSave, onDelete }: any) {
  const [draft, setDraft] = useState<GroupDefinition>(() => {
    const initial: GroupDefinition = structuredClone(group);
    const stored = initial.config || {};
    const config: GroupDefinition["config"] = { ...groupConfigDefaults(initial.type), ...stored };
    if (initial.type === "for_each") config.iterationMode = (stored.collection ?? stored.source) != null && (stored.collection ?? stored.source) !== ""
      ? "collection" : stored.iterationMode === "range" || (stored.start != null && stored.end != null) ? "range" : "collection";
    return { ...initial, config };
  });
  const [opened] = useState(() => JSON.stringify(draft));
  const close = () => { if (JSON.stringify(draft) === opened || confirm("Discard your changes to this loop?")) onClose(); };
  const [section, setSection] = useState<"Setup" | "Activities" | "Advanced">("Setup");
  const [memberQuery, setMemberQuery] = useState("");
  const [showUnavailable, setShowUnavailable] = useState(false);
  const [showSources, setShowSources] = useState(false);
  const headingId = React.useId();
  const dialog = useRef<HTMLDivElement>(null);
  const configsByType = useRef<Partial<Record<GroupType, GroupDefinition["config"]>>>({});
  const currentGroup = groupCatalog[draft.type];
  const nameConflict = groups.some((item: GroupDefinition) => item.id !== draft.id && studioNameKey(item.name) === studioNameKey(draft.name));
  const owners = new Map<string, string>(); groups.forEach((item: GroupDefinition) => item.member_activity_ids.forEach((id) => owners.set(id, item.id)));
  const patchConfig = (key: string, value: any) => setDraft(current => {
    const config = { ...current.config, [key]: value };
    if (key === "source") delete config.collection;
    return { ...current, config };
  });
  const localVariables: { name: string; value: any }[] = Array.isArray(draft.config.localVariables) ? draft.config.localVariables : [];
  const faultHandlers: { action: string; types: string[]; value?: any }[] = Array.isArray(draft.config.faultHandlers) ? draft.config.faultHandlers : [];
  const invalidLocals = localVariables.some(({ name }) => !/^[A-Za-z_][A-Za-z0-9_]*$/.test(name)) ||
    new Set(localVariables.map(({ name }) => name)).size !== localVariables.length;
  const collectionGroup = ["iterate", "for_each", "parallel_for_each"].includes(draft.type);
  const loopVariables = [
    ...(collectionGroup || ["while", "repeat", "repeat_on_error"].includes(draft.type) ? [draft.config.indexVariable || "index"] : []),
    ...(collectionGroup ? [draft.config.currentElementName || draft.config.itemVariable || "currentElement"] : []),
    ...(collectionGroup && draft.config.accumulateOutput && draft.config.accumulatorVariable ? [draft.config.accumulatorVariable] : []),
  ].map(value => String(value).trim());
  const loopVariableError = loopVariables.some(value => !/^[A-Za-z_][\w-]*$/.test(value)) ? "Use a letter or _ first, then letters, digits, _ or - in loop variable names."
    : new Set(loopVariables).size !== loopVariables.length ? "Give each loop variable a different name." : "";
  const enclosingItem = collectionGroup && draft.parent_group_id && activityGroupVariables(undefined, {...task, groups},
    tasks, schemas, resources, false, draft.parent_group_id).some(variable => variable.iterationItem);
  const routedGroup = ["parallel_for_each", "scatter_gather", "first_successful", "async"].includes(draft.type);
  const scopeGroup = ["scope", "none", "transaction_jdbc"].includes(draft.type);
  const editLocal = (index: number, patch: Partial<typeof localVariables[number]>) =>
    patchConfig("localVariables", localVariables.map((variable, i) => i === index ? { ...variable, ...patch } : variable));
  const editHandler = (index: number, patch: Partial<typeof faultHandlers[number]>) =>
    patchConfig("faultHandlers", faultHandlers.map((handler, i) => i === index ? { ...handler, ...patch } : handler));
  const moveHandler = (index: number, offset: number) => {
    const next = [...faultHandlers];
    const [handler] = next.splice(index, 1);
    next.splice(index + offset, 0, handler);
    patchConfig("faultHandlers", next);
  };
  const toggleMember = (id: string) => setDraft((current) => ({ ...current, member_activity_ids: current.member_activity_ids.includes(id) ? current.member_activity_ids.filter((item) => item !== id) : [...current.member_activity_ids, id] }));
  const nestedGroups = new Set([draft.id]); let changed = true; while (changed) { changed = false; groups.forEach((item: GroupDefinition) => { if (item.parent_group_id && nestedGroups.has(item.parent_group_id) && !nestedGroups.has(item.id)) { nestedGroups.add(item.id); changed = true; } }); }
  const memberIds = new Set<string>(groups.filter((item: GroupDefinition) => nestedGroups.has(item.id)).flatMap((item: GroupDefinition) => item.id === draft.id ? draft.member_activity_ids : item.member_activity_ids));
  draft.member_activity_ids.forEach((id) => memberIds.add(id));
  const wiring = { ...describeGroupWiring(draft.type, memberIds, task.transitions || []), issues: loopWiringProblems(draft, groups, memberIds, task.transitions || [], activities) };
  if (scopeGroup && faultHandlers.some(handler => handler.action === "continue")) {
    const exits = (task.transitions as Edge[]).filter(edge => memberIds.has(edge.source) && !memberIds.has(edge.target));
    if (exits.length !== 1 || (exits[0].type && exits[0].type !== "success")) {
      wiring.issues.push("Connect one Success transition out of the loop to continue after a fault.");
    }
  }
  const entry = activities.find((item: Node) => item.id === wiring.entryIds[0]);
  const upstream = showSources && entry ? upstreamActivitySources(entry, task, tasks, schemas, resources, false, sharedVariables) : [];
  const memberSources = showSources && ["while", "repeat", "repeat_on_error", "iterate", "for_each"].includes(draft.type) ? activities.filter((item: Node) => memberIds.has(item.id)).map((activity: Node) => ({ activity, distance: 0, fields: activityContract(activity).output, scope: "Current loop / prior iteration output" })) : [];
  const sourceIds = new Set(upstream.map((source: any) => source.activity.id));
  const dataSources = [...upstream, ...memberSources.filter((source: any) => !sourceIds.has(source.activity.id))];
  const activityName = (id: string) => activities.find((item: Node) => item.id === id)?.name || id;
  const childGroups = groups.filter((item: GroupDefinition) => item.parent_group_id === draft.id);
  const visibleMembers = activities.filter((item: Node) => {
    const unavailable = isEventActivity(item) || ["end", "catch"].includes(item.type) || owners.has(item.id) && owners.get(item.id) !== draft.id;
    return (showUnavailable || !unavailable || draft.member_activity_ids.includes(item.id)) &&
      `${item.name} ${item.type}`.toLowerCase().includes(memberQuery.trim().toLowerCase());
  });
  const optionalNumbers = ["batchSize", "maxConcurrency", "routeTimeoutSeconds", "maxIterations", "increment", "retryCount", "retryIntervalSeconds"];
  const selectedConnection = draft.config.resourceId;
  const configuredConnections = [...new Set(activities.filter((item: Node) => memberIds.has(item.id) && item.type === "jdbc").map((item: Node) => item.config.resourceId).filter(Boolean))];
  const inferredConnection = configuredConnections.length === 1 ? configuredConnections[0] : undefined;
  const rangeMode = draft.type === "for_each" && draft.config.iterationMode === "range";
  const collection = draft.config.collection ?? draft.config.source;
  const countMode = draft.type === "repeat" && !draft.config.condition && (draft.config.count != null || draft.config.iterations != null);
  const setupError = loopSetupProblem(draft, !!(selectedConnection || inferredConnection));
  const save = () => {
    const config = { ...draft.config };
    for (const key of ["indexVariable", "currentElementName", "itemVariable", "accumulatorVariable"]) if (typeof config[key] === "string") {
      config[key] = config[key].trim();
      if (!config[key]) delete config[key];
    }
    for (const key of optionalNumbers) if (typeof config[key] === "string" && !config[key].trim()) delete config[key];
    if (draft.type === "transaction_jdbc" && !config.resourceId && inferredConnection) config.resourceId = inferredConnection;
    onSave({ ...draft, name: studioObjectName(draft.name), config, parent_group_id: draft.type === "async" ? null : draft.parent_group_id });
  };
  return <ModalLayer className="modal-backdrop">
    <div ref={dialog} className="runtime-modal group-editor-dialog" role="dialog" aria-modal="true" aria-labelledby={headingId}
      onKeyDown={event => {
        event.stopPropagation();
        if (event.key === "Escape") { event.preventDefault(); close(); }
        if (event.key !== "Tab") return;
        const controls = [...(dialog.current?.querySelectorAll<HTMLElement>("button:enabled, input:enabled, select:enabled, textarea:enabled, summary, [tabindex='0']") ?? [])]
          .filter(element => element.getClientRects().length > 0);
        const first = controls[0], last = controls[controls.length - 1];
        if (document.activeElement === (event.shiftKey ? first : last)) {
          event.preventDefault();
          (event.shiftKey ? last : first)?.focus();
        }
      }}>
    <header><span><Workflow aria-hidden="true"/><b id={headingId}>{isNew ? "Create loop" : "Edit loop"}</b></span>
      <button type="button" aria-label="Close loop editor" onClick={close}>×</button></header>
    <nav className="group-editor-nav" aria-label="Loop settings">
      {(["Setup", "Activities", "Advanced"] as const).map(label => <button type="button" key={label}
        aria-pressed={section === label} onClick={() => setSection(label)}>{label}{label === "Activities" && <span> · {memberIds.size}</span>}</button>)}
    </nav>
    <main>
    <section className="group-editor-panel" hidden={section !== "Setup"}>
    <label>Loop name<input autoFocus value={draft.name} aria-invalid={nameConflict} onChange={event => setDraft({ ...draft, name: event.target.value })}/>
      {nameConflict && <small className="endpoint-setup-error" role="alert">A loop with this name already exists in this task.</small>}</label>
    <label>Loop type<select value={draft.type} onChange={event => {
      const type = event.target.value as GroupType;
      configsByType.current[draft.type] = draft.config;
      setDraft({ ...draft, type, config: configsByType.current[type] ?? groupConfigDefaults(type) });
    }}>
      {groupCategories.map(category => <optgroup key={category} label={category}>
        {groupTypes.filter(type => groupCatalog[type].category === category).map(type => <option key={type} value={type}>{groupCatalog[type].label}</option>)}
      </optgroup>)}
    </select></label>
    <p className="group-type-help">{currentGroup.help}</p>
    {setupError && <p className="group-setup-status" role="status">{setupError}</p>}
    {draft.type === "for_each" && <label>For Each source<select value={draft.config.iterationMode || "collection"} onChange={(event) => setDraft((current) => { const config: Record<string, any> = { ...current.config, iterationMode: event.target.value }; if (event.target.value === "range") { delete config.source; delete config.collection; } else { delete config.start; delete config.end; delete config.increment; } return { ...current, config }; })}><option value="collection">Collection elements</option><option value="range">Counter range</option></select></label>}
    {draft.type === "repeat" && <label>Repeat mode<select value={countMode ? "count" : "condition"} onChange={event => {
      const config = { ...draft.config };
      if (event.target.value === "count") {
        delete config.condition;
        config.count = config.count ?? config.iterations ?? 1;
      } else {
        delete config.count;
        delete config.iterations;
      }
      setDraft({ ...draft, config });
    }}><option value="condition">Until a condition is true</option><option value="count">Fixed number of times</option></select></label>}
    {!["scope", "none", "critical_section", "transaction_jdbc", "pick_first"].includes(draft.type) && <div className={showSources ? "group-data-mapper" : "group-data-fields"}>
      <button type="button" className="group-sources-toggle" aria-expanded={showSources} onClick={() => setShowSources(!showSources)}>{showSources ? "Hide data and functions" : "Show data and functions"}</button>
      {showSources && <DataSourcePane properties={properties} sources={dataSources} customFunctions={customFunctions}
        initialInputFields={boundaryFields(task, "start", schemas)}
        runtimeVariables={activityGroupVariables(undefined, {...task, groups: [...groups.filter((item: GroupDefinition) => item.id !== draft.id), draft]},
          tasks, schemas, resources, true, draft.id)}/>}
      <div className="group-condition-targets">
      {["if", "while"].includes(draft.type) && <GroupExpressionTarget label={draft.type === "if" ? "If condition" : "While True condition"} kind="boolean" value={draft.config.condition} onChange={(value: any) => patchConfig("condition", value)} placeholder="${input.enabled} == true" help={draft.type === "if" ? "Evaluated before entering the loop." : "Evaluated before every pass. The index and position() refer to the upcoming pass and start at 1."}/>}
      {(collectionGroup && (draft.type !== "for_each" || draft.config.iterationMode !== "range")) && <GroupExpressionTarget label="Collection to iterate" kind="collection" value={collection} onChange={(value: any) => patchConfig("source", value)} placeholder={enclosingItem ? "current-element()/lines/line" : "${Read.records}"} help={enclosingItem ? "At loop entry, current-element() is the enclosing item. Inside this loop, it refers to the inner item or batch." : "Resolved once at loop entry. The loop visits every item in the collection."}/>}
      {draft.type === "for_each" && draft.config.iterationMode === "range" && <><GroupExpressionTarget label="Start counter" kind="number" value={draft.config.start} onChange={(value: any) => patchConfig("start", value)} placeholder="1" help="Inclusive first counter value."/><GroupExpressionTarget label="End counter" kind="number" value={draft.config.end} onChange={(value: any) => patchConfig("end", value)} placeholder="${properties.batch.end}" help="Inclusive final counter value."/><GroupExpressionTarget label="Increment" kind="number" value={draft.config.increment ?? 1} onChange={(value: any) => patchConfig("increment", value)} placeholder="1" help="Positive or negative counter step; zero is rejected."/></>}
      {collectionGroup && <GroupExpressionTarget label="Batch size" kind="number" value={draft.config.batchSize ?? 1} onChange={(value: any) => patchConfig("batchSize", value)} help="Use 1 for one item per iteration. A larger value passes an array each time, including the final partial batch."/>}
      {routedGroup && draft.type !== "first_successful" && <GroupExpressionTarget label="Maximum concurrency" kind="number" value={draft.config.maxConcurrency ?? 4} onChange={(value: any) => patchConfig("maxConcurrency", value)} help="Maximum simultaneous routes or background jobs, from 1 to 64."/>}
      {routedGroup && <GroupExpressionTarget label="Route timeout (seconds)" kind="number" value={draft.config.routeTimeoutSeconds ?? 0} onChange={(value: any) => patchConfig("routeTimeoutSeconds", value)} help="Zero waits for the route to finish using its activity timeouts."/>}
      {draft.type === "repeat" && (countMode
        ? <GroupExpressionTarget label="Repeat count" kind="number" value={draft.config.count ?? draft.config.iterations} onChange={(value: any) => patchConfig("count", value)} help="Number of passes through the loop."/>
        : <GroupExpressionTarget label="Repeat Until True condition" kind="boolean" value={draft.config.condition} onChange={(value: any) => patchConfig("condition", value)} placeholder="${Check.complete} == true" help="The loop executes once, then repeats until this condition becomes true."/>)}
      {draft.type === "repeat_on_error" && <GroupExpressionTarget label="Repeat-on-error stop condition" kind="boolean" value={draft.config.stopCondition} onChange={(value: any) => patchConfig("stopCondition", value)} placeholder="${vars.index} >= 3 or ${context.error.code} == 'NON_RETRYABLE'" help="Evaluated only after an unhandled activity error. False retries the complete loop; true stops retrying and propagates the error."/>}
      {draft.type === "repeat_on_error" && <><GroupExpressionTarget label="Maximum retry count" kind="number" value={draft.config.retryCount} onChange={(value: any) => patchConfig("retryCount", value)} placeholder="${properties.advanced.retryCount}" help="Additional attempts after the first failure; accepts an environment property or expression."/><GroupExpressionTarget label="Retry interval (seconds)" kind="number" value={draft.config.retryIntervalSeconds} onChange={(value: any) => patchConfig("retryIntervalSeconds", value)} placeholder="${properties.advanced.retryIntervalSeconds}" help="Delay between attempts, resolved from the active runtime environment."/></>}
      </div></div>}
    {draft.type === "critical_section" && <label className="wide">Shared lock name<input value={draft.config.lockName || ""} onChange={event => patchConfig("lockName", event.target.value)} placeholder="Optional"/></label>}
    {draft.type === "transaction_jdbc" && <label className="wide">JDBC shared connection<select value={selectedConnection || ""} onChange={event => patchConfig("resourceId", event.target.value)}>
      <option value="">{inferredConnection ? `Use member connection (${resources.find((item: Resource) => item.id === inferredConnection)?.name ?? inferredConnection})` : "Select connection…"}</option>
      {resources.filter((item: Resource) => item.type === "jdbc").map((item: Resource) => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label>}
    </section>
    <section className="group-editor-panel" hidden={section !== "Advanced"}>
    <label>Parent loop<select disabled={draft.type === "async"} value={draft.type === "async" ? "" : draft.parent_group_id || ""} onChange={event => setDraft({ ...draft, parent_group_id: event.target.value || null })}>
      <option value="">Top level</option>{groups.filter((item: GroupDefinition) => !nestedGroups.has(item.id))
        .map((item: GroupDefinition) => <option key={item.id} value={item.id}>{item.name}</option>)}
    </select></label>
      {["while", "repeat", "iterate", "for_each", "parallel_for_each"].includes(draft.type) && <GroupExpressionTarget label="Maximum iterations" kind="number" value={draft.config.maxIterations} onChange={(value: any) => patchConfig("maxIterations", value)} placeholder="${properties.advanced.groupMaxIterations}" help="Environment-resolved runaway protection. This does not replace the condition or collection size."/>}
    {draft.type === "repeat_on_error" && <label className="group-check"><input type="checkbox" checked={draft.config.resetOnRetry === true} onChange={event => patchConfig("resetOnRetry", event.target.checked)}/><span><b>Restore input and variables on retry</b><small>Each attempt starts with the payload and variables captured on entry.</small></span></label>}
    {collectionGroup && !routedGroup && <label className="group-check"><input type="checkbox" checked={draft.config.preservePayload === true} onChange={event => patchConfig("preservePayload", event.target.checked)}/><span><b>Preserve incoming payload</b><small>Send the original payload downstream after the last iteration.</small></span></label>}
    {scopeGroup && <section className="group-members">
      <b>Local variables</b>
      {localVariables.map((variable, index) => <div className="group-rule-row" key={index}>
        <label>Variable name<input value={variable.name} onChange={event => editLocal(index, { name: event.target.value })}/></label>
        <GroupExpressionTarget label="Initial value" value={variable.value} onChange={(value: any) => editLocal(index, { value })} placeholder="${input.value}" help="Evaluated against the incoming scope data."/>
        <button type="button" onClick={() => patchConfig("localVariables", localVariables.filter((_, i) => i !== index))}>Remove variable</button>
      </div>)}
      {invalidLocals && <p role="alert">Enter a unique identifier for each local variable.</p>}
      <button type="button" onClick={() => patchConfig("localVariables", [...localVariables, { name: "", value: null }])}>Add local variable</button>
      <b>Fault handlers</b><small>The first handler matching the fault type or code runs. Leave the filter empty to match any fault.</small>
      {faultHandlers.map((handler, index) => <div className="group-rule-row" key={index}>
        <label>Behavior<select value={handler.action} onChange={event => editHandler(index, { action: event.target.value })}><option value="continue">Continue after loop</option><option value="propagate">Propagate fault</option></select></label>
        <label>Fault types or codes<input value={handler.types.join(",")} placeholder="Optional, comma separated" onChange={event => editHandler(index, { types: event.target.value.split(",") })}/></label>
        {handler.action === "continue" && <GroupExpressionTarget label="Continuation output" value={handler.value} onChange={(value: any) => editHandler(index, { value })} placeholder="Defaults to the fault document" help="Map an expression such as ${context.error}."/>}
        <button type="button" disabled={index === 0} onClick={() => moveHandler(index, -1)}>Move handler up</button>
        <button type="button" disabled={index === faultHandlers.length - 1} onClick={() => moveHandler(index, 1)}>Move handler down</button>
        <button type="button" onClick={() => patchConfig("faultHandlers", faultHandlers.filter((_, i) => i !== index))}>Remove handler</button>
      </div>)}
      <button type="button" onClick={() => patchConfig("faultHandlers", [...faultHandlers, { action: "continue", types: [] }])}>Add fault handler</button>
    </section>}
    {["iterate", "for_each", "parallel_for_each", "while", "repeat", "repeat_on_error"].includes(draft.type) && <label>Index variable<input placeholder="index" value={draft.config.indexVariable ?? "index"} onChange={(event) => patchConfig("indexVariable", event.target.value)}/></label>}
    {collectionGroup && <><label>Current element name<input placeholder="currentElement" value={draft.config.currentElementName ?? draft.config.itemVariable ?? "currentElement"} onChange={(event) => setDraft((current) => ({ ...current, config: { ...current.config, currentElementName: event.target.value, itemVariable: event.target.value } }))}/><small>Available to every enclosed activity as a loop variable.</small></label>{!routedGroup && <><label className="group-check"><input type="checkbox" checked={draft.config.accumulateOutput === true} onChange={(event) => patchConfig("accumulateOutput", event.target.checked)}/><span><b>Accumulate iteration output</b><small>Collect the loop exit output after every successful iteration.</small></span></label>{draft.config.accumulateOutput && <label>Accumulated output variable<input placeholder={`${draft.id}Results`} value={draft.config.accumulatorVariable ?? `${draft.id}Results`} onChange={(event) => patchConfig("accumulatorVariable", event.target.value)}/></label>}</>}</>}
    {loopVariableError && <p className="group-setup-status" role="alert">{loopVariableError}</p>}
    </section>
    <section className="group-editor-panel" hidden={section !== "Activities"}>
      <section className="group-wiring" aria-label="Loop wiring">
        <dl><div><dt>Entry activities</dt><dd>{wiring.entryIds.map(activityName).join(" · ") || "None"}</dd></div>
        <div><dt>Next activities</dt><dd>{wiring.nextIds.map(activityName).join(" · ") || "None"}</dd></div></dl>
        {wiring.issues.length > 0 && <ul role="status">{wiring.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
        {childGroups.length > 0 && <p>Included loops · {childGroups.map((item: GroupDefinition) => item.name).join(" · ")}</p>}
      </section>
      <div className="group-member-tools">
        <label>Find activities<input type="search" value={memberQuery} onChange={event => setMemberQuery(event.target.value)} placeholder="Search by name or type"/></label>
        <label className="group-check"><input type="checkbox" checked={showUnavailable} onChange={event => setShowUnavailable(event.target.checked)}/> Show unavailable activities</label>
      </div>
      <section className="group-members" aria-label="Direct activity members">
        {!visibleMembers.length && <p role="status">{memberQuery.trim() ? "No matching activities." : "No activities are available to add."}</p>}
        {visibleMembers.map((item: Node) => {
          const owner = owners.get(item.id), boundary = isEventActivity(item) || ["end", "catch"].includes(item.type);
          const checked = draft.member_activity_ids.includes(item.id);
          const disabled = !checked && (boundary || (!!owner && owner !== draft.id));
          return <label key={item.id} className={disabled ? "disabled" : ""}>
            <input type="checkbox" disabled={disabled} checked={checked} onChange={() => toggleMember(item.id)}/>
            <span><b>{item.name}</b><small>{boundary ? "Task boundary" : disabled ? `Owned by ${groups.find((candidate: GroupDefinition) => candidate.id === owner)?.name}` : item.type}</small></span>
          </label>;
        })}
      </section>
    </section>
  </main>
  <footer>
    {!isNew && <button type="button" className="danger" onClick={() => onDelete(draft.id)}><Trash2/> Delete loop</button>}
    <span className="group-footer-status">{invalidLocals ? <button type="button" onClick={() => setSection("Advanced")}>Review local variable names</button>
      : loopVariableError ? <button type="button" onClick={() => setSection("Advanced")}>Review loop variable names</button>
      : !memberIds.size ? <button type="button" onClick={() => setSection("Activities")}>Choose the activities to run in this loop</button>
      : setupError ? <button type="button" onClick={() => setSection("Setup")}>{setupError}</button>
      : wiring.issues.length ? <button type="button" onClick={() => setSection("Activities")}>Review wiring ({wiring.issues.length})</button> : null}</span>
    <button type="button" onClick={close}>Cancel</button>
    <button type="button" className="primary" disabled={nameConflict || invalidLocals || !!loopVariableError || !draft.name.trim() || !memberIds.size} onClick={save}><Save/> {isNew ? "Create loop" : "Save loop"}</button>
  </footer></div></ModalLayer>;
}

function CatchAIDialog({ options, tasks, task, schemas, handled, logs, onClose, onApply }: {
  options: string[]; tasks: Task[]; task: Task; schemas: SchemaDoc[]; handled: Set<string>;
  logs: {taskId?: string; fault?: {type?: string; activityId?: string}}[];
  onClose: () => void; onApply: (types: string[]) => void;
}) {
  const [selected, setSelected] = useState<string[]>([]);
  const [query, setQuery] = useState('');
  const evidence = useMemo(() => {
    const sites = new Map<string, Set<string>>();
    possibleTaskExceptions(task, tasks, schemas, sites);
    return sites;
  }, [task, tasks, schemas]);
  const observed = useMemo(() => {
    const counts = new Map<string, number>();
    for (const entry of logs) {
      const type = entry.fault?.type;
      if (type && entry.taskId === task.id && task.activities.some(item => item.id === entry.fault?.activityId)) {
        counts.set(type, (counts.get(type) ?? 0) + 1);
      }
    }
    return counts;
  }, [logs, task]);
  const visible = options.filter(type => [type, ...evidence.get(type) ?? []].join(' ').toLowerCase().includes(query.trim().toLowerCase()))
    .sort((a,b) => (observed.get(b) ?? 0) - (observed.get(a) ?? 0));
  const available = visible.filter(type => !handled.has(type));
  const toggle = (value: string) => setSelected(current => current.includes(value) ? current.filter(item => item !== value) : [...current, value]);
  return <ModalLayer className="modal-backdrop">
    <div className="runtime-modal catch-ai-dialog" role="dialog" aria-modal="true" aria-labelledby="build-catch-title"
      onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
      <header><span><ShieldAlert/><b id="build-catch-title">Build Catch · Select exceptions</b></span><button aria-label="Close Build Catch" onClick={onClose}>×</button></header>
      <main>
        <p>Current task fault logs rank first, followed by activity type, retry settings and affected activities. Select types to add Catch → Throw routes.</p>
        <input type="search" aria-label="Find exception or activity" placeholder="Find exception, activity or task" value={query} onChange={event => setQuery(event.target.value)}/>
        <div className="catch-ai-modal-list">{visible.map(value => {
          const sites = Array.from(evidence.get(value) ?? []);
          return <label key={value} className={selected.includes(value) ? 'selected' : ''} title={sites.join('\n')}>
            <input type="checkbox" disabled={handled.has(value)} checked={handled.has(value) || selected.includes(value)} onChange={() => toggle(value)}/>
            <ShieldAlert/><span><b>{value}</b>{observed.has(value) && <small>{observed.get(value)} matching log entries</small>}<small>{handled.has(value) ? 'Already handled' :
              value === GENERAL_FAULT ? 'Any other fault · adds a Catch All that rethrows it' :
              sites.length ? sites.slice(0, 2).join(', ') + (sites.length > 2 ? ` +${sites.length - 2} more` : '') : 'General runtime fault'}</small></span>
          </label>;
        })}</div>
        {!visible.length && <p>No matching faults in this task or its called tasks.</p>}
      </main>
      <footer style={{flexWrap: 'wrap'}}>
        <button disabled={!available.length} onClick={() => setSelected(available.slice(0, 3))}>Top 3</button>
        <button onClick={() => setSelected(available)}>Select all</button>
        <button onClick={() => setSelected([])}>Clear</button>
        <button onClick={onClose}>Cancel</button>
        <button className="primary" disabled={!selected.length} onClick={() => onApply(selected)}><ShieldAlert/> Handle selected ({selected.length})</button>
      </footer>
    </div>
  </ModalLayer>;
}
/**
 * Generated designs can be several megabytes of JSON (test suites, schemas). Serialize
 * only while the section is open, once per value, instead of on every dialog render.
 */
function LazyJsonDetails({ summary, value }: { summary: string; value: unknown }) {
  const [open, setOpen] = useState(false);
  const text = useMemo(() => open ? JSON.stringify(value, null, 2) : "", [open, value]);
  return <details open={open} onToggle={event => setOpen(event.currentTarget.open)}>
    <summary>{summary}</summary>{open && <pre>{text}</pre>}
  </details>;
}
type AISampleOutput = { format: string; output: string; truncated: boolean };
const aiRuleOutcomeLabels = { accepted: "Accepted", filtered: "Filtered", "validation-failed": "Validation failed" } as const;
type AIRuleOutcome = keyof typeof aiRuleOutcomeLabels;
type AISampleResult = ({ status: "passed"; expectedMatched?: boolean } & AISampleOutput) |
  { status: "passed"; outcome: AIRuleOutcome; reason?: string } |
  { status: "failed"; message: string; actual?: AISampleOutput; outcome?: AIRuleOutcome; reason?: string };

type AIProposal = {
  databaseBindings?: string[];
  selectedDatabase?: string;
  verification?: {status: string; passed: number; attempted: number; total: number; issues: string[]; adjustments: string[]};
  usage?: {model: string; requests: number; inputTokens: number; outputTokens: number};
  scope: "task" | "project";
  provider: string;
  summary: string;
  assetFindings?: string[];
  deliveryChecks?: string[];
  planningDecisions?: string[];
  /** Instructions of the requirement the draft does not cover, and how to finish each one. */
  unbuilt?: { text: string; action: string }[];
  sampleVerification?: AISampleResult;
  sampleResults?: (AISampleResult & { name: string })[];
  profileSampleResults?: (AISampleResult & {name:string})[];
  automaticSampleResult?: AISampleResult & { name: string };
  inferredRules?: { stage: string; condition: string; description: string; location: string }[];
  generatedRuleTests?: (AISampleResult & { name: string; expectedOutcome: AIRuleOutcome; fixture: string })[];
  mappingReview?: {origin: string; source: string; target: string; rule: string}[];
  ruleCoverageGaps?: { outcome: AIRuleOutcome; message: string }[];
  /** Field names written in the rules, the source field each one reads, and the fields to choose from. */
  ruleFields?: AIRuleField[];
  sourceFields?: string[];
  activityReview?: {
    total: number; draftable: number; contextual: number; manual: number;
    setup: { task: string; activity: string; fields: string[] }[];
  };
  project: Partial<Project> & { tasks: Task[] };
};

type AIProjectDraft = {
  scope: "task" | "append" | "project";
  project: Project;
  tasks: Task[];
  issues: ValidationIssue[];
};

function MappingReview({rows}: {rows: NonNullable<AIProposal['mappingReview']>}) {
  const [query, setQuery] = useState("");
  const [limit, setLimit] = useState(30);
  const filter = query.trim().toLowerCase();
  const matches = rows.filter(row => Object.values(row).some(value => value.toLowerCase().includes(filter)));
  return <details>
    <summary>Mapping review · {rows.length} rules</summary>
    <input type="search" value={query} aria-label="Search generated mappings" placeholder="Find a field, formula or workbook row"
      onChange={event => {setQuery(event.target.value); setLimit(30);}}/>
    <p>{matches.length} matching rules</p>
    <ol style={{overflowWrap: 'anywhere'}}>
      {matches.slice(0, limit).map(row => <li key={row.target}>
        <b>{row.source} → {row.target}</b><p>{row.rule}</p><small>{row.origin}</small>
      </li>)}
    </ol>
    {limit < matches.length && <button type="button" onClick={() => setLimit(limit + 30)}>Show more rules</button>}
  </details>;
}

function prepareAiDraft(current: Project, task: Task, proposal: AIProposal, mode: AIProjectDraft["scope"], destination: string): AIProjectDraft {
  const generated = proposal.project;
  validateAiDraftIds(generated);
  const scoped = mode === "task", replacingProject = mode === "project";
  const routerReplacement = scoped && proposal.scope === "project" && generated.tasks[0]?.name === "Router";
  if ((!routerReplacement && proposal.scope !== (scoped ? "task" : "project")) || !generated.tasks.length ||
      (scoped && !routerReplacement && generated.tasks.length !== 1)) {
    throw new Error("AI Build returned an invalid number of tasks for this scope.");
  }
  const resourceIds = new Map<string, string>();
  const schemaIds = new Map<string, string>();
  const workspaceNames = new Map<string, Set<string>>();
  if (mode === "append" || routerReplacement) for (const item of [...current.tasks, ...current.resources, ...current.schemas]) {
    const key = studioNameKey(packagePath(item.package_path));
    if (!workspaceNames.has(key)) workspaceNames.set(key, new Set());
    workspaceNames.get(key)!.add(studioNameKey(item.name));
  }
  const mergeAssets = <T extends Resource | SchemaDoc>(saved: T[], added: T[], aliases: Map<string, string>, schemaNames = false): T[] => {
    const ids = new Set(saved.map(item => item.id.toLowerCase()));
    const namesByPackage = mode === "append" || routerReplacement ? workspaceNames : new Map<string, Set<string>>();
    const packageKey = (item: T) => mode === "append" || routerReplacement ? studioNameKey(packagePath(item.package_path)) : packagePath(item.package_path);
    for (const item of [...saved, ...added]) {
      const key = packageKey(item);
      if (!namesByPackage.has(key)) namesByPackage.set(key, new Set());
    }
    for (const item of saved) namesByPackage.get(packageKey(item))?.add(studioNameKey(item.name));
    return added.map(item => {
      const id = ids.has(item.id.toLowerCase()) ? uniqueActivityName(`ai-${item.id}`, ids) : item.id;
      aliases.set(item.id, id);
      ids.add(id.toLowerCase());
      const names = namesByPackage.get(packageKey(item))!;
      const base = studioObjectName(item.name) || (schemaNames ? "Generated-Schema" : "Generated-Connection");
      const extension = schemaNames ? base.match(/\.[^./]+$/)?.[0] || "" : "";
      const stem = extension ? base.slice(0, -extension.length) : base;
      let name = base;
      for (let suffix = 2; names.has(studioNameKey(name)); suffix++) name = `${stem}-${suffix}${extension}`;
      names.add(studioNameKey(name));
      return { ...item, id, name };
    });
  };
  const savedResources = replacingProject ? current.resources.filter(item => item.library_origin) : current.resources;
  const savedSchemas = replacingProject ? current.schemas.filter(item => item.library_origin) : current.schemas;
  const savedTasks = replacingProject ? current.tasks.filter(item => item.library_origin) : current.tasks;
  const bindings = new Set(proposal.selectedDatabase ? proposal.databaseBindings : []);
  const resources = mergeAssets(savedResources, (generated.resources || []).filter(item => !bindings.has(item.id)), resourceIds);
  if (proposal.selectedDatabase) {
    if (!savedResources.some(r => r.id === proposal.selectedDatabase && r.type === "jdbc") || !bindings.size)
      throw new Error("Select an existing JDBC connection and generate the design again.");
    bindings.forEach(id => resourceIds.set(id, proposal.selectedDatabase!));
  }
  const schemaCandidates = reuseAiDraftSchemas(savedSchemas, generated.schemas || [], schemaIds);
  const schemas = mergeAssets(savedSchemas, schemaCandidates, schemaIds, true);
  const rebind = (value: any) => rebindAiAssets(value, resourceIds, schemaIds);
  for (const resource of resources) resource.config = rebind(resource.config);
  const generatedTasks = generated.tasks.map((item, index) => ({
    ...item,
    ...(scoped && index === 0 ? { id: routerReplacement ? item.id : task.id, name: task.name, package_path: task.package_path,
      input_schema: Object.keys(item.input_schema || {}).length ? item.input_schema : task.input_schema,
      output_schema: Object.keys(item.output_schema || {}).length ? item.output_schema : task.output_schema } : {}),
    ...(item.task_variables && { task_variables: rebind(item.task_variables) }),
    activities: item.activities.map(activity => {
      const config = rebind(activity.config);
      if ((activity.type === "start" || activity.type === "end") && activity.config.inputMappings)
        config.inputMappings = activity.config.inputMappings;
      return { ...activity, config };
    }),
    groups: item.groups?.map(group => ({ ...group, config: rebind(group.config) })),
  }));
  if (replacingProject && generatedTasks.some(item => savedTasks.some(saved => saved.id.toLowerCase() === item.id.toLowerCase()))) {
    throw new Error("A generated task identifier conflicts with an installed integration library.");
  }
  const added = routerReplacement ? appendAiDraftTasks({
    tasks: savedTasks.filter(item => item.id !== task.id), resources: [...savedResources, ...resources], schemas: [...savedSchemas, ...schemas],
  }, generatedTasks, task.package_path || "Default", task) : mode === "append" ? appendAiDraftTasks({
    tasks: savedTasks, resources: [...savedResources, ...resources], schemas: [...savedSchemas, ...schemas],
  }, generatedTasks, destination) : generatedTasks;
  if (routerReplacement) {
    if (added[0].id !== task.id) throw new Error("An existing task conflicts with the Router identity. Choose Add Tasks instead.");
    added[0].name = task.name;
  }
  const shared_variables = [...(current.shared_variables || [])];
  for (const variable of rebind(generated.shared_variables || []) as SharedVariable[]) {
    const prior = shared_variables.find(v => v.id === variable.id || (v.scope === variable.scope && v.name === variable.name));
    if (!prior) shared_variables.push(variable);
    else if (prior.id !== variable.id || prior.name !== variable.name || prior.scope !== variable.scope ||
      (prior.data_type || "any") !== (variable.data_type || "any") || prior.schema_id) {
      throw new Error(`Resolve the conflicting shared variable ${variable.name} before applying this design.`);
    }
  }
  const nextTasks = normalizeProject({ ...current, shared_variables, tasks: added, active_task_id: added[0].id }).tasks;
  const properties = Object.fromEntries(Object.entries(current.properties).map(([env, existing]) => {
    const rows = [...existing];
    for (const row of generated.properties?.[env] ?? generated.properties?.local ?? []) {
      if (!row.key.startsWith("publication.retry") && !row.key.startsWith("integration.")) continue;
      const previous = existing.find(item => item.key === row.key);
      if (previous && row.key.startsWith("integration.") && row.value === "" && previous.data_type === row.data_type) continue;
      if (previous && (previous.value !== row.value || previous.data_type !== row.data_type)) {
        throw new Error(`Review the existing ${row.key} property in ${env} before applying different defaults.`);
      }
      if (!previous) rows.push(row);
    }
    return [env, rows];
  }));
  const owns = (obj: object, key: string) => Object.prototype.hasOwnProperty.call(obj, key);
  const tables = {...current.lookup_tables};
  for (const [name, layers] of Object.entries(generated.lookup_tables ?? {})) {
    const existing = owns(tables, name) ? tables[name] : undefined;
    if (existing) {
      const same = Object.keys(existing).length === Object.keys(layers).length &&
        Object.entries(layers).every(([env, rows]) => owns(existing, env) &&
          Object.keys(existing[env]).length === Object.keys(rows).length &&
          Object.entries(rows).every(([key, value]) => owns(existing[env], key) && existing[env][key] === value));
      if (!same) throw new Error(`Lookup table ${name} already exists with different entries. Reconcile it in Resources or rename the workbook table and its references.`);
    }
    Object.defineProperty(tables, name, {value:layers, enumerable:true, configurable:true, writable:true});
  }
  const candidate: Project = {
    ...current,
    ...(generated.lookup_tables && {lookup_tables:tables}),
    shared_variables,
    properties,
    ...(replacingProject ? {
      name: activityReferenceName(generated.name || current.name),
      description: generated.description ?? current.description,
      packaging: { ...current.packaging, ...generated.packaging },
    } : {}),
    process: undefined,
    active_task_id: nextTasks[0].id,
    ...(generated.test_suites && {test_suites: mergeAiSuites(current, generated, nextTasks)}),
    tasks: scoped ? [...savedTasks.map(item => item.id === task.id ? nextTasks[0] : item), ...nextTasks.slice(1)] :
      mode === "append" ? [...savedTasks, ...nextTasks] : [...nextTasks, ...savedTasks],
    resources: [...savedResources, ...resources],
    schemas: [...savedSchemas, ...schemas],
  };
  const taskIds = new Set(nextTasks.map(item => item.id));
  const resourceTargets = new Set(resources.map(item => item.id));
  const schemaTargets = new Set(schemas.map(item => item.id));
  const issues = scoped && !routerReplacement ? validateTaskDefinition(candidate, nextTasks[0]) : validateProjectDefinition(candidate).filter(issue =>
    replacingProject || (issue.taskId && taskIds.has(issue.taskId)) ||
    (issue.target?.kind === "resource" && resourceTargets.has(issue.target.id)) ||
    (issue.target?.kind === "schema" && schemaTargets.has(issue.target.id)));
  return { scope: mode, project: candidate, tasks: nextTasks, issues };
}

type AIDesignFileOptions = { roots?: { id: string; label: string }[]; worksheets?: string[]; ruleSheets?: string[]; sample?: boolean; error?: string };

function readAIDesignFiles(files: File[]) {
  return Promise.all(files.map(file => new Promise<{ name: string; content: string }>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve({ name: file.name, content: String(reader.result).split(",", 2)[1] });
    reader.onerror = () => reject(new Error(`Could not read ${file.name}.`));
    reader.readAsDataURL(file);
  })));
}

function HomeProjectBuildDialog({ onClose, onJiraApply, onCreate, onDownload }: {
  onClose: () => void;
  onJiraApply: (change: JiraStoryChange) => void;
  onCreate: (project: Project, source: string) => void;
  onDownload: (blob: Blob, filename: string) => void;
}) {
  const [activeTab, setActiveTab] = useState<"ai" | "jira">("ai");
  const tabs = [
    { id: "ai", label: "AI Build", Icon: WandSparkles },
    { id: "jira", label: "Jira", Icon: Ticket },
  ] as const;
  return <ModalLayer>
    <div className="runtime-modal home-project-build" role="dialog" aria-modal="true" aria-labelledby="home-build-title"
      onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
      <header>
        <b id="home-build-title">Build integration project</b>
        <button type="button" aria-label="Close project builder" onClick={onClose}>×</button>
      </header>
      <div className="home-build-tabs" role="tablist" aria-label="Build workflow" onKeyDown={event => {
        const next = event.key === "Home" ? "ai" : event.key === "End" ? "jira" :
          event.key === "ArrowLeft" || event.key === "ArrowRight" ? (activeTab === "ai" ? "jira" : "ai") : null;
        if (!next) return;
        event.preventDefault();
        setActiveTab(next);
        event.currentTarget.querySelector<HTMLButtonElement>(`#home-build-tab-${next}`)?.focus();
      }}>
        {tabs.map(({ id, label, Icon }) => <button key={id} type="button" role="tab" id={`home-build-tab-${id}`}
          aria-selected={activeTab === id} aria-controls={`home-build-panel-${id}`}
          tabIndex={activeTab === id ? 0 : -1} onClick={() => setActiveTab(id)}><Icon aria-hidden="true"/>{label}</button>)}
      </div>
      <div className="home-build-panel" role="tabpanel" id="home-build-panel-ai" aria-labelledby="home-build-tab-ai" hidden={activeTab !== "ai"}>
        <NewAIProjectBuilder onClose={onClose} onCreate={onCreate}/>
      </div>
      <div className="home-build-panel" role="tabpanel" id="home-build-panel-jira" aria-labelledby="home-build-tab-jira" hidden={activeTab !== "jira"}>
        <JiraStoryDialog embedded onClose={onClose} onApply={onJiraApply} onDownload={onDownload}
          renderProjectBuilder={(seed, back) => <NewAIProjectBuilder seed={seed} onClose={back}
            onCreate={draft => onJiraApply({scope: "project", draft})}/>}/>
      </div>
    </div>
  </ModalLayer>;
}

function NewAIProjectBuilder({ seed, onClose, onCreate }: {
  seed?: JiraProjectSeed;
  onClose: () => void;
  onCreate: (project: Project, source: string) => void;
}) {
  const [baseline] = useState<Project>(() => ({ ...initial, resources: [] }));
  return <AIBuilderDialog currentTask={baseline.tasks[0]} project={baseline} packages={[]} onClose={onClose}
    jiraSeed={seed} prepare={(proposal, mode, destination) => prepareAiDraft(baseline, baseline.tasks[0], proposal, mode, destination)}
    onApply={draft => onCreate(draft.project, "AI Build")}
    createTemplate={seed ? undefined : (project, name) => onCreate({ ...project, name }, "the MINA template")}/>;
}

function PublicationBuilder({busy, text, update}: {busy: boolean; text: string; update: (value: string) => void}) {
  const [broker, setBroker] = useState("Kafka topic");
  const [address, setAddress] = useState("");
  const [key, setKey] = useState("");
  const [days, setDays] = useState("7");
  const [store, setStore] = useState("SQLite");
  const directive = `Prevent duplicates by ${key.trim()} for ${days} days using ${store}.`;
  const protectedText = [text.trimEnd(), directive].filter(Boolean).join("\n");
  const validPolicy = /^[A-Za-z_][\w-]*(?:\.[A-Za-z_][\w-]*)*$/.test(key.trim()) &&
    /^[1-9]\d{0,2}$/.test(days) && Number(days) <= 365;
  const name = address.trim();
  const next = [text.trimEnd(), `Send to ${broker} ${name}.`].filter(Boolean).join("\n");
  const invalid = !/^[\w-]+(?:\.[\w-]+)*$/.test(name);
  return <><details>
    <summary>Send to multiple queues or topics</summary>
    <p>Add destinations in delivery order or include a <b>Destinations</b> sheet in the selected workbook. Put the destination type shown below in <b>Transport</b> and its name in <b>Destination</b>. If you specify both lists, their order must match.</p>
    <label>Destination type
      <select disabled={busy} value={broker} onChange={e => setBroker(e.target.value)}>
        {["Kafka topic", "GCP Pub/Sub topic", "EMS queue", "EMS topic", "JMS queue", "RabbitMQ queue"].map(option =>
          <option key={option}>{option}</option>)}
      </select>
    </label>
    <label>Queue or topic name
      <input disabled={busy} value={address} placeholder="orders.audit" onChange={e => setAddress(e.target.value)}/>
    </label>
    {name && invalid && <p role="alert">Use letters, numbers, underscores or hyphens, with dots between segments.</p>}
    {next.length > 20000 && <p role="alert">Shorten the requirement before adding another destination.</p>}
    <button type="button" disabled={busy || invalid || next.length > 20000} onClick={() => {
      update(next); setAddress("");
    }}>Add to requirement</button>
    <button type="button" disabled={busy || !!text.trim()} onClick={() => update(
      "Receive JSON from Kafka topic orders.in. Parse JSON.\nSend to Kafka topic orders.out.\nSend to GCP Pub/Sub topic audit.\nSend to Kafka topic archive.\nRetry publication twice."
    )}>Use example in empty prompt</button>
    <p>A failed send stops later sends. To skip completed sends on redelivery, add duplicate prevention below.</p>
  </details>
  <details>
    <summary>Prevent duplicates and resume delivery</summary>
    <p>Use a stable ID from the parsed request. Choose a different ID for each legitimate event. All ordered queue or topic sends share one progress record.</p>
    <label>Request field<input disabled={busy} placeholder="order.id" value={key} onChange={e => setKey(e.target.value)}/></label>
    <label>Keep progress for 1–365 days<input disabled={busy} type="number" min={1} max={365} value={days} onChange={e => setDays(e.target.value)}/></label>
    <label>Progress storage<select disabled={busy} value={store} onChange={e => setStore(e.target.value)}>
      <option value="SQLite">SQLite · one machine</option>
      <option value="PostgreSQL">PostgreSQL · shared workers</option>
    </select></label>
    {store === "PostgreSQL" && <p>Set MINA_MESSAGE_STATE_POSTGRES_DSN on each worker before running.</p>}
    <button type="button" disabled={busy || !validPolicy || protectedText.length > 20000 || /\bprevent duplicates? by\b/i.test(text)}
      onClick={() => update(protectedText)}>Add recovery to requirement</button>
    <p>After adding the rule, edit it in the requirement. A broker may accept a message before progress is saved, so receivers should also check for duplicates.</p>
  </details></>;
}

function AIBuilderDialog({ currentTask, project, packages, onClose, prepare, onApply, createTemplate, jiraSeed, onReviewFlow }: {
  currentTask: Task;
  project: Project;
  packages: string[];
  onClose: () => void;
  prepare: (proposal: AIProposal, mode: AIProjectDraft["scope"], destination: string) => AIProjectDraft;
  onApply: (draft: AIProjectDraft) => void;
  createTemplate?: (project: Project, name: string) => void;
  jiraSeed?: JiraProjectSeed;
  onReviewFlow?: (requirement: string) => void;
}) {
  const newProject = !!createTemplate || !!jiraSeed;
  const [projectName, setProjectName] = useState(jiraSeed?.name ?? "");
  const [buildMethod, setBuildMethod] = useState<"requirement" | "template">("requirement");
  const [templateStarter, setTemplateStarter] = useState("");
  const templateMode = buildMethod === "template";
  const name = studioObjectName(projectName);
  const [requirement, setRequirement] = useState(jiraSeed?.story ?? "");
  const [history, setHistory] = useState(loadAiHistory);
  const [acceptPartial, setAcceptPartial] = useState(false);
  const [database, setDatabase] = useState("");
  const [scope, setScope] = useState<AIProjectDraft["scope"]>(newProject ? "project" : "append");
  const [destination, setDestination] = useState(packagePath(currentTask.package_path));
  const [generated, setPreview] = useState<{ proposal: AIProposal; draft: AIProjectDraft; base: Project; explained?: boolean; fromWorkbook?: boolean } | null>(null);
  const preview = generated?.base === project ? generated : null;
  const [status, setStatus] = useState<{ provider: string; model?: string;
    activities?: {label: string; kind: string; eligibility: string}[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [developer, setDeveloper] = useState(false);
  const [developerBusy, setDeveloperBusy] = useState(false);
  // Understanding-first build ("Explain my understanding") and the examples gallery, loaded on demand.
  const [explain, setExplain] = useState(false);
  const [gallery, setGallery] = useState(false);
  const [insights, setInsights] = useState(false);
  const [error, setError] = useState("");
  const [designFiles, setDesignFiles] = useState<File[]>([]);
  const [sourceSchema, setSourceSchema] = useState("");
  const [targetSchema, setTargetSchema] = useState("");
  const [sourceRoot, setSourceRoot] = useState("");
  const [targetRoot, setTargetRoot] = useState("");
  const [mappingWorkbooks, setMappingWorkbooks] = useState<string[]>([]);
  const [mappingWorksheets, setMappingWorksheets] = useState<Record<string, string>>({});
  const [inspectAttempt, setInspectAttempt] = useState(0);
  const [inspection, setInspection] = useState<{ files: File[]; projectId: string; assets: Record<string, AIDesignFileOptions>; error?: string }>();
  const [sampleFiles, setSampleFiles] = useState<File[]>([]);
  const [expectedFiles, setExpectedFiles] = useState(() => new Map<string, File>());
  const [expectedOutcomes, setExpectedOutcomes] = useState(() => new Map<string, AIRuleOutcome>());
  useEffect(() => {
    const request = new AbortController();
    fetch("/api/ai/status", { signal: request.signal }).then(response => {
      if (!response.ok) throw new Error("AI Build status is unavailable");
      return response.json();
    }).then(setStatus).catch(() => {
      if (!request.signal.aborted) setStatus({ provider: "unavailable" });
    });
    return () => request.abort();
  }, []);
  // Source fields chosen for rule field names; kept until the design files change.
  const ruleFields = useRef<Record<string, string>>({});
  const [fieldIssue, setFieldIssue] = useState<{ field: string; suggested: string[]; fields: string[]; message: string; fromWorkbook: boolean } | null>(null);
  const [panelBuild, setPanelBuild] = useState(0);
  useEffect(() => { ruleFields.current = {}; }, [designFiles, sourceSchema, sourceRoot]);
  const request = useRef<AbortController | null>(null);
  useEffect(() => () => request.current?.abort(), []);
  const isWorkbook = (file: File) => /\.xlsx$/i.test(file.name);
  const uploadedSchemas = designFiles.filter(file => !isWorkbook(file));
  const hasWorkbooks = designFiles.some(isWorkbook);
  const needsInspection = designFiles.length > 0;
  const fileOptions = inspection?.files === designFiles && inspection.projectId === project.id ? inspection : undefined;
  const contextProjectId = newProject ? undefined : project.id;
  useEffect(() => {
    if (!needsInspection) return;
    const controller = new AbortController();
    let timedOut = false;
    const timer = window.setTimeout(() => { timedOut = true; controller.abort(); }, 60_000);
    const inspect = async () => {
      try {
        const designAssets = await readAIDesignFiles(designFiles);
        if (controller.signal.aborted) return;
        const response = await fetch("/api/ai/design-assets/inspect", {
          method: "POST", headers: { "content-type": "application/json" }, signal: controller.signal,
          body: JSON.stringify({ project_id: contextProjectId, design_assets: designAssets }),
        });
        const result = await readJsonBody(response);
        if (!response.ok || !result) throw new Error(aiRequestError(response.status, result, "Could not inspect design files."));
        if (!controller.signal.aborted) setInspection({ files: designFiles, projectId: project.id, assets: result });
      } catch (failure) {
        if (timedOut || !controller.signal.aborted) setInspection({ files: designFiles, projectId: project.id, assets: {},
          error: timedOut ? "The MINA runtime did not answer within 60 seconds, so the schema roots could not be read. Try again, or restart Studio."
            : failure instanceof Error ? failure.message : "Could not inspect design files." });
      } finally {
        window.clearTimeout(timer);
      }
    };
    void inspect();
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [designFiles, needsInspection, project.id, contextProjectId, inspectAttempt]);
  const loadTemplate = async () => {
    if (!createTemplate || !name || !templateStarter || busy) return;
    const starter = routerStarterChoices.find(item => routerStarterKey(item) === templateStarter);
    if (!starter && templateStarter !== "as-is") return;
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError("");
    try {
      const response = await fetch(routerTemplateFile, { signal: controller.signal, cache: "no-store" });
      if (!response.ok) throw new Error("The installed MINA template could not be loaded.");
      const template: Project = await response.json();
      if (!Array.isArray(template.tasks) || !template.tasks.length) throw new Error("The installed MINA template contains no tasks.");
      if (!controller.signal.aborted) {
        createTemplate(starter ? configureRouterSample(template, starter, connectionDefaults) : template, name);
      }
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "The MINA template could not be opened.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };
  const designFileRoles = (fromWorkbook: boolean) => sourceSchema || hasWorkbooks ? {
    infer_workbook_contracts: fromWorkbook,
    source_schema: sourceSchema || undefined, target_schema: targetSchema || undefined,
    source_root: sourceRoot || undefined, target_root: targetRoot || undefined,
    mapping_workbooks: hasWorkbooks ? designFiles.filter(file => mappingWorkbooks.includes(file.name)).map(file => file.name) : undefined,
    mapping_worksheets: Object.fromEntries(Object.entries(mappingWorksheets)
      .filter(([name, sheet]) => sheet && mappingWorkbooks.includes(name))),
  } : undefined;
  const generate = async (fromWorkbook = false) => {
    if (newProject && !name) return;
    if (!sourceSchema && targetSchema) {
      setError("Select both the source schema and target schema in Design file roles.");
      return;
    }
    const controller = new AbortController();
    request.current = controller;
    setBusy(true);
    setError("");
    setFieldIssue(null);
    setPreview(null);
    try {
      const designAssets = await readAIDesignFiles(designFiles);
      const samples = await Promise.all(sampleFiles.map(async file => {
        const expected = expectedFiles.get(file.name);
        const outcome = expectedOutcomes.get(file.name);
        return { name: file.name, content: await readTextFile(file),
          expected_outcome: outcome, expected: !outcome && expected ?
            { format: /\.xml$/i.test(expected.name) ? "xml" : "json", content: await readTextFile(expected) } : undefined };
      }));
      let database_tables: Record<string, string[]> | undefined;
      if (database && scope === "append") {
        const resource = project.resources.find(r => r.id === database && r.type === "jdbc");
        if (!resource) throw new Error("Select an available JDBC connection.");
        const values = new Map(project.properties[project.active_environment]?.map(p => [p.key, p.value]));
        const config = Object.fromEntries(Object.entries(resource.config).map(([k,v]) => {
          const unset = propertyReferences(v, new Set(values.keys())).find(name => !values.has(name));
          if (unset) throw new Error("Missing environment property " + unset);
          return [k, fillProperties(v, values)];
        }));
        const meta = await fetch("/api/jdbc/metadata", {method:"POST", signal:controller.signal,
          headers:{"content-type":"application/json"}, body:JSON.stringify({resource:{...resource,config}})});
        if (!meta.ok) throw new Error("Schema discovery failed. Test the JDBC connection and check metadata permissions.");
        const {tables} = await meta.json();
        if (!tables?.length || tables.length > 2000) throw new Error("Select a schema with 1–2,000 visible tables and views.");
        const catalog = new Map<string,string[]>();
        for (const table of tables) {
          if (catalog.has(table.name)) throw new Error("Duplicate table names. Restrict the connection to one schema.");
          catalog.set(table.name,table.columns.map((c:{name:string})=>c.name));
        }
        database_tables = Object.fromEntries(catalog);
      }
      const inputs = { database_tables, scope: scope === "task" ? "task" : "project", project_id: contextProjectId, design_assets: designAssets,
          ...(!jiraSeed && {router_framework: true}),
          current_task: scope === "task" ? currentTask : undefined, samples,
          design_file_roles: designFileRoles(fromWorkbook), rule_fields: ruleFields.current,
          excluded_groups: TRANSPORT_PALETTE_GROUPS.filter(group => !groupInstalled(group, installedGroupNames)) };
      const response = await fetch(jiraSeed ? "/api/ai/jira/design" : "/api/ai/generate", {
        method: "POST", headers: { "content-type": "application/json" }, signal: controller.signal,
        body: JSON.stringify(jiraSeed ? { ...inputs, story: requirement.trim(), name, issue_key: jiraSeed.issueKey }
          : { ...inputs, requirement: requirement.trim() || (fromWorkbook ? "Transform the source document into the target document." : "") }),
      });
      const result = await readJsonBody(response);
      if (!response.ok && result?.ruleField) setFieldIssue({ ...result.ruleField, fromWorkbook });
      if (!response.ok || !result) throw new Error(aiRequestError(response.status, result, "AI Build could not generate a design."));
      if (!result.project?.tasks?.length) throw new Error(result.summary || "The requirements did not produce a design.");
      const output: AIProposal = newProject ? { ...result, project: { ...result.project, name } } : result;
      if (database_tables) output.selectedDatabase = database;
      const draft = prepare(output, scope, destination);
      if (newProject) draft.project.name = name;
      setPreview({ proposal: output, draft, base: project, fromWorkbook });
      setAcceptPartial(false);
      if (!jiraSeed) setHistory(rememberAiRequirement(requirement));
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : "AI Build could not generate a design.");
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  };
  const useRuleFields = (chosen: Record<string, string>) => {
    ruleFields.current = { ...ruleFields.current, ...chosen };
    if (preview?.explained) setPanelBuild(count => count + 1);
    else void generate(fieldIssue?.fromWorkbook ?? preview?.fromWorkbook ?? false);
  };
  // Cancel an in-flight generation without closing the dialog or losing the inputs.
  const stopGenerating = () => {
    request.current?.abort();
    request.current = null;
    setBusy(false);
    setError("Generation stopped. Your requirement and files are unchanged.");
  };
  const changeScope = (value: AIProjectDraft["scope"]) => {
    setScope(value);
    setPreview(null);
    setError("");
  };
  const addFiles = (input: HTMLInputElement, previous: File[], set: (value: File[]) => void, maxFiles: number, limit: number, limits: string) => {
    const incoming = [...(input.files || [])];
    input.value = "";
    if (!incoming.length) return;
    const all = [...previous, ...incoming];
    if (all.length > maxFiles || incoming.some(file => !file.size || file.size > limit)) {
      setError(limits);
      return;
    }
    if (new Set(all.map(file => file.name.toLowerCase())).size !== all.length) {
      setError("Use distinct filenames. Remove the previous file before replacing it.");
      return;
    }
    set(all);
    setPreview(null);
    setError("");
  };
  const removeFile = (files: File[], set: (value: File[]) => void, file: File) => {
    set(files.filter(item => item !== file));
    setPreview(null);
    setError("");
  };
  const setExpectedFile = (name: string, file?: File) => {
    if (file && (!/\.(json|xml)$/i.test(file.name) || !file.size || file.size > 256 * 1024)) {
      setError("Choose a nonempty expected JSON or XML file of at most 256 KiB.");
      return;
    }
    setExpectedFiles(previous => {
      const next = new Map(previous);
      if (file) next.set(name, file);
      else next.delete(name);
      return next;
    });
    setPreview(null);
    setError("");
  };
  const setExpectedOutcome = (name: string, outcome?: AIRuleOutcome) => {
    setExpectedOutcomes(previous => {
      const next = new Map(previous);
      if (outcome) next.set(name, outcome);
      else next.delete(name);
      return next;
    });
    setPreview(null);
    setError("");
  };
  const changeFileRole = (change: () => void) => {
    change();
    setPreview(null);
    setError("");
  };
  const removeDesignFile = (file: File) => {
    if (file.name === sourceSchema) { setSourceSchema(""); setSourceRoot(""); }
    if (file.name === targetSchema) { setTargetSchema(""); setTargetRoot(""); }
    setMappingWorkbooks(current => current.filter(name => name !== file.name));
    setMappingWorksheets(current => Object.fromEntries(Object.entries(current).filter(([name]) => name !== file.name)));
    removeFile(designFiles, setDesignFiles, file);
  };
  const issues = preview?.draft.issues ?? [];
  const legacyTest = preview?.proposal.sampleVerification;
  const automaticSample = preview?.proposal.automaticSampleResult;
  const sampleResults = [...(preview?.proposal.sampleResults ?? (legacyTest ? [{ name: "Sample input", ...legacyTest }] : [])),
    ...(preview?.proposal.profileSampleResults ?? []),
    ...(automaticSample ? [{ ...automaticSample, name: `${automaticSample.name} (source example)` }] : [])];
  const sampleFailures = sampleResults.filter(result => result.status === "failed").length;
  const generatedTests = preview?.proposal.generatedRuleTests ?? [];
  const coverageGaps = preview?.proposal.ruleCoverageGaps ?? [];
  const generatedFailures = generatedTests.some(result => result.status === "failed");
  const provider = preview?.proposal.provider ?? status?.provider;
  const partialVerification = preview?.proposal.verification?.status === "partial";
  const changes = useMemo(() => preview && !newProject ? aiDraftChanges(preview.base, preview.draft.project) : null, [preview, newProject]);
  const blockers = developer && !templateMode || busy || developerBusy ? [] : aiApplyBlockers({
    newProject, templateMode, hasName: !!name, hasTemplateStarter: !!templateStarter,
    requirementLength: requirement.trim().length, workbookOnly: !jiraSeed && hasWorkbooks && !uploadedSchemas.length,
    explaining: explain && !jiraSeed && scope !== "task", fieldIssue: !!error && fieldIssue?.message === error, hasPreview: !!preview, stale: !!generated && !preview,
    sampleFailures, ruleTestFailures: generatedTests.filter(result => result.status === "failed").length,
    partial: partialVerification, accepted: acceptPartial, openChecks: preview?.proposal.verification?.issues.length ?? 0 });
  const content = <div className={`runtime-modal ai-builder-dialog${templateMode ? " ai-builder-template" : ""}`}
    role={newProject ? undefined : "dialog"} aria-modal={newProject ? undefined : true} aria-labelledby={newProject ? undefined : "ai-builder-title"}>
      {!newProject && <header>
        <span><WandSparkles/><b id="ai-builder-title">AI Build</b></span>
        <button onClick={onClose} aria-label="Close AI builder">×</button>
      </header>}
      <main>
        <section className="ai-requirement">
          {newProject && <div className="home-build-fields">
            <label data-ai-step="name">Project name
              <input required value={projectName} disabled={busy} maxLength={160} placeholder="Order-Integration"
                onChange={event => { setProjectName(event.target.value); setPreview(null); setError(""); }}/>
            </label>
            {createTemplate && <label>Create project from
              <select value={buildMethod} disabled={busy} onChange={event => {
                setBuildMethod(event.target.value as typeof buildMethod);
                setTemplateStarter("");
                setError("");
              }}>
                <option value="requirement">Integration requirements</option>
                <option value="template">MINA template</option>
              </select>
            </label>}
          </div>}
          {templateMode ? <div className="home-build-template">
            <h3>Router–Main Integration Template</h3>
            <p>Router parses JSON, calls Main, and confirms when a delivery handle is available. Main runs Filters, Validation, Enrichment, Transformation, and Publication.</p>
            <label data-ai-step="starter">Router starter
              <select required value={templateStarter} disabled={busy} onChange={event => {setTemplateStarter(event.target.value); setError("");}}>
                <option value="" disabled>Choose a task starter</option>
                {routerStarterChoices.map(starter => <option key={routerStarterKey(starter)} value={routerStarterKey(starter)}>{starter.label}</option>)}
                <option value="as-is">Import as is (callable Subtask)</option>
              </select>
            </label>
            {error && <p className="ai-builder-error" role="alert">{error}</p>}
          </div> : <>
          <div className="ai-scope">
            {!newProject && <><button type="button" disabled={busy} aria-pressed={scope === "append"} onClick={() => changeScope("append")}><Package/> Add Tasks</button>
            <button type="button" disabled={busy || !!designFiles.length || !!sampleFiles.length} aria-pressed={scope === "task"} onClick={() => changeScope("task")}><Activity/> Replace Task</button>
            <button type="button" disabled={busy} aria-pressed={scope === "project"} onClick={() => changeScope("project")}><Package/> Replace Project</button></>}
            {onReviewFlow && <button type="button" disabled={busy} onClick={() => onReviewFlow(requirement)}>Review or Extend Flow</button>}
            {!newProject && <button type="button" disabled={busy || developerBusy} onClick={() => setInsights(true)}
              title="Explain the project, trace acceptance criteria, analyse change impact, estimate volume, fix a failed run or export a design document">
              Project insights</button>}
            {!jiraSeed && <button type="button" className="ai-developer-toggle" disabled={busy || developerBusy} aria-pressed={developer}
              onClick={() => { setDeveloper(!developer); setPreview(null); setError(""); }}>
              <WandSparkles/> {newProject ? "Autonomous developer" : "Improve this project"}</button>}
            <small>{provider === "openai" ? ("Model-assisted" + (status?.model ? ` · ${status.model}` : "")) :
              provider === "local-blueprint" ? "Local blueprint · recognizes named activities and common flow patterns" :
              provider === "unavailable" ? "Builder status unavailable" : "Checking builder status…"}</small>
          </div>
          {scope === "append" && <label>Task package
            <select value={destination} disabled={busy} onChange={event => { setDestination(event.target.value); setPreview(null); }}>
              {[...new Set([destination, ...packages])].map(path => <option key={path}>{path}</option>)}
            </select>
          </label>}
          {!jiraSeed && history.length > 0 && <label className="ai-history">Recent requirements
            <select value="" disabled={busy || developerBusy} onChange={event => {
              const picked = history[Number(event.target.value)];
              if (picked) { setRequirement(picked); setPreview(null); setError(""); }
            }}>
              <option value="" disabled>Reuse a requirement you generated before…</option>
              {history.map((item, index) => <option key={index} value={index} title={item}>{historyLabel(item)}</option>)}
            </select>
          </label>}
          <label>Describe the integration requirement
            <textarea data-ai-step="requirement" autoFocus={!newProject} disabled={busy || developerBusy} maxLength={20000} value={requirement}
              onChange={event => { setRequirement(event.target.value); setPreview(null); setError(""); }}
              placeholder="Host POST /orders using a REST receiver, parse JSON, log, and send an HTTP response."/>
          </label>
          {!jiraSeed && scope !== "task" && <div className="ai-assist-actions">
            <button type="button" disabled={busy || developerBusy} aria-pressed={explain}
              onClick={() => { setExplain(!explain); setDeveloper(false); setPreview(null); setError(""); }}>Explain my understanding</button>
            <button type="button" disabled={busy || developerBusy} onClick={() => setGallery(true)}>Requirement examples</button>
          </div>}
          {insights && <AIInsightsDialog project={project} projectId={contextProjectId} requirement={requirement}
            environment={project.active_environment} onClose={() => setInsights(false)}/>}
          {gallery && <AIRequirementGallery onClose={() => setGallery(false)} onUse={(text: string) => {
            setRequirement(text); setPreview(null); setError(""); setGallery(false);
          }}/>}
          <details>
            <summary>Plan variables, lookups and authenticated HTTPS calls</summary>
            <p>Describe each step on its own line. Use Main for task variables, job scope for values shared between tasks and application scope only for values shared across jobs.</p>
            <p>Supply credentials in environment properties after generation. OAuth uses the HTTP token cache. Never paste a client secret or token into the prompt.</p>
            <button type="button" disabled={busy || !!requirement.trim()} onClick={() => {
              setRequirement([
                "Receive JSON from Kafka topic orders.in. Parse JSON.",
                "Set task variable orderId from request.orderId.",
                "Set job shared variable trackingId from correlationId.",
                "Get job variable trackingId in Publication.",
                "FetchCustomer: GET https://customers.example.org/customers/{customerId}",
                "CheckInventory: SELECT qty FROM inventory WHERE sku = :sku",
                "Obtain an OAuth2 client credentials token from https://auth.example.org/token.",
                "POST https://orders.example.org/orders"
              ].join("\n")); setPreview(null); setError("");
            }}>Use example in empty prompt</button>
          </details>
          {scope === "append" && <label>Discover database schema
            <select disabled={busy} value={database} onChange={e=>{setDatabase(e.target.value);setPreview(null);setError("");}}>
              <option value="">Off · generate connections separately</option>
              {project.resources.filter(r=>r.type==="jdbc").map(r=><option key={r.id} value={r.id}>{r.package_path || "Default"} / {r.name}</option>)}
            </select>
            <small>When you generate, Studio reads table and column names and reuses this connection for named database steps. Use Find for lookups.</small>
          </label>}
          <details>
            <summary>Pass an intermediate document to a custom task</summary>
            <p>Describe a response with synthetic JSON. AI Build uses its structure to map a field or a repeating object into the next task. Check the generated Call Sub Task and Start inputs before running.</p>
            <button type="button" disabled={busy || !!requirement.trim()} onClick={() => {
              setRequirement([
                "Receive JSON from Kafka topic orders.in.",
                "Customer: GET https://integration.example.org/customers/{customerId}",
                'Customer returns JSON {"profile":{"id":12,"addresses":[{"zip":"12345"}]}}',
                "Notify: POST https://integration.example.org/notify",
                "Pass Customer.profile to Notify as input.",
                "POST https://integration.example.org/orders"
              ].join("\n"));
              setPreview(null); setError("");
            }}>Use intermediate document example</button>
            <small>Start with an empty prompt to use this example. Replace the sample endpoints. Publication keeps the transformed document.</small>
          </details>
          <details>
            <summary>Schedule dependent lookups and handle missing records</summary>
            <p>Let AI Build group independent reads. Only the specified HTTP status uses the sample fallback. Review the business value before running.</p>
            <button type="button" disabled={busy || !!requirement.trim()} onClick={() => {
              setRequirement("Receive JSON from Kafka topic orders.in.\nGetQuote: GET https://integration.example.org/quote/{enrichment.Inventory.qty}\nGetTax: GET https://integration.example.org/tax/{enrichment.Customer.state}\nCustomer: GET https://integration.example.org/customers/{customerId}\nInventory: GET https://integration.example.org/inventory/{sku}\nAutomatically parallelize independent lookups with concurrency 2.\nOn Customer HTTP 404 return JSON {\"state\":\"AZ\"}\nPOST https://integration.example.org/orders");
              setPreview(null); setError("");
            }}>Use automatic scheduling example</button>
          </details>
          <details>
            <summary>Run parallel lookups with custom login and recovery</summary>
            <p>Pass an earlier result into a URI or SQL parameter with <code>Use CheckInventory.rows.0.qty as GetQuote.quantity</code>. Review the generated order under Planning decisions.</p>
            <p>For alternate login responses add <code>Authentication script: fallback data.alternate | trim | remove-prefix Session</code> on a separate line.</p>
            <p>Use independent GET, HEAD or SELECT steps. Review the generated SQL and supply the login credentials in environment properties before running.</p>
            <button type="button" disabled={busy || !!requirement.trim()} onClick={() => {
              setRequirement("Receive JSON from Kafka topic orders.in.\nGetQuote: GET https://integration.example.org/quote/{quantity}/{request.customerId}\nUse checkInventory.rows.0.qty as GetQuote.quantity.\nFetchCustomer: GET https://integration.example.org/customers/{customerId}\nCheckInventory: Find inventory.sku, total of inventory.qty as qty, rank by inventory.sku as ranking from inventory join sites on inventory.siteId equals sites.id where inventory.sku equals request.sku and sites.region equals request.region order by qty descending limit 5\nRun FetchCustomer and CheckInventory in parallel.\nCustom authentication: POST https://integration.example.org/login with JSON fields user and password, token from data.session, expiry from data.ttl, send in X-Session for FetchCustomer.\nAutomatically recover transient read errors.\nReserveStock: POST https://integration.example.org/reserve/{enrichment.CheckInventory.rows.0.qty}\nNotify: POST https://integration.example.org/notify\nIf ${enrichment.CheckInventory.rows.0.qty} > 5 call ReserveStock otherwise call Notify.\nPOST https://integration.example.org/orders\nAuthentication script: fallback data.alternate | trim | remove-prefix Session");
              setPreview(null); setError("");
            }}>Use parallel lookup example</button>
          </details>
          <PublicationBuilder busy={busy} text={requirement} update={value => {
            setRequirement(value); setPreview(null); setError("");
          }}/>
          <details>
            <summary>Skip requests using a filter or Excel worksheet</summary>
            <p>Try <code>If orders.orderitem.qty=0 skip that request and end the flow.</code> A match on any item filters the entire request. Select the source JSON, XML or XSD. A target schema is optional for filters alone.</p>
            <p>In an Excel worksheet named <b>Filters</b>, enter one rule per row under <b>Condition</b>, with an optional <b>Message</b>.</p>
          </details>
          <details>
            <summary>Retry selected publication failures</summary>
            <p>Add <code>Use retry properties. Limit retry time to 20 seconds.</code> to configure environment defaults and a retry deadline. Choose <code>On error log and rethrow.</code> or <code>On error log and return a fallback.</code> for a custom Router handler.</p>
            <p>Try adding this sentence to your requirement. <code>Retry publication 3 times every 15 seconds only on timeouts, 429 and 503 with exponential backoff.</code></p>
            <p>Open AI Retry checks in MYPYUnit to test recovery and excluded faults with simulated delays. Check that the destination can handle duplicates before deployment.</p>
          </details>
          <details>
            <summary>Translate codes with Excel lookup sheets</summary>
            <p>Add a worksheet named <b>Lookup Countries</b> with Key and Value headers. Format keys as text. Enter the following rules as plain text in the mapping worksheet.</p>
            <p><code>{'LOOKUP(UPPER(TRIM(${country})), "Countries", "Unknown")'}</code> uses a fallback. Omit the fallback to flag unknown codes.</p>
            <p><code>{'IF(AND(${active}, ${amount} >= 100), "Priority", "Standard")'}</code> combines multiple conditions. OR and NOT also work.</p>
            <p>For several outcomes, use <code>{'IFS(${qty} >= 10, "Bulk", ${qty} >= 5, "Medium", TRUE, "Small")'}</code> or <code>{'SWITCH(${code}, "A", "West", "B", "East", "Other")'}</code>. Enter the rule as plain text without a leading equals sign.</p>
          </details>
          {!jiraSeed && <details>
            <summary>Send individual records or batches</summary>
            <p>Try “Receive JSON from Kafka topic orders.in. Publish each item in orders in batches of 25 to GCP Pub/Sub topic orders.out.” Omit the batch phrase for one send per item.</p>
            <p>For mapped messages, use the target array path. You can also put Collection and Batch Size in a Delivery Plan worksheet with one data row. Combine it with Destinations to send each batch to every listed queue or topic before starting the next batch.</p>
            <button type="button" disabled={busy || !!requirement.trim()} onClick={() => {
              setRequirement("Receive JSON from Kafka topic orders.in. Publish each item in orders in batches of 25 to GCP Pub/Sub topic orders.out.");
              setPreview(null); setError("");
            }}>Use example in empty prompt</button>
          </details>}
          {status?.activities && <label>Insert activity from palette
            <select value="" disabled={busy} onChange={event => {
              const phrase = event.target.value;
              if (!phrase) return;
              setRequirement(current => [current.trim(), `Use ${phrase}.`].filter(Boolean).join("\n"));
              setPreview(null);
            }}>
              <option value="">Choose from {status.activities.length} activities…</option>
              {[...status.activities].sort((a,b) => a.label.localeCompare(b.label)).map(item => {
                const automatic = ["start", "end", "call_task"].includes(item.kind);
                return <option key={item.label} value={item.label} disabled={automatic || item.eligibility === "manual"}>
                  {item.label} · {automatic ? "added by Router" : item.eligibility === "manual" ? "configure in Studio" : item.eligibility}
                </option>;
              })}
            </select>
          </label>}
          <small>Describe rules in plain English, such as “Skip orders when status is CANCELLED” or “Amount must be positive”.</small>
          {!jiraSeed && <details>
            <summary>Build a flow from one Excel workbook</summary>
            <p>Download the example, attach it under Add design files and select Build from workbook. Leave the prompt blank for a reusable subtask or describe the source and destination.</p>
            <a href="/samples/ai-build-orders.xlsx" download>Download order mapping and filters</a>
          </details>}
          <details>
            <summary>Reconcile a batch before publication</summary>
            <p>Attach a source schema and say “Reconcile batch totals” to infer the fields. Or use explicit paths as shown below. A mismatch stops publication.</p>
            <pre>{"Check the count of lines against lineCount.\nValidate that the sum of lines.amount matches total within 0.01."}</pre>
            <button type="button" disabled={busy} onClick={() => {
              setRequirement(current => [current.trim(), "Check the count of lines against lineCount.", "Validate that the sum of lines.amount matches total within 0.01."].filter(Boolean).join("\n"));
              setPreview(null); setError("");
            }}>Append example checks</button>
          </details>
          <details>
            <summary>Translate codes with reusable lookup tables</summary>
            <p>Attach source and target files with the fields below, then add these lines to your instructions. Replace the paths and values to match your data.</p>
            <pre>{'Lookup table Codes: {"A":"Active","I":"Inactive"}\nLookup table Codes for qa: {"A":"Test"}\nMap field status to label using look up in Codes, otherwise return "Unknown"'}</pre>
            <small>Or attach a Lookup Codes worksheet with Key, Value and optional Environment columns. AI Build adds referenced tables under Resources and tests the source example for each supplied profile.</small>
          </details>
          <label>Add design files
            <small>Attach a source JSON, XML or XSD file to show parsed fields in subtasks. Add a target schema and workbook for field mappings.</small>
            <input type="file" multiple accept=".xsd,.xml,.json,.schema,.xlsx" disabled={busy} onChange={event => {
              addFiles(event.currentTarget, designFiles, files => {
                setDesignFiles(files);
                const addedWorkbooks = files.slice(designFiles.length).filter(isWorkbook);
                setMappingWorkbooks(current => [...current, ...addedWorkbooks.map(file => file.name)]);
                if (scope === "task") setScope("append");
              }, 12, 2 * 1024 * 1024, "Select up to 12 nonempty design files, each at most 2 MiB.");
            }}/>
          </label>
          {!!designFiles.length && <fieldset className="ai-design-file-roles">
            <legend>Design file roles</legend>
            {needsInspection && !fileOptions && <small role="status">Reading sample structures, schema roots and workbook worksheets…</small>}
            {fileOptions?.error && <><p className="ai-builder-error" role="alert">{fileOptions.error}</p>
              <button type="button" disabled={busy} onClick={() => { setInspection(undefined); setInspectAttempt(count => count + 1); }}>Try again</button></>}
            {!!uploadedSchemas.length && <div className="ai-schema-roles">
              {[
                { role: "Source", schema: sourceSchema, root: sourceRoot, setSchema: setSourceSchema, setRoot: setSourceRoot },
                { role: "Target", schema: targetSchema, root: targetRoot, setSchema: setTargetSchema, setRoot: setTargetRoot },
              ].map(({ role, schema, root, setSchema, setRoot }) => {
                const options = fileOptions?.assets[schema];
                return <div key={role}>
                  <label>{role} schema
                    <select value={schema} disabled={busy} onChange={event => changeFileRole(() => {
                      setSchema(event.target.value);
                      setRoot("");
                    })}>
                      <option value="">Infer from requirement or upload order</option>
                      {uploadedSchemas.map(file => <option key={file.name}>{file.name}</option>)}
                    </select>
                  </label>
                  {/\.(xsd|xml)$/i.test(schema) && <label>{role} {/\.xml$/i.test(schema) ? "XML" : "XSD"} root
                    <select value={root} disabled={busy || !options?.roots?.length}
                      onChange={event => changeFileRole(() => setRoot(event.target.value))}>
                      <option value="">{fileOptions ? "Infer from requirement or single root" : "Reading root elements…"}</option>
                      {options?.roots?.map(item => <option key={item.id} value={item.id}>{item.label}</option>)}
                    </select>
                    {options?.roots?.length === 0 && <small>No global root elements found.</small>}
                  </label>}
                  {options?.sample && <small>Contract inferred from this sample.</small>}
                  {options?.error && <small role="alert">{options.error}</small>}
                </div>;
              })}
            </div>}
            {hasWorkbooks && <small>Check the mapping workbooks to include.</small>}
            <ul className="ai-file-list">
              {designFiles.map(file => <li key={file.name}>
                {isWorkbook(file) ? <div className="ai-workbook-options">
                  <label className="ai-workbook-choice">
                    <input type="checkbox" aria-label={`Use ${file.name} as a mapping workbook`}
                      checked={mappingWorkbooks.includes(file.name)} disabled={busy}
                      onChange={event => changeFileRole(() => {
                        const checked = event.target.checked;
                        setMappingWorkbooks(current => checked ? [...current, file.name] : current.filter(name => name !== file.name));
                      })}/>
                    <span>{file.name}</span>
                  </label>
                  {mappingWorkbooks.includes(file.name) && <>
                    {!!fileOptions?.assets[file.name]?.worksheets?.length && <label>Mapping worksheet
                      <select aria-label={`Mapping worksheet for ${file.name}`} value={mappingWorksheets[file.name] || ""} disabled={busy}
                        onChange={event => changeFileRole(() => {
                          const sheet = event.target.value;
                          setMappingWorksheets(current => ({ ...current, [file.name]: sheet }));
                        })}>
                        <option value="">Use requirement or first mapping sheet</option>
                        {fileOptions.assets[file.name].worksheets?.map(sheet => <option key={sheet}>{sheet}</option>)}
                      </select>
                    </label>}
                    {fileOptions?.assets[file.name]?.ruleSheets?.length ? <small>Rule sheets · {fileOptions.assets[file.name].ruleSheets?.join(", ")}</small> :
                      fileOptions?.assets[file.name]?.worksheets?.length === 0 && <small>No mapping worksheets.</small>}
                    {fileOptions?.assets[file.name]?.error && <small role="alert">{fileOptions.assets[file.name].error}</small>}
                  </>}
                </div> : <span>{file.name}</span>}
                <button type="button" disabled={busy} aria-label={`Remove ${file.name}`} onClick={() => removeDesignFile(file)}>Remove</button>
              </li>)}
            </ul>
          </fieldset>}
          {scope !== "task" && <div className="ai-sample-input">
            <label data-ai-step="sample-files">Add samples for local mapping or rule tests (optional)
              <input type="file" multiple accept=".json,.xml,.txt" disabled={busy} onChange={event =>
                addFiles(event.currentTarget, sampleFiles, setSampleFiles, 5, 256 * 1024,
                  "Select up to five nonempty sample payloads, each at most 256 KiB.")}/>
            </label>
            {!!sampleFiles.length && <ul className="ai-file-list ai-sample-cases">
              {sampleFiles.map(file => <li key={file.name}>
                <div className="ai-sample-case-heading"><span>{file.name}</span>
                  <button type="button" disabled={busy} aria-label={`Remove ${file.name}`} onClick={() => {
                    setExpectedFile(file.name);
                    setExpectedOutcome(file.name);
                    removeFile(sampleFiles, setSampleFiles, file);
                  }}>Remove</button>
                </div>
                <label>Check {file.name}
                  <select disabled={busy} value={expectedOutcomes.get(file.name) || ""}
                    onChange={event => setExpectedOutcome(file.name, (event.target.value || undefined) as AIRuleOutcome | undefined)}>
                    <option value="">Mapping output</option>
                    {Object.entries(aiRuleOutcomeLabels).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
                  </select>
                </label>
                {expectedOutcomes.has(file.name) ? <small>Rules read a JSON fixture with a <code>request</code> field and optional <code>enrichment</code>.</small> : <>
                  <label>{`Expected output for ${file.name} (optional)`}
                    <input type="file" accept=".json,.xml" disabled={busy} onChange={event => {
                      const expected = event.currentTarget.files?.[0];
                      event.currentTarget.value = "";
                      if (expected) setExpectedFile(file.name, expected);
                    }}/>
                  </label>
                  {expectedFiles.has(file.name) && <div className="ai-sample-case-heading">
                    <span>{expectedFiles.get(file.name)?.name}</span>
                    <button type="button" disabled={busy} aria-label={`Clear expected output for ${file.name}`}
                      onClick={() => setExpectedFile(file.name)}>Clear expected output</button>
                  </div>}
                </>}
              </li>)}
            </ul>}
          </div>}
          {!jiraSeed && hasWorkbooks && !uploadedSchemas.length && <div data-ai-step="workbook">
            <button type="button" className="generate-workbook-design primary" disabled={busy || (newProject && !name) || !mappingWorkbooks.length ||
              (!!requirement.trim() && requirement.trim().length < 10) || !fileOptions || scope === "task"} onClick={() => generate(true)}>
              <WandSparkles size={16}/> Build from workbook
            </button>
            <p>Generate JSON schemas from Source, Target and Transformation Rule. Use <code>items[].qty</code> for repeats. Add Source Type, Target Type, Sample Input and Sample Output for automatic checks.</p>
            <small>Describe the transports above or leave the prompt empty for a reusable transformation. Review the generated design before applying.</small>
          </div>}
          {!developer && <button data-ai-step="generate" className="generate-ai-design" disabled={busy || (newProject && !name) || requirement.trim().length < 10} onClick={() => generate()}>
            <WandSparkles/> {busy ? "Generating…" : "Generate design preview"}
          </button>}
          {busy && <button type="button" className="stop-ai-design" onClick={stopGenerating}>Stop generating</button>}
          {(error || generated && !preview) && <p className="ai-builder-error" role="alert">
            {error || "The project changed after generation. Generate a new preview before applying."}
          </p>}
          {error && fieldIssue?.message === error && !developer && <div data-ai-step="rule-field">
            <AIRuleFields key={fieldIssue.field} fields={[{ field: fieldIssue.field, known: false }]} choices={fieldIssue.fields}
              suggested={fieldIssue.suggested} disabled={busy} onApply={useRuleFields}/></div>}</>}
        </section>
        {!templateMode && developer && <section className="ai-preview" aria-live="polite">
          <AIDeveloperPanel mode={newProject ? "new" : scope} requirement={requirement} project={project}
            projectId={contextProjectId} taskId={currentTask.id} disabled={newProject && !name} onBusyChange={setDeveloperBusy}
            collectInputs={async () => ({ design_assets: await readAIDesignFiles(designFiles), design_file_roles: designFileRoles(false), rule_fields: ruleFields.current })}
            onApply={(proposal, mode) => {
              const output = proposal as AIProposal;
              const draft = prepare(newProject ? { ...output, project: { ...output.project, name } } : output,
                mode === "new" ? "project" : mode, destination);
              if (newProject) draft.project.name = name;
              onApply(draft);
            }}/>
        </section>}
        {!templateMode && !developer && <section className="ai-preview" aria-live="polite">
          {explain && !jiraSeed && scope !== "task" && <React.Suspense fallback={<p role="status">Opening the interpretation…</p>}>
            <div data-ai-step="understanding"><AIUnderstandingPanel requirement={requirement} projectId={contextProjectId} disabled={busy || (newProject && !name)}
              filesKey={JSON.stringify([designFiles.map(file => [file.name, file.size, file.lastModified]), designFileRoles(false)])}
              collectInputs={async () => ({ design_assets: await readAIDesignFiles(designFiles), design_file_roles: designFileRoles(false), rule_fields: ruleFields.current })}
              rebuild={panelBuild} onBusyChange={setDeveloperBusy} onBuilt={(result: AIProposal) => {
                const output: AIProposal = newProject ? { ...result, project: { ...result.project, name } } : result;
                const draft = prepare(output, scope, destination);
                if (newProject) draft.project.name = name;
                setPreview({ proposal: output, draft, base: project, explained: true });
                setAcceptPartial(false);
              }}/></div>
          </React.Suspense>}
          {preview ? <>
            <header><span><b>Design preview</b><small>{preview.proposal.summary}</small>
              {preview.proposal.usage && <small className="ai-usage">{preview.proposal.usage.model} · {preview.proposal.usage.inputTokens.toLocaleString()} input + {preview.proposal.usage.outputTokens.toLocaleString()} output tokens{preview.proposal.usage.requests > 1 ? ` · ${preview.proposal.usage.requests} requests` : ""}</small>}
            </span></header>
            {changes && <details className="ai-changes" open={changes.removed > 0}>
              <summary>Changes to this project · {changes.added} added · {changes.changed} changed · {changes.removed} removed</summary>
              {changes.removed > 0 && <p role="alert">Applying removes {changes.removed} {changes.removed === 1 ? "item" : "items"} from this project. Review them before applying; Edit › Undo restores them.</p>}
              <ul>{changes.changes.slice(0, 60).map(change => <li key={change.key} className={`ai-change-${change.change}`}>
                <b>{change.change}</b> {change.kind} <span>{change.name}</span> <small>{change.where}</small></li>)}</ul>
              {changes.changes.length > 60 && <p>And {changes.changes.length - 60} more.</p>}
            </details>}
            {preview.proposal.verification && <details open>
              <summary>Verification · {preview.proposal.verification.status}</summary>
              <p>{preview.proposal.verification.passed} of {preview.proposal.verification.total} generated tests passed · {preview.proposal.verification.attempted} attempted with isolated dependencies. Live connections require separate checks.</p>
              {!!preview.proposal.verification.issues.length && <ul>{preview.proposal.verification.issues.map(issue => <li key={issue}>{issue}</li>)}</ul>}
              {partialVerification && <label className="ai-accept-partial" data-ai-step="accept">
                <input type="checkbox" checked={acceptPartial} onChange={event => setAcceptPartial(event.target.checked)}/>
                <span>I reviewed the checks that did not pass and want to apply this draft.</span></label>}
            </details>}
            {!!preview.proposal.mappingReview?.length && <MappingReview rows={preview.proposal.mappingReview}/>}
            {preview.proposal.project.test_suites && <details open>
              <summary>Generated MYPYUnit tests</summary>
              <p>Open MYPYUnit after applying. Routing checks use synthetic mocks for connectors, parsing and transformation.</p>
              {preview.proposal.project.test_suites['AI Resilience Lab'] && <p>Select <b>AI Resilience Lab</b> to verify nested faults, retry limits and whether the Router confirms delivery. Mocked retries simulate the configured waits.</p>}
              {Object.entries(preview.proposal.project.test_suites).map(([name, suite]) => <details key={name} open={name==='AI Router checks'}>
                <summary>{name} · {Array.isArray(suite.cases) ? suite.cases.length : 0} cases</summary>
                <ul>{Array.isArray(suite.cases) && suite.cases.map((item, i) => <li key={i}>{item.name} · {item.mocks.length} mocks</li>)}</ul>
              </details>)}
            </details>}
            {preview.proposal.activityReview && <details open={preview.proposal.activityReview.setup.length > 0}>
              <summary>Activity eligibility and setup</summary>
              <p>{preview.proposal.activityReview.total} palette operations checked · {preview.proposal.activityReview.draftable} draftable · {preview.proposal.activityReview.contextual} flow-dependent · {preview.proposal.activityReview.manual} configured in Studio</p>
              {!!preview.proposal.activityReview.setup.length && <ul>{preview.proposal.activityReview.setup.map((item, index) => <li key={index}>
                <b>{item.task} / {item.activity}</b> · {item.fields.join(", ")}
              </li>)}</ul>}
              {preview.proposal.activityReview.setup.length > 0 && <p>Fill these in after {newProject ? "creating the project" : "applying the draft"}: connection settings are under Resources › Connections in Project Explorer; other fields are on the activity's Configuration tab.</p>}
            </details>}
            {!!preview.proposal.databaseBindings?.length && <details open>
              <summary>Discovered database · review SQL</summary>
              {preview.draft.project.tasks.flatMap(t=>t.activities.filter(a=>a.type==="jdbc" && a.config.resourceId===preview.proposal.selectedDatabase).map(a=>
                <p key={t.id+a.id}><b>{t.name}</b> <code style={{overflowWrap:"anywhere"}}>{String(a.config.sql)}</code></p>))}
            </details>}
            {!!preview.proposal.unbuilt?.length && <details open className="ai-unbuilt">
            <summary>Not built from your requirement ({preview.proposal.unbuilt.length})</summary>
            <ul>{preview.proposal.unbuilt.map(item => <li key={item.text}><b>{item.text}</b>: {item.action}</li>)}</ul>
          </details>}
          {!!preview.proposal.planningDecisions?.length && <details open>
              <summary>Planning decisions</summary>
              <ul>{preview.proposal.planningDecisions.map(decision => <li key={decision}>{decision}</li>)}</ul>
            </details>}
            {!!preview.proposal.deliveryChecks?.length && <details open>
              <summary>Confirmed delivery</summary>
              <ul>{preview.proposal.deliveryChecks.map(check => <li key={check}>{check}</li>)}</ul>
            </details>}
            {!!preview.proposal.inferredRules?.length && <details open>
              <summary>Inferred filters and validations</summary>
              <ul>{preview.proposal.inferredRules.map((rule, index) => <li key={index}>
                <b>{rule.stage}</b> · {rule.description}<br/><code>{rule.condition}</code>
              </li>)}</ul>
            </details>}
            {(generatedTests.length > 0 || coverageGaps.length > 0) && <details open data-ai-step="rule-tests">
              <summary>Generated rule tests</summary>
              {generatedFailures && <p role="alert">A test sample did not get the result its rule describes. {preview.proposal.sourceFields?.length
                ? "Usually the rule reads the wrong field: choose the right one below. Otherwise correct the rule in the requirement."
                : "Correct the rule in the requirement, or attach the source schema so its fields can be matched."}</p>}
              <AIRuleFields key={JSON.stringify(preview.proposal.ruleFields)} fields={preview.proposal.ruleFields ?? []} choices={preview.proposal.sourceFields ?? []}
                disabled={busy || developerBusy} onApply={useRuleFields}/>
              {generatedFailures && <p className="ai-fix-actions"><button type="button" onClick={event => jumpToAIStep(event.currentTarget.closest(".ai-builder-dialog"), preview.explained ? "understanding-rules" : "requirement")}>
                {preview.explained ? "Correct the rule in the understanding" : "Correct the rule in the requirement"}</button></p>}
              {generatedTests.map(test => <details key={test.name}>
                <summary>{aiRuleOutcomeLabels[test.expectedOutcome]} · {test.status === "passed" ? "Passed" : "Failed"}</summary>
                {"reason" in test && test.reason && <p>{test.reason}</p>}
                {test.status === "failed" && <p role="alert">{test.message}</p>}
                <pre>{test.fixture}</pre>
              </details>)}
              {coverageGaps.map(gap => <p key={gap.outcome}>{aiRuleOutcomeLabels[gap.outcome]} · {gap.message}</p>)}
            </details>}
            {!!sampleResults.length && <details open data-ai-step="samples">
              <summary>Local sample tests · {sampleResults.length - sampleFailures} of {sampleResults.length} passed</summary>
              {sampleResults.map(test => <details key={test.name} open={test.status === "failed" || sampleResults.length === 1}>
                <summary>{test.name} · {test.status === "passed" ? "Passed" : "Failed"}</summary>
                {"outcome" in test && test.outcome && <p>{aiRuleOutcomeLabels[test.outcome]}{test.reason && ` · ${test.reason}`}</p>}
                {test.status === "passed" && "format" in test && <>
                  {test.expectedMatched && <p>Expected output matched.</p>}
                  <small>{test.format} output{test.truncated ? " · preview truncated" : ""}</small>
                  <pre>{test.output}</pre>
                </>}
                {test.status === "failed" && <>
                  <p role="alert">{test.message}</p>
                  {test.actual && <>
                    <small>Actual {test.actual.format} output{test.actual.truncated ? " · preview truncated" : ""}</small>
                    <pre>{test.actual.output}</pre>
                  </>}
                </>}
              </details>)}
              {sampleFailures > 0 && <><p>Correct the sample or the requirement, then generate the preview again.</p>
                <p className="ai-fix-actions">{sampleFiles.length > 0 && <button type="button" data-ai-fix="" onClick={event => jumpToAIStep(event.currentTarget.closest(".ai-builder-dialog"), "sample-files")}>Change the samples</button>}
                  <button type="button" onClick={event => jumpToAIStep(event.currentTarget.closest(".ai-builder-dialog"), "requirement")}>Edit the requirement</button></p></>}
            </details>}
            {Boolean(preview.proposal.assetFindings?.length) && <details open>
              <summary>Schema mapping findings</summary>
              <ul>{preview.proposal.assetFindings?.slice(0, 25).map(finding => <li key={finding}>{finding}</li>)}</ul>
            </details>}
            {preview.draft.tasks.map(item => <article key={item.id}>
              <b>{item.name}</b><small>{item.kind}</small>
              <div>{item.activities.map(activity => <span key={activity.id}>{activity.name}</span>)}</div>
            </article>)}
            {issues.length > 0 && <details open>
              <summary>{issues.length} validation findings to review</summary>
              <ul>{issues.slice(0, 15).map(issue => <li key={issue.id}>{issue.message} {issue.remedy}</li>)}</ul>
              {issues.length > 15 && <p>Use Studio validation to see the remaining findings after applying the draft.</p>}
            </details>}
            <LazyJsonDetails summary="Review generated task JSON" value={preview.draft.tasks}/>
            <LazyJsonDetails summary="Review generated project JSON" value={preview.proposal.project}/>
          </> : !explain && <div className="ai-preview-empty"><WandSparkles/><b>{busy ? "Generating the design…" : "Your design preview appears here"}</b></div>}
        </section>}
      </main>
      <footer>
        {!newProject && preview && <span>{scope === "append" ? `Adds ${preview.draft.tasks.length} ${preview.draft.tasks.length === 1 ? "task" : "tasks"} to ${destination}.` :
          scope === "task" ? `Applying replaces the current flow and adds ${preview.draft.tasks.length - 1} supporting tasks.` : "Applying replaces the current project design."}</span>}
        {blockers.length > 0 && <div className="ai-apply-blockers" role="status">
          <span>{newProject ? "To create the project:" : "To apply the draft:"}</span>
          {blockers.map(blocker => <button type="button" key={blocker.target}
            onClick={event => jumpToAIStep(event.currentTarget.closest(".ai-builder-dialog"), blocker.target)}>{blocker.text} <ArrowRight size={14} aria-hidden="true"/></button>)}
        </div>}
        <button onClick={onClose}>Cancel</button>
        {templateMode
          ? <button className="primary" disabled={!name || !templateStarter || busy} onClick={() => void loadTemplate()}>{busy ? "Loading template…" : "Create project"}</button>
          : !developer && <button className="primary" disabled={!preview || busy || sampleFailures > 0 || generatedFailures || (partialVerification && !acceptPartial)}
              title={blockers.length ? blockers.map(blocker => blocker.text).join(" · ") : undefined}
              onClick={() => preview && onApply(preview.draft)}>{newProject ? "Create project" : "Apply draft"}</button>}
      </footer>
    </div>;
  return newProject ? content : <ModalLayer className="modal-backdrop">{content}</ModalLayer>;
}
function StudioRibbon(props: any) {
  const command = (label: string, Icon: any, action: (() => void) | undefined, disabled = false, emphasis = false, title = label) =>
    <button type="button" className={emphasis ? "emphasis" : ""} disabled={disabled} onClick={() => action?.()} title={title}><Icon/><span>{label}</span></button>;
  return <ResponsiveRibbon label="Studio ribbon" sections={[
    {label:"Project", icon:FolderOpen, commands:<>
      {command("New", IntegrationApplicationIcon, props.newProject)}{command("Open", FolderOpen, props.openProjectSource || props.importProject)}
      {command("Import", Download, props.importProject)}{command("Samples", Blocks, props.sampleProjects)}{command("Save", Save, props.save)}
      {command("Export", Upload, props.exportProject)}{command("Package", Package, props.packageProject)}
      {command("Event Contracts", CodeXml, props.eventContracts)}
      {command("Close", Square, props.closeProject)}
    </>},
    {label:"Edit", icon:Scissors, commands:<>{command("Undo", Undo2, props.undo)}{command("Cut", Scissors, props.cut, !props.selectedCount)}{command("Copy", ClipboardCopy, props.copy, !props.selectedCount)}{command("Paste", ClipboardPaste, props.paste)}</>},
    {label:"Libraries", icon:BookOpen, hoverDropdown:true, commands:<>
      {command("Create Integration Library", BookOpen, () => props.openLibraries("publish"))}
      {command("Import Integration Library", Download, () => props.openLibraries("install"))}
      {command("Export Integration Library", Upload, () => props.openLibraries("export"))}
    </>},
    {label:"Deployment", icon:Server, commands:<>
      {command("Deployment Explorer", Server, props.deployments)}
    </>},
    {label:"Navigate", icon:ArrowLeft, commands:<>
      {command("Back", ArrowLeft, props.navigation.back, !props.navigation.back)}
      {command("Forward", ArrowRight, props.navigation.forward, !props.navigation.forward)}
      <RecentLocations recent={props.navigation.recent} jump={props.navigation.jump}/>
      {command("Up", ArrowUp, props.navigation.up, !props.navigation.up, false, props.navigation.upLabel)}
      {command("Project Search", Search, props.projectSearch)}
    </>},
    {label:"AI", icon:WandSparkles, commands:<>
      {command("AI Build", WandSparkles, props.aiBuild)}
      {command("Build Catch", ShieldAlert, props.catchAI)}
      {command("Jira Story", Ticket, props.jiraStory, props.executionActive)}
    </>},
    {label:"Design", icon:Workflow, commands:<>
      {command("API Blueprint", Globe, props.apiBlueprint, props.executionActive)}
      {command("Validate Task", ShieldCheck, props.validateTask)}
      {command("Validate Project", CheckCircle2, props.validateProject)}
      {props.reviewValidation && command("Review Findings", ShieldCheck, props.reviewValidation)}
    </>},
    {label:"Runtime", icon:Zap, commands:<>
      {command("Execution Setup", Settings2, props.executionSetup, props.executionActive)}
      {command("Run", Zap, props.run, props.executionActive)}
      {command("Debug", Bug, props.debug, props.executionActive)}
      {command("MYPYUnit", ShieldCheck, props.mypyUnit, props.executionActive)}
      {command("Debug Breakpoints", Bug, props.debugBreakpoints)}
      {command("Stop", Square, props.stop, !props.executionActive, props.executionActive)}
      {command("Execution Monitor", BookOpen, props.executionMonitor)}
      {command("Execution History", BookOpen, props.executionHistory)}
      {command("Execution Analytics", Activity, props.executionAnalytics)}
    </>},
    {label:"Tools", icon:Wrench, commands:<>{(props.tools as StudioCommand[]).map(tool =>
      <React.Fragment key={tool.label}>{command(tool.label, tool.icon, tool.action, !!tool.disabled, false, tool.detail)}</React.Fragment>)}</>},
    {label:"Arrange", caption:"Arrange " + props.selectedCount + " selected", icon:AlignVerticalSpaceAround, commands:<>{command("Align Vertical", AlignVerticalSpaceAround, props.alignVertical, props.selectedCount < 2)}{command("Align Horizontal", AlignHorizontalSpaceAround, props.alignHorizontal, props.selectedCount < 2)}{command("Move Up", ArrowUp, props.moveUp, !props.selectedCount)}{command("Move Down", ArrowDown, props.moveDown, !props.selectedCount)}</>},
  ]}/>;
}
const LazyProjectSourceDialog = React.lazy(() => import("./ProjectSourceDialog"));
const OpenProjectSourceDialog = (props: React.ComponentProps<typeof LazyProjectSourceDialog>) =>
  <React.Suspense fallback={null}><LazyProjectSourceDialog {...props}/></React.Suspense>;
function RenameApplication({ name, onClose, onSave, entity = "application", normalizeName = studioObjectName, validateName, creating = false }: any) {
  const [value, setValue] = useState(name);
  const label = entity[0].toUpperCase() + entity.slice(1) + " name";
  const candidate = normalizeName(value), error = candidate ? validateName?.(candidate) : "";
  const save = () => { if (candidate && !error) onSave(candidate); };
  const action = creating ? "Create" : "Rename";
  return (
    <ModalLayer className="modal-backdrop">
      <form className="runtime-modal rename-modal" role="dialog" aria-modal="true" aria-label={`${action} ${entity}`}
        onSubmit={event => { event.preventDefault(); save(); }}
        onKeyDown={event => { if (event.key === "Escape") { event.stopPropagation(); onClose(); } }}>
        <header>
          <b>{action} {entity}</b>
          <button type="button" aria-label="Close" onClick={onClose}>×</button>
        </header>
        <main>
          <label>
            {label}
            <input
              autoFocus
              onFocus={event => event.target.select()}
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          </label>
          {error && <p className="endpoint-setup-error" role="alert">{error}</p>}
          {!creating && <p>
            {entity === "task"
              ? "This name appears in Project Explorer, task tabs, and runtime/debug output."
              : "This name appears in Project Explorer and in exported project metadata."}
          </p>}
        </main>
        <footer>
          <button type="button" onClick={onClose}>Cancel</button>
          <button
            type="submit"
            className="primary"
            disabled={!candidate || !!error}
          >
            {action}
          </button>
        </footer>
      </form>
    </ModalLayer>
  );
}
function visibleStudioElement(selector: string) {
  return [...document.querySelectorAll<HTMLElement>(selector)].find(item => item.getClientRects().length);
}
function focusStudioPanel(selector: string) {
  const element = visibleStudioElement(selector);
  if (!element) return;
  element.tabIndex = -1;
  element.focus({ preventScroll: false });
  element.scrollIntoView({ behavior: "smooth", block: "nearest" });
  element.classList.add("menu-focus-flash");
  window.setTimeout(() => element.classList.remove("menu-focus-flash"), 700);
}
function HelpDialog({ mode, onClose }: any) {
  return <ModalLayer className="modal-backdrop" onEscape={onClose}><div className="runtime-modal help-dialog" role="dialog" aria-modal="true" aria-label={mode === "shortcuts" ? "Keyboard Shortcuts" : "About MINA"}><header><b>{mode === "shortcuts" ? "Keyboard Shortcuts" : "About MINA"}</b><button type="button" aria-label="Close" onClick={onClose}>×</button></header><main>{mode === "shortcuts" ? <div className="shortcut-grid"><kbd>Ctrl+Shift+P</kbd><span>Search Studio commands</span><kbd>Ctrl+Shift+F</kbd><span>Search project objects</span><kbd>Ctrl+Z</kbd><span>Undo Studio change (100 levels)</span><kbd>Ctrl+Y</kbd><span>Redo Studio change</span><kbd>Ctrl+Shift+Z</kbd><span>Redo Studio change</span><kbd>Delete</kbd><span>Delete selected activity or transition</span><kbd>Ctrl+S</kbd><span>Save project</span><kbd>F5</kbd><span>Run active starter task</span><kbd>F6</kbd><span>Start debugging</span>{Object.entries(debugShortcuts).map(([key, command]) => <React.Fragment key={key}><kbd>{key}</kbd><span>{command.label} while paused</span></React.Fragment>)}<kbd>Right-click</kbd><span>Open context commands or activity search</span><kbd>Drag</kbd><span>Move activities on the canvas</span><kbd>Arrow keys</kbd><span>Move the selected activities; with Shift in larger steps</span><kbd>Ctrl+A</kbd><span>Select all activities</span><kbd>Ctrl+Click</kbd><span>Add an activity to the selection, or take it out</span><kbd>Ctrl+C / X / V</kbd><span>Copy, cut and paste activities, also into another open project</span></div> : <AboutMina/>}</main><footer><button className="primary" onClick={onClose}>Close</button></footer></div></ModalLayer>;
}
function ThemePicker({ appearance }: { appearance: WorkspaceAppearance }) {
  const { theme, setTheme, plainMode, setPlainMode, themeMotion, setThemeMotion, animatedThemes, setAnimatedThemes } = appearance;
  const id = React.useId();
  const renderOption = (option: typeof themeOptions[number]) =>
    <option key={option.value} value={option.value}>{option.label}</option>;
  return (
    <div className="theme-picker">
      <label htmlFor={id}>THEME</label>
      <select
        id={id}
        aria-label="Theme"
        value={theme}
        onChange={(e) => setTheme(e.target.value)}
      >
        <optgroup label="MINA theme">{themeOptions.filter(option => option.value === "mina-phoenix").map(renderOption)}</optgroup>
        {animatedThemes && <optgroup label="Dynamic themes">{themeOptions.filter(option => isDynamicTheme(option.value)).map(renderOption)}</optgroup>}
        <optgroup label="Other themes">{themeOptions.filter(option => option.value !== "mina-phoenix" && !isDynamicTheme(option.value)).map(renderOption)}</optgroup>
      </select>
      <button className="theme-motion-toggle" type="button" aria-label="Animated themes" aria-pressed={animatedThemes}
        title={animatedThemes ? "Disable animated themes" : "Enable animated themes"} onClick={() => setAnimatedThemes(value => !value)}>
        <Sparkles aria-hidden="true"/>
      </button>
      {animatedThemes && hasThemeMotion(theme) && <button className="theme-motion-toggle" type="button" data-motion-playback aria-label="Theme motion"
        aria-pressed={themeMotion} title={themeMotion ? "Pause theme motion" : "Resume theme motion"}
        onClick={() => setThemeMotion(current => !current)}>
        {themeMotion ? <Pause aria-hidden="true"/> : <CirclePlay aria-hidden="true"/>}
      </button>}
      {(theme === "plain-classic" || theme === "plain-studio" || theme === "mina-phoenix") &&
        <div className="plain-mode-toggle" role="group" aria-label="Theme appearance">
          {(["light", "dark"] as const).map(mode => <button key={mode} type="button"
            aria-pressed={plainMode === mode} onClick={() => setPlainMode(mode)}>
            {mode === "light" ? "Light" : "Dark"}
          </button>)}
        </div>}
    </div>
  );
}
const galleryServices = {
  installed: (activities: string[]) => sampleInstalled(activities, packs, installedGroupNames),
  routerStarters: routerStarterChoices.map(starter => ({ key: routerStarterKey(starter), label: starter.label })),
  prepareRouter: (project: any, key: string) =>
    seedAddedProtocols(undefined, normalizeProject(configureRouterSample(project, routerStarterChoices.find(starter => routerStarterKey(starter) === key)!, connectionDefaults))),
  newId: () => newStudioId(),
};
function IntegrationBrandArtwork({ className = "" }: { className?: string }) {
  return <div className={`integration-brand-art ${className}`.trim()} aria-label="MINA Studio">
    <img src="/branding/mina-phoenix-header.png?v=1" width={703} height={200} alt="MINA" />
  </div>;
}
function ProjectWelcome({ createProject, buildProject, importProject, importFromFileSystem, importProjectFolder, importLibraryFile, importError, clearImportError, openSavedProjects, openDeployments, appearance, runtimeWork, onTryTool }: any) {
  const [createOpen, setCreateOpen] = useState(false), [samplesOpen, setSamplesOpen] = useState(false), [sourceOpen, setSourceOpen] = useState(false), [name, setName] = useState("New Integration Application"), [importing, setImporting] = useState(false);
  const runImport = (action: () => Promise<unknown>) => { setSourceOpen(false); clearImportError(); setImporting(true); void action().finally(() => setImporting(false)); };
  const submitCreate = (event: React.FormEvent) => {
    event.preventDefault();
    const value = name.trim();
    if (value) { setCreateOpen(false); createProject(value); }
  };
  return <div className="project-home mina-launch-home">
     <header><IntegrationBrandArtwork className="home-brand-art"/><div className="workspace-home-actions">
       <button type="button" onClick={openSavedProjects}>Saved projects</button>
       <button type="button" onClick={openDeployments}>Deployment Explorer</button>
       <ThemePicker appearance={appearance}/>
     </div></header>
     <main>
      <section className="mina-live-map" aria-label="System integration map">
        <div className="home-grid"/><div className="home-aurora one"/><div className="home-aurora two"/><div className="home-watermark" aria-hidden="true"><div className="home-watermark-bird"><i className="wing left"/><i className="body"/><i className="wing right"/></div></div>
        <HomeRoutes animated={!isStillTheme(appearance.theme)}/>
        <div className="system-node edge website"><Monitor/><span><b>Website</b><small>Web · Portal · Commerce</small></span></div>
        <div className="system-node source api"><Globe/><span><b>API</b><small>HTTP · REST · SOAP</small></span></div>
        <div className="system-node source sap-system"><img className="vendor-logo sap-logo" src="/vendor-logos/sap.svg" alt=""/><span><b>SAP</b><small>ECC · S/4HANA · IDoc</small></span></div>
        <div className="system-node source manhattan"><img className="vendor-logo manhattan-logo" src="/vendor-logos/manhattan-associates.svg" alt=""/><span><b>Manhattan</b><small>WMS · Order management</small></span></div>
        <div className="system-node target cloud"><Cloud/><span><b>Cloud</b><small>Services · Applications</small></span></div>
        <div className="system-node target kafka-system"><img className="vendor-logo kafka-logo" src="/vendor-logos/apache-kafka.svg" alt=""/><span><b>Kafka</b><small>Topics · Event streams</small></span></div>
        <div className="system-node target pubsub-system"><img className="vendor-logo pubsub-logo" src="/vendor-logos/gcp-pubsub.png" alt=""/><span><b>GCP Pub/Sub</b><small>Topics · Subscriptions</small></span></div>
        <div className="system-node edge rabbitmq"><img className="vendor-logo rabbitmq-logo" src="/vendor-logos/rabbitmq.svg" alt=""/><span><b>RabbitMQ</b><small>Queues · Exchanges</small></span></div>
        <div className="mina-core"><i/><span><img src="/branding/mina-mark-96.png?v=1" width={96} height={96} alt="" /><b>MINA</b><strong>STUDIO</strong></span><svg className="mina-core-arc" viewBox="0 0 178 178" role="img" aria-label="Design, connect, run"><defs><path id="mina-core-arc-path" d="M27 84 A62 62 0 0 0 151 84"/></defs><text><textPath href="#mina-core-arc-path" startOffset="50%" textAnchor="middle">DESIGN · CONNECT · RUN</textPath></text></svg></div>
      </section>
      <section className="launch-actions">
        <span className="launch-eyebrow">BUILD THE CONNECTED ENTERPRISE</span>
        <h1 className="mina-home-title"><span className="mina-name">MINA —</span><span>Mediation,</span><span>Integration &amp;</span><span>Automation</span></h1>
        <div className="launch-buttons">
          <button className="create-project" onClick={() => setCreateOpen(true)}><span><IntegrationApplicationIcon/></span><b>Create new project<small>Start with the standard project structure</small></b><ChevronRight/></button>
          <button className="import-project" onClick={() => setSourceOpen(true)} disabled={importing}><span><Download/></span><b>{importing ? "Opening project…" : "Import existing project"}<small>Choose a package, ZIP, JSON, project folder or Integration Library</small></b><ChevronRight/></button>
          <button className="build-project" onClick={buildProject}><span><WandSparkles/></span><b>AI Build or Jira Story<small>Build from requirements, a Jira story, or a MINA template</small></b><ChevronRight/></button>
          <button className="sample-projects" onClick={() => setSamplesOpen(true)}><span><Blocks/></span><b>Explore sample projects<small>Editable, installed examples for mapping, APIs, data, JDBC, and messaging</small></b><ChevronRight/></button>
          <button className="installed-guide" onClick={() => window.open("/help/index.html", "_blank", "noopener")}><span><BookOpen/></span><b>Open MINA documentation<small>Searchable tree, activity reference, guides and PDF manual</small></b><ChevronRight/></button>
        </div>
        {importError && !importing && <p className="home-import-error" role="alert">{importError}</p>}
        {sourceOpen && <OpenProjectSourceDialog title="Import existing project" onClose={() => setSourceOpen(false)} onFile={source => runImport(() => importFromFileSystem(source))} onFolder={() => runImport(importProjectFolder)} onLibrary={() => runImport(importLibraryFile)}/>}
      </section>
    </main>
    <footer>
      <span><ShieldCheck/> Enterprise integration development</span>
      <div className="home-footer-status">
        <span className="home-footer-mode">DESIGN TIME <i/> RUNTIME <i/> DEPLOYMENT</span>
        <div className="welcome-runtime-status"><RuntimeStatus work={runtimeWork}/></div>
      </div>
    </footer>
    {samplesOpen && <SampleGallery {...galleryServices}
      onClose={() => setSamplesOpen(false)}
      onImport={importProject}
      onTryTool={onTryTool}
    />}
    {createOpen && <ModalLayer className="modal-backdrop home-create-backdrop" onEscape={() => setCreateOpen(false)} onMouseDown={(event) => event.target === event.currentTarget && setCreateOpen(false)}><form className="home-create-dialog" role="dialog" aria-modal="true" aria-label="Create MINA project" onSubmit={submitCreate}><header><span><IntegrationApplicationIcon/><b>Create MINA project</b></span><button type="button" aria-label="Close create project" onClick={() => setCreateOpen(false)}>×</button></header><main><div className="create-project-mark"><IntegrationApplicationIcon/><span><b>New application</b><small>A clean integration workspace with enterprise defaults</small></span></div><label>Application name<input autoFocus value={name} onChange={(event) => setName(event.target.value)} placeholder="Customer Order Integration" required/></label><section><b>Project Explorer will include</b><div><span><Network aria-hidden="true"/>Tasks</span><span><Boxes/>Resources</span><span><FolderOpen/>Files</span><span><Package/>Packaging</span><span><CodeXml/>Schemas</span><span><PropertiesIcon aria-hidden="true"/>Properties</span><span><FlaskConical/>Tests</span></div></section></main><footer><button type="button" onClick={() => setCreateOpen(false)}>Cancel</button><button className="primary" type="submit" disabled={!name.trim()}><IntegrationApplicationIcon/> Create project</button></footer></form></ModalLayer>}
  </div>;
}
function Context({
  menu,
  projectActivity,
  taskBreakpoints,
  addActivity,
  createTask,
  createConnection,
  actions,
  close,
}: any) {
  const connectionChoices: Record<string, { label: string; description: string }> = {
    http_client: {label:"HTTP Client Connection",description:"Outbound REST / HTTP, pooling, TLS and authentication"},
    http_server: {label:"HTTP Server Connection",description:"HTTP / REST services, workers, TLS and authentication"},
    ftp: { label: "FTP Connection", description: "File transfer over FTP" },
    sftp: { label: "SFTP Connection", description: "Secure SSH file transfer" },
    ems: { label: "EMS Connection", description: "EMS queues and topics" },
    jms: { label: "JMS Connection", description: "Provider-neutral JMS queues and topics" },
    kafka: { label: "Kafka Connection", description: "Kafka brokers and security" },
    pubsub: { label: "Pub/Sub Connection", description: "Google Cloud messaging" },
    jdbc: { label: "Database Connection", description: "JDBC databases and pools" },
    snowflake: { label: "Snowflake JDBC Connection", description: "Snowflake authentication, pools and metadata" },
    amqp: { label: "AMQP Connection", description: "RabbitMQ, Qpid, ActiveMQ, AMQ and Azure Service Bus" },
    sap: { label: "SAP ECC Connection", description: "RFC, BAPI and IDoc metadata" },
    sap_tid: { label: "SAP TID Manager", description: "Transactional RFC state" },
    trading_partner: { label: "Trading Partner", description: "AS2 identity, certificates, and EDI rules" },
    smtp: { label: "SMTP Connection", description: "Outgoing email over SMTPS or STARTTLS" },
    imap: { label: "IMAP Connection", description: "Mailbox reading over IMAP with TLS" },
    ldap: { label: "LDAP Connection", description: "LDAP or Active Directory over LDAPS or StartTLS" },
  };
    if (menu.type === "canvas")
    return (
          <ActivityPicker
            menu={menu}
            packs={visiblePacks}
            addActivity={addActivity}
            addGroup={actions.groupActivity}
            addNote={actions.addNote}
            close={close}
      />
    );
  const targetFolder = menu.type === "task" ? "tasks" : (menu.type === "resource" || menu.type === "resources-root") ? "resources" : menu.type === "schema" ? "schemas" : menu.type === "property" ? "properties" : menu.type;
  const act = (callback: () => void) => () => { callback(); close(); };
  const item = (label: string, detail: string, Icon: any, callback: () => void, disabled = false, pressed?: boolean) => <button disabled={disabled} aria-pressed={pressed} onClick={act(callback)}><Icon/><span><b>{label}</b><small>{detail}</small></span></button>;
  if (menu.type === "activity") {
    const activity = projectActivity(menu.id);
    const phases = new Set<DebugBreakpointPhase>(taskBreakpoints.get(menu.id)?.map((rule: DebugBreakpointRule) => rule.phase));
    return <ViewportMenu className="canvas-menu resource-menu activity-context-menu" role="group" aria-label="Activity commands" x={menu.x} y={menu.y} close={close}>
      <b>{activity?.name || "Activity"}</b>
      {item("Edit Configuration", "Open activity configuration", Settings2, () => actions.properties("activity", menu.id))}
      {item("Find Output References", "Open mappings and conditions that use this output", Search, () => actions.activityReferences(menu.id))}
      {item("Copy", "Copy activity and its transitions", ClipboardCopy, actions.copyActivity)}
      {item("Cut", "Copy then remove activity", Scissors, actions.cutActivity)}
      {item("Paste", "Paste copied activity", ClipboardPaste, actions.pasteActivity)}
      {item("Select Following Activities", "Add every activity the arrows lead to from here", ArrowRight, () => actions.selectConnected("following"))}
      {item("Select Previous Activities", "Add every activity that leads here", ArrowLeft, () => actions.selectConnected("previous"))}
      <div className="context-submenu-heading">Toggle breakpoint</div>
      {item("Before", "Toggle breakpoint before activity", Bug, () => actions.toggleBreakpoint(menu.id, 'before'), false, phases.has("before"))}
      {item("After", "Toggle breakpoint after activity", Bug, () => actions.toggleBreakpoint(menu.id, 'after'), false, phases.has("after"))}
      {item("Both", "Toggle before and after breakpoints", Bug, () => actions.toggleBreakpoint(menu.id, 'both'), false, phases.has("before") && phases.has("after"))}
      <div className="context-submenu-heading">Loops</div>
      {item("Add to Loop…", "If, While, For Each, Repeat, Scope, Transaction, and more", Workflow, actions.groupActivity)}
      {(() => {
        const loop = actions.loops.find((entry: GroupDefinition) => entry.member_activity_ids.includes(menu.id));
        const alone = loop && loop.member_activity_ids.length === 1 && !actions.loops.some((entry: GroupDefinition) => entry.parent_group_id === loop.id);
        return loop && <>{item(`Edit ${loop.name}`, "Type, condition, collection and activities", Settings2, () => actions.editLoop(loop.id))}
          {item(`Take Out of ${loop.name}`, alone ? "It is the only activity in the loop: delete the loop instead" : "Run it outside the loop", ArrowRight, () => actions.leaveLoop(menu.id), alone)}</>;
      })()}
      {item("Delete", "Remove activity and its transitions", Trash2, actions.deleteActivity)}
    </ViewportMenu>;
  }
  if (menu.type === "loop") {
    const loop = actions.loops.find((entry: GroupDefinition) => entry.id === menu.id);
    return <ViewportMenu className="canvas-menu resource-menu" role="group" aria-label="Loop commands" x={menu.x} y={menu.y} close={close}>
      <b>{loop?.name || "Loop"}</b>
      {item("Edit Loop", "Type, condition, collection and activities", Settings2, () => actions.editLoop(menu.id))}
      {item("Select Its Activities", "Then move, copy or put them in another loop", Workflow, () => actions.selectLoop(menu.id))}
      {item("Delete Loop", "Keep its activities in the task", Trash2, () => actions.deleteLoop(menu.id))}
    </ViewportMenu>;
  }
  if (menu.type === "library-resource") return <ViewportMenu className="canvas-menu resource-menu" role="group" aria-label="Library connection commands" x={menu.x} y={menu.y} close={close}>
    {item("Open Library", "Contents, usage, updates and removal", BookOpen, () => actions.openLibrary(menu.alias))}
    {item("Find References", "Show where this project uses it", Search, () => actions.references("resource", menu.id))}
    {item("Test Connection", "Check it with an environment's values", ShieldCheck, () => actions.testConnection(menu.id))}
  </ViewportMenu>;
  const fileCommands = <div className="explorer-context-commands">
    {["task", "resource", "schema"].includes(menu.type) &&
      item("Find References", "Show configured usages in this project", Search, () => actions.references(menu.type, menu.id))}
    {["task", "resource", "schema", "property"].includes(menu.type) && item("Copy", "Copy this explorer item", ClipboardCopy, () => actions.copy(menu.type, menu.id))}
    {["task", "resource", "schema", "property"].includes(menu.type) && item("Duplicate", "Add a copy next to this item", Plus, () => actions.duplicate(menu.type, menu.id, targetFolder, menu.path))}
    {["tasks", "resources", "resources-root", "schemas", "properties"].includes(targetFolder) && item("Paste", actions.canPaste(targetFolder) ? `Paste into ${menu.path || (targetFolder === "resources" ? "Connections" : targetFolder)}` : "Copy an item of this kind first", ClipboardPaste, () => actions.paste(targetFolder, menu.path), !actions.canPaste(targetFolder))}
    {["application", "task", "resource", "schema", "property"].includes(menu.type) && <>
      {item("Rename", "Change the displayed name", Settings2, () => actions.rename(menu.type, menu.id))}
      {item("Remove", "Remove from this project", Trash2, () => actions.remove(menu.type, menu.id))}
    </>}
    {item("Refresh", "Reload saved project state", Redo2, actions.refresh)}
    {["application", "task", "resource", "schema", "property", "packaging", "artifact"].includes(menu.type) &&
      item("Show Properties", "Open the selected item editor", Settings2, () => actions.properties(menu.type, menu.id))}
    {item("Import", "Import a project from the filesystem", Download, actions.importProject)}
    {item("Export", "Export a portable project", Upload, actions.exportProject)}
    {item("Save", "Save the current project folder", Save, actions.save)}
  </div>;
  return (
    <ViewportMenu
      className={`canvas-menu resource-menu ${menu.type === "resources" ? "connection-create-menu" : ""}`}
      role="group" aria-label={menu.type === "resources" ? "Connection commands" : "Project Explorer commands"}
      x={menu.x} y={menu.y} close={close}
    >
      {menu.type === "resources-root" && item("New Package", "Create a folder directly under Resources", Folder, actions.newResourceFolder)}
      {["tasks", "resources", "schemas"].includes(menu.type) &&
        item("New Package", menu.path ? `Create a package inside ${menu.path}` : "Create a top-level package", Folder, () => actions.newObjectPackage(targetFolder))}
      {menu.path && ["tasks", "resources", "schemas"].includes(menu.type) &&
        item("Rename Package", "Rename this folder and keep its contents", Settings2, () => actions.renameObjectPackage(targetFolder))}
      {menu.path && menu.path !== DEFAULT_PACKAGE && ["tasks", "resources", "schemas"].includes(menu.type) &&
        item("Remove Package", "Its contents move up one level", Trash2, () => void actions.removeObjectPackage(targetFolder))}
      {["packaging", "artifact"].includes(menu.type) && item("Rename Package", "Change the artifact name for future exports", Settings2, actions.renameArtifact)}
      {["task", "resource", "schema"].includes(menu.type) &&
        item("Move to Package", "Keep existing references and change the folder", FolderOpen, () => actions.moveToPackage(targetFolder))}
      {(menu.type === "tasks" || menu.type === "task") && (
        <>
          <b>Create Task</b>
          <button
            onClick={() => {
              createTask("starter");
              close();
            }}
          >
            <TaskEntryIcon mode="starter" /> Starter Task
          </button>
          <button
            onClick={() => {
              createTask("subtask");
              close();
            }}
          >
            <TaskEntryIcon mode="subtask" /> Sub Task
          </button>
        </>
      )}
      {menu.type === "application" && <>{item("New Project", "Create another integration application", IntegrationApplicationIcon, actions.newProject)}{item("Run Task", "Choose a task to run", Zap, () => actions.run())}{item("Debug Task", "Choose a task to debug", Bug, () => actions.debug())}</>}
      {menu.type === "task" && <>{item("Task Details", "Description, callers and called tasks", BookOpen, () => actions.taskDetails(menu.id))}{item("Run Task", "Execute this task", Zap, () => actions.run(menu.id))}{item("Debug Task", "Debug this task", Bug, () => actions.debug(menu.id))}{item("Validate Task", "Validate configuration and mappings", ShieldCheck, () => actions.validate(menu.id))}</>}
      {menu.type === "resource" && item("Test Connection", "Check it with an environment's values", ShieldCheck, () => actions.testConnection(menu.id))}
      {["resources", "resources-root"].includes(menu.type) && item("Test All Connections", "Check every shared connection", ShieldCheck, () => actions.testConnection(""))}
      {menu.type === "schemas" && item("New Schema", "Design an XSD or JSON Schema", CodeXml, actions.newSchema)}
      {menu.type === "schemas" && item("Import Schema or Data Format", "Load XSD, JSON Schema, XML, Avro .avsc, or a Data Format", CodeXml, () => actions.importBwDataFormat("auto"))}
      {menu.type === "schemas" && item("Infer Schema from Sample", "Load a JSON or XML payload and generate its schema", Upload, () => actions.importBwDataFormat("sample"))}
      {menu.type === "properties" && item("New Environment", "Create another properties environment", Plus, actions.newEnvironment)}
      {["packaging", "artifact"].includes(menu.type) && item("Configure Package", "Open deployment packaging", Package, actions.package)}
      {menu.type === "resources" && (
        <>
          <div className="connection-menu-heading"><Cable/><span><b>Create shared connection</b><small>Choose a reusable connector</small></span></div>
          {(
            [
              "http_client",
              "http_server",
              "ftp",
              "sftp",
              "ems",
              "jms",
              "kafka",
              "pubsub",
              "jdbc",
              "snowflake",
              "amqp",
              "sap",
              "sap_tid",
              "trading_partner",
              "smtp",
              "imap",
              "ldap",
            ] as const
          ).filter((t) => connectionInstalled(t, installedGroupNames)).map((t) => (
            <button
              key={t}
              onClick={() => {
                createConnection(t);
                close();
              }}
            >
              <span className={`connection-menu-icon connector-${t}`}><img src={connectionIconUrl(t)} alt="" /></span><span><b>{connectionChoices[t].label}</b><small>{connectionChoices[t].description}</small></span><ChevronRight/>
            </button>
          ))}
        </>
      )}
      {menu.type !== "canvas" && <><div className="explorer-context-separator"/>{fileCommands}</>}
    </ViewportMenu>
  );
}
function TaskDialog({ kind, packages, initialPackage, validateName, resources, schemas, createConnection, connectionOpen, onClose, onCreate }: {
  kind: "starter" | "subtask";
  packages: string[];
  initialPackage: string;
  validateName: (name:string, path:string) => string;
  resources: Resource[];
  schemas: SchemaDoc[];
  createConnection: CreateConnection;
  connectionOpen: boolean;
  onClose: () => void;
  onCreate: (name: string, starter: Def | undefined, path: string, endpoint?: EndpointConfig) => void;
}) {
  const [name, setName] = useState(() => {
      const base = kind === "starter" ? "New Starter Task" : "New Sub Task";
      let candidate = base;
      for (let suffix = 2; suffix < 1000 && validateName(candidate, initialPackage); suffix++) candidate = `${base} ${suffix}`;
      return candidate;
    }),
    [event, setEvent] = useState(() => routerStarterChoices[0] ? routerStarterKey(routerStarterChoices[0]) : "");
  const [endpoint, setEndpoint] = useState(newEndpointDraft);
  const [taskPackage, setTaskPackage] = useState(initialPackage);
  const [error, setError] = useState("");
  const nameError = validateName(name, taskPackage);
  const starter = kind === "starter" ? routerStarterChoices.find(item => routerStarterKey(item) === event) : undefined;
  const needsEndpoint = !!starter && isHttpEndpoint(starter.type, starter.operation);
  const create = () => {
    if (nameError) return;
    if (!packages.includes(taskPackage)) { setError("Select a task package."); return; }
    let config;
    try { if (needsEndpoint) config = endpointConfig(endpoint, { resources, schemas }); }
    catch (error) { setError((error as Error).message); return; }
    onCreate(studioObjectName(name), starter, taskPackage, config);
  };
  return (
    <ModalLayer className="modal-backdrop" onEscape={onClose}>
      <div className={`runtime-modal ${needsEndpoint ? "endpoint-setup-dialog" : ""}`} role="dialog" aria-modal="true" aria-labelledby="create-task-title" inert={connectionOpen}>
        <header>
          <b id="create-task-title">Create {kind === "starter" ? "Starter Task" : "Sub Task"}</b>
          <button aria-label="Close task setup" onClick={onClose}>×</button>
        </header>
        <main>
          <label>
            Task name
            <input value={name} aria-invalid={!!nameError} aria-describedby={nameError ? "task-name-error" : undefined} autoFocus onFocus={event => event.target.select()}
              onChange={(e) => setName(e.target.value)} onKeyDown={event => { if (event.key === "Enter") { event.preventDefault(); create(); } }} />
          </label>
          <label>Task package<select value={taskPackage} required onChange={event => setTaskPackage(event.target.value)}>
            {packages.map(path => <option key={path}>{path}</option>)}
          </select></label>
          {kind === "starter" && (
            <label>
              How the task starts
              <select value={event} onChange={(e) => { setEvent(e.target.value); setError(""); }}>
                {([["http", "Called over HTTP"], ["schedule", "On a schedule"], ["listener", "When something arrives"]] as const).map(([mode, label]) => {
                  const choices = routerStarterChoices.filter(item => starterMode(item) === mode);
                  return !!choices.length && <optgroup key={mode} label={label}>{choices.map(item => <option key={routerStarterKey(item)} value={routerStarterKey(item)}>{item.label}</option>)}</optgroup>;
                })}
              </select>
            </label>
          )}
          {needsEndpoint && <HttpEndpointFields resources={resources} schemas={schemas} createConnection={createConnection}
            draft={endpoint} onChange={value => { setEndpoint(value); setError(""); }}/>}
          <p>
            {kind === "subtask"
              ? "Reusable task invoked directly by Call Sub Task. Input and output return to the parent unless Spawn is enabled."
              : "A starter task begins when its configured event fires."}
          </p>
        </main>
        <footer>
          {(nameError || error) && <p id="task-name-error" className="endpoint-setup-error" role="alert">{nameError || error}</p>}
          <button onClick={onClose}>Cancel</button>
          <button
            className="primary"
            onClick={create}
            disabled={!!nameError}
          >
            Create
          </button>
        </footer>
      </div>
    </ModalLayer>
  );
}
const amqpTlsEnabled = (config: any) => /^(true|1|yes|on)$/i.test(String(config.sslEnabled).trim());

/** What the Java client of EMS and JMS needs beside its connection settings. */
const jmsJavaFields = [{ key: "sslTrustStorePassword", label: "Trust store password", password: true, when: (config: any) => String(config.sslEnabled) === "true", help: "Needed for a .p12 trust store." },
  { key: "jvmMaximumHeapMb", label: "Java maximum heap (MB)", help: "Blank uses 512. Increase it for messages of about 30 MB and more." }];
const connectionFieldSets: Record<string, any[]> = {
  trading_partner: [
    { key: "localAs2Id", label: "Local AS2 ID", help: "AS2 identifier that the partner configured for MINA." },
    { key: "partnerAs2Id", label: "Partner AS2 ID", help: "Exact AS2 identifier supplied by the partner." },
    { key: "endpointUrl", label: "Partner AS2 HTTPS URL", help: "Destination for AS2 Send. Leave blank for a receive-only profile." },
    { key: "as2HttpUsername", label: "Outbound HTTP Basic username", help: "Optional HTTPS credential for the AS2 Send endpoint only." },
    { key: "as2HttpPassword", label: "Outbound HTTP Basic password", password: true, help: "Bind a protected environment property. Used for AS2 Send only." },
    { key: "as2ResponseRetries", label: "Retries when the HTTP response is lost", options: ["0", "1", "2"], help: "Replays the same signed wire bytes, Message-ID and Date on a connection reset or response read timeout. Defaults to zero." },
    { key: "receiptAddress", label: "Disposition notification address", help: "Required by AS2 Send to request a signed MDN in either receipt mode." },
    { key: "receiptMode", label: "Outbound receipt mode", options: ["synchronous", "asynchronous"], help: "Asynchronous mode accepts the HTTP transfer acknowledgement first and reconciles the signed receipt on a separate callback." },
    { key: "localMdnUrl", label: "Local asynchronous MDN HTTPS URL", help: "The public callback URL of your AS2 Receive Async MDN flow." },
    { key: "partnerMdnUrl", label: "Partner asynchronous MDN HTTPS URL", help: "The exact HTTPS callback agreed with the partner. Received callback addresses must match it before delivery is allowed." },
    { key: "reconciliationBackend", label: "Reconciliation backend", options: ["sqlite", "postgresql"], help: "PostgreSQL shares reconciliation across replicas and reads MINA_AS2_LEDGER_POSTGRES_DSN." },
    { key: "reconciliationKey", label: "Shared reconciliation key", help: "Optional stable key used by all authorized projects for this partner. The resource ID is used when blank." },
    { key: "reconciliationLeaseSeconds", label: "Inbound processing lease (seconds)", help: "Time allowed to complete a claimed inbound delivery. Defaults to 300 and supports up to 86400 seconds." },
    { key: "localCertificateFile", label: "Local X.509 certificate (PEM)", help: "Runtime path to the local AS2 signing and decryption certificate." },
    { key: "localPrivateKeyFile", label: "Local private key (PEM)", help: "Runtime path to the locally protected private key. Provision separately from the archive." },
    { key: "localKeyPassword", label: "Private key passphrase", password: true, help: "Optional passphrase for an encrypted PEM key. Bind a protected environment property." },
    { key: "partnerCertificateFile", label: "Pinned partner certificate (PEM)", help: "Runtime path to the agreed partner certificate used for signature verification and encryption." },
    { key: "tlsCaFile", label: "HTTPS CA bundle (PEM)", help: "Optional additional trust roots for the HTTPS server. System trust and hostname verification remain enabled." },
    { key: "as2TlsClientCertFile", label: "Mutual TLS client certificate chain (PEM)", help: "Optional runtime PEM path for HTTPS client authentication on sends and MDN callbacks." },
    { key: "as2TlsClientKeyFile", label: "Mutual TLS client private key (PEM)", help: "Required with a TLS client certificate. Provision separately from the archive." },
    { key: "as2TlsClientKeyPassword", label: "Mutual TLS client key passphrase", password: true, help: "For an encrypted TLS client key, bind a protected environment property." },
    { key: "compressOutbound", label: "Compress outbound EDI", options: ["false", "true"], help: "Uses CMS zlib compression before signing. Inbound accepts compression before or after signing." },
    { key: "rejectInvalidEdiWithMdn", label: "Return signed MDN for invalid inbound EDI", options: ["false", "true"], help: "After the partner signature has been verified, returns status rejected and a receipt instead of a validation fault. Route rejected deliveries directly to the HTTP response and async callback path." },
    { key: "encryptOutbound", label: "Encrypt outbound EDI", options: ["true", "false"], help: "Encrypt signed messages with the pinned partner certificate." },
    { key: "requireEncryption", label: "Require inbound encryption", options: ["true", "false"], help: "Reject signed-only inbound AS2 unless the trading agreement permits it." },
    { key: "ediFormat", label: "EDI interchange format", options: ["", "x12", "edifact"], help: "Leave empty to accept either supported interchange syntax." },
    { key: "as2PayloadMediaType", label: "Non-EDI payload media type", help: "Set the agreed type, for example application/xml, application/json or application/octet-stream. Leave blank for validated X12 and EDIFACT." },
    { key: "localEdiId", label: "Local EDI interchange ID", help: "Optional. Validate the local sender or recipient ID on the interchange envelope." },
    { key: "partnerEdiId", label: "Partner EDI interchange ID", help: "Optional. Validate the corresponding partner ID on the interchange envelope." },
    { key: "allowedTransactionTypes", label: "Allowed EDI transaction types", help: "Comma-separated transaction codes such as 850 or ORDERS." },
    { key: "transactionRules", label: "Partner EDI rules (JSON)", help: "Optional transaction rules keyed by transaction type. Each can declare requiredSegments and requiredElements." },
    { key: "timeoutSeconds", label: "AS2 HTTP timeout (seconds)", help: "The phase timeout for AS2 Send, from 1 to 120 seconds." },
  ],
  smtp: [
    { key: "host", label: "SMTP host", help: "Mail server host name, for example smtp.example.com." },
    { key: "security", label: "Security", options: ["starttls", "ssl", "none"], help: "starttls upgrades port 587, ssl is implicit TLS on port 465. none is only for local relays and refuses credentials." },
    { key: "port", label: "Port", help: "Blank uses 587 for starttls, 465 for ssl and 25 for none." },
    { key: "username", label: "Username", help: "Optional SMTP AUTH user name." },
    { key: "password", label: "Password", password: true, help: "Bind a protected environment property. Never shown in outputs or logs." },
    { key: "fromAddress", label: "Default sender address", help: "Used when Send Email has no From address." },
    { key: "verifyTls", label: "Verify server certificate", options: ["true", "false"], help: "Keep true in production. false accepts any certificate and host name." },
    { key: "caFile", label: "CA bundle (PEM)", help: "Optional extra trust roots for a private mail server certificate." },
    { key: "timeoutSeconds", label: "Timeout (seconds)", help: "Connection and command timeout. Defaults to 30." },
    { key: "localHostname", label: "EHLO host name", help: "Optional name announced in EHLO. Defaults to this machine's host name." },
  ],
  imap: [
    { key: "host", label: "IMAP host", help: "Mail server host name, for example imap.example.com." },
    { key: "security", label: "Security", options: ["ssl", "starttls"], help: "ssl is implicit TLS on port 993. starttls upgrades port 143." },
    { key: "port", label: "Port", help: "Blank uses 993 for ssl and 143 for starttls." },
    { key: "username", label: "Username", help: "Mailbox user name." },
    { key: "password", label: "Password", password: true, help: "Bind a protected environment property. Never shown in outputs or logs." },
    { key: "verifyTls", label: "Verify server certificate", options: ["true", "false"], help: "Keep true in production. false accepts any certificate and host name." },
    { key: "caFile", label: "CA bundle (PEM)", help: "Optional extra trust roots for a private mail server certificate." },
    { key: "timeoutSeconds", label: "Timeout (seconds)", help: "Connection and command timeout. Defaults to 30." },
  ],
  ldap: [
    { key: "url", label: "Directory URL", help: "ldaps://dc1.example.com:636, or ldap://dc1.example.com:389 with StartTLS." },
    { key: "startTls", label: "Use StartTLS for ldap://", options: ["true", "false"], help: "Required for ldap:// URLs. Plaintext binds are refused." },
    { key: "bindDn", label: "Bind DN or user", help: "Service account DN, or user@domain for Active Directory. Blank binds anonymously." },
    { key: "bindPassword", label: "Bind password", password: true, help: "Bind a protected environment property. Never shown in outputs or logs." },
    { key: "baseDn", label: "Default base DN", help: "Used when LDAP Search has no base DN, for example dc=example,dc=com." },
    { key: "verifyTls", label: "Verify server certificate", options: ["true", "false"], help: "Keep true in production. false accepts any certificate." },
    { key: "caFile", label: "CA bundle (PEM)", help: "Optional trust roots for an internal directory CA." },
    { key: "timeoutSeconds", label: "Timeout (seconds)", help: "Connection and operation timeout. Defaults to 10." },
  ],
  jdbc: [
    { key: "driver", label: "Database", options: ["sqlite", "postgresql", "mysql", "mariadb", "sqlserver", "oracle", "db2", "snowflake", "databricks"] },
    { key: "connectionMode", label: "Connection runtime", options: ["jdbc", "python"], when: (config: any) => ["sqlserver", "mssql", "oracle"].includes(config.driver) },
    { key: "driverDirectory", label: "JDBC driver JAR directory", placeholder: "Blank uses the MINA driver directory", when: (config: any) => ["sqlserver", "mssql", "oracle"].includes(config.driver) && config.connectionMode !== "python" },
    { key: "driverClass", label: "JDBC driver class (blank = vendor default)", when: (config: any) => ["sqlserver", "mssql", "oracle"].includes(config.driver) && config.connectionMode !== "python" },
    { key: "url", label: "JDBC URL", placeholder: "Optional. Blank uses Host, Port and Database name",
      help: (config: any) => config.driver === "postgresql" && config.url && config.host ? "This URL is used. Host, Port and Database name are ignored until it is blank." : undefined }, { key: "host", label: "Host" }, { key: "port", label: "Port" },
    { key: "database", label: "Database name" }, { key: "schema", label: "Schema" },
    { key: "postgresSslMode", label: "PostgreSQL TLS mode", options: ["", "disable", "allow", "prefer", "require", "verify-ca", "verify-full"], when: (config: any) => config.driver === "postgresql" },
    { key: "postgresSslRootCert", label: "PostgreSQL trusted root certificate", when: (config: any) => config.driver === "postgresql" },
    { key: "username", label: "Username" }, { key: "password", label: "Password", password: true },
    { key: "odbcDriver", label: "SQL Server ODBC driver (legacy Python mode)", when: (config: any) => ["sqlserver", "mssql"].includes(config.driver) && config.connectionMode === "python" },
    { key: "authentication", label: "SQL Server authentication", options: ["SQL Server Authentication", "Windows Integrated"], when: (config: any) => ["sqlserver", "mssql"].includes(config.driver) },
    { key: "encrypt", label: "Encrypt SQL Server connection", options: ["true", "false"], when: (config: any) => ["sqlserver", "mssql"].includes(config.driver) },
    { key: "trustServerCertificate", label: "Trust SQL Server certificate", options: ["false", "true"], when: (config: any) => ["sqlserver", "mssql"].includes(config.driver) },
    { key: "serviceName", label: "Oracle service name", when: (config: any) => config.driver === "oracle" },
    { key: "sid", label: "Oracle SID (when service name is not used)", when: (config: any) => config.driver === "oracle" },
    { key: "sslMode", label: "MySQL/MariaDB TLS mode (blank = PREFERRED, or VERIFY_IDENTITY with a CA file)", options: ["", "DISABLED", "PREFERRED", "REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY"], when: (config: any) => ["mysql", "mariadb"].includes(config.driver) },
    { key: "sslCaFile", label: "MySQL/MariaDB CA certificate file", when: (config: any) => ["mysql", "mariadb"].includes(config.driver) },
    { key: "readTimeoutSeconds", label: "MySQL/MariaDB read timeout (seconds)", when: (config: any) => ["mysql", "mariadb"].includes(config.driver) },
    { key: "writeTimeoutSeconds", label: "MySQL/MariaDB write timeout (seconds)", when: (config: any) => ["mysql", "mariadb"].includes(config.driver) },
    { key: "serverHostname", label: "Databricks server hostname", when: (config: any) => config.driver === "databricks" },
    { key: "httpPath", label: "Databricks HTTP path", when: (config: any) => config.driver === "databricks" },
    { key: "authentication", label: "Databricks authentication", options: ["Personal Access Token", "OAuth M2M", "OAuth U2M"], when: (config: any) => config.driver === "databricks" },
    { key: "accessToken", label: "Databricks access token", password: true, when: (config: any) => config.driver === "databricks" && config.authentication === "Personal Access Token" },
    { key: "clientId", label: "Databricks OAuth client ID", when: (config: any) => config.driver === "databricks" && config.authentication === "OAuth M2M" },
    { key: "clientSecret", label: "Databricks OAuth client secret", password: true, when: (config: any) => config.driver === "databricks" && config.authentication === "OAuth M2M" },
    { key: "catalog", label: "Databricks catalog", when: (config: any) => config.driver === "databricks" },
    { key: "useCloudFetch", label: "Databricks CloudFetch", options: ["true", "false"], when: (config: any) => config.driver === "databricks" },
    { key: "transactionIsolation", label: "Transaction isolation (blank = database default)", options: ["", "READ UNCOMMITTED", "READ COMMITTED", "REPEATABLE READ", "SERIALIZABLE"], when: (config: any) => ["postgresql", "mysql", "mariadb", "sqlserver", "mssql", "oracle"].includes(config.driver),
      help: (config: any) => config.driver === "oracle" ? "Oracle supports READ COMMITTED and SERIALIZABLE." : undefined },
    { key: "timeoutSeconds", label: "Connection timeout (seconds)" },
    { key: "minimumPoolSize", label: "Minimum pool size", when: (config: any) => config.driver !== "sqlite" },
    { key: "maximumPoolSize", label: "Maximum pool size (0 = sign in for every statement)", when: (config: any) => config.driver !== "sqlite" },
  ],
  snowflake: [
    { key: "mode", label: "Runtime mode", options: ["external", "mock"] },
    { key: "authenticationType", label: "Authentication type", options: ["Username/Password", "Federated Authentication and SSO", "OAuth", "Key Pair Authentication"] },
    { key: "provider", label: "Authentication provider", options: ["Snowflake", "Okta"] },
    { key: "account", label: "Account [account.region.platform]" },
    { key: "username", label: "Snowflake username" }, { key: "password", label: "Snowflake password", password: true, when: (config: any) => config.authenticationType === "Username/Password" },
    { key: "oktaTokenEndpoint", label: "Okta token endpoint", when: (config: any) => config.authenticationType === "OAuth" && config.provider === "Okta" },
    { key: "oktaUsername", label: "Okta username", when: (config: any) => config.authenticationType === "Federated Authentication and SSO" && config.provider === "Okta" },
    { key: "oktaPassword", label: "Okta password", password: true, when: (config: any) => config.authenticationType === "Federated Authentication and SSO" && config.provider === "Okta" },
    { key: "oktaEndpointUrl", label: "Okta endpoint URL", when: (config: any) => config.authenticationType === "Federated Authentication and SSO" && config.provider === "Okta" },
    { key: "clientId", label: "OAuth client ID", when: (config: any) => config.authenticationType === "OAuth" }, { key: "clientSecret", label: "OAuth client secret", password: true, when: (config: any) => config.authenticationType === "OAuth" },
    { key: "scope", label: "OAuth scope [session:role:<role>]", when: (config: any) => config.authenticationType === "OAuth" }, { key: "authorizationCode", label: "Authorization code", password: true, when: (config: any) => config.authenticationType === "OAuth" && config.provider === "Snowflake" },
    { key: "redirectUri", label: "OAuth redirect URI", when: (config: any) => config.authenticationType === "OAuth" && config.provider === "Snowflake" }, { key: "accessToken", label: "OAuth access token", password: true, when: (config: any) => config.authenticationType === "OAuth" },
    { key: "privateKeyFile", label: "Private key file", when: (config: any) => config.authenticationType === "Key Pair Authentication" }, { key: "privateKeyPassphrase", label: "Private key passphrase", password: true, when: (config: any) => config.authenticationType === "Key Pair Authentication" },
    { key: "loginTimeoutSeconds", label: "Login timeout (seconds)" },
    { key: "warehouse", label: "Warehouse" }, { key: "database", label: "Default database" }, { key: "schema", label: "Default schema" },
    { key: "role", label: "Default role" }, { key: "otherProperties", label: "Other properties [Name=Value;]" },
    { key: "minimumConnections", label: "Minimum connections" }, { key: "maximumConnections", label: "Maximum connections" },
    { key: "maximumConnectionWaitSeconds", label: "Maximum connection wait (seconds)" }, { key: "serviceThreads", label: "Service number of threads" },
  ],
  amqp: [
    { key: "brokerType", label: "Broker type", options: ["Qpid-1-0", "RabbitMQ", "ActiveMQ-1-0", "AzureSB-1-0", "AMQ-1-0", "ActiveMQ-Artemis-1-0"] },
    { key: "amqpVersion", label: "AMQP version", options: ["AMQP-0-9-1", "AMQP-1-0"], when: (config: any) => config.brokerType === "RabbitMQ" },
    { key: "hostPort", label: "Host:Port (comma-separated for failover)", required: true, when: (config: any) => config.brokerType !== "AzureSB-1-0" },
    { key: "virtualHost", label: "Virtual host", when: (config: any) => ["RabbitMQ", "Qpid-1-0"].includes(config.brokerType) },
    { key: "username", label: "Username", when: (config: any) => config.brokerType !== "AzureSB-1-0" },
    { key: "password", label: "Password", password: true, when: (config: any) => config.brokerType !== "AzureSB-1-0" },
    { key: "clientId", label: "Client ID", when: (config: any) => !["RabbitMQ", "AzureSB-1-0"].includes(config.brokerType) },
    { key: "authenticationType", label: "Azure authentication", options: ["SAS", "OAuth", "ManagedIdentity"], when: (config: any) => config.brokerType === "AzureSB-1-0" },
    { key: "connectionString", label: "Azure Service Bus endpoint / connection string", required: true, when: (config: any) => config.brokerType === "AzureSB-1-0" },
    { key: "tenantId", label: "Azure tenant ID", required: true, when: (config: any) => config.brokerType === "AzureSB-1-0" && config.authenticationType === "OAuth" },
    { key: "azureClientId", label: "Azure application/client ID", required: (config: any) => config.authenticationType === "OAuth", when: (config: any) => config.brokerType === "AzureSB-1-0" && ["OAuth", "ManagedIdentity"].includes(config.authenticationType) },
    { key: "clientSecret", label: "Azure client secret", required: true, password: true, when: (config: any) => config.brokerType === "AzureSB-1-0" && config.authenticationType === "OAuth" },
    { key: "sharedAccessKeyName", label: "Shared access key name", when: (config: any) => config.brokerType === "AzureSB-1-0" && config.authenticationType === "SAS" },
    { key: "sharedAccessKey", label: "Shared access key", password: true, when: (config: any) => config.brokerType === "AzureSB-1-0" && config.authenticationType === "SAS" },
    { key: "entityType", label: "Default entity type", options: ["Queue", "Topic"], when: (config: any) => config.brokerType === "AzureSB-1-0" },
    { key: "entityName", label: "Default entity name", when: (config: any) => config.brokerType === "AzureSB-1-0" },
    { key: "entitySubscriberName", label: "Default subscription", when: (config: any) => config.brokerType === "AzureSB-1-0" && config.entityType === "Topic" },
    { key: "connectionTimeoutMsec", label: "Connection timeout (msec)" },
    { key: "sessionCount", label: "RabbitMQ session count (1-20)", when: (config: any) => config.brokerType === "RabbitMQ" },
    { key: "idleTimeoutMsec", label: "Idle timeout (msec)", when: (config: any) => config.brokerType === "RabbitMQ" && config.amqpVersion === "AMQP-1-0" },
    { key: "connectionRecovery", label: "Connection recovery", options: ["true", "false"] },
    { key: "retryIntervalMsec", label: "Retry interval (msec)", when: (config: any) => config.brokerType !== "RabbitMQ" },
    { key: "retryAttempts", label: "Retry attempts", when: (config: any) => config.brokerType !== "RabbitMQ" },
    { key: "networkRecoveryIntervalMsec", label: "RabbitMQ recovery interval (msec)", when: (config: any) => config.brokerType === "RabbitMQ" },
    { key: "sslEnabled", label: "SSL confidentiality", options: ["false", "true"] },
    { key: "caFile", label: "Trusted CA file", when: amqpTlsEnabled },
    { key: "clientCertificateFile", label: "Client certificate", when: amqpTlsEnabled },
    { key: "clientKeyFile", label: "Client private key", when: amqpTlsEnabled },
    { key: "clientKeyPassword", label: "Private key password", password: true, when: amqpTlsEnabled },
  ],
  http: [
    { key: "connectorMode", label: "Connection role", options: ["client", "server", "both"], help: (config: any) => config.connectorMode === "both" ? "An older connection that serves listeners and also calls other systems. It keeps working. New connections have one role." : "" },
    { key: "openApiDocument", label: "MINA API Blueprint contract (JSON / YAML)", multiline: true, help: "API Blueprint stores one validated contract on this dedicated server connection. Operation tasks select their operation IDs. Re-import when adding operations; editing a contract does not replace existing business mappings.", when: (config: any) => !!config.apiBlueprintId },
    { key: "scheme", label: "Protocol", options: ["http", "https"] },
    { key: "host", label: "Default host" },
    { key: "port", label: "Default port" },
    { key: "basePath", label: "Base path" },
    { key: "apiDocsEnabled", label: "Host Swagger documentation", options: ["true", "false"], help: "Serve browser API documentation at /_mina/docs, the OpenAPI document at /_mina/openapi.json, and a downloadable Postman collection at /_mina/postman.json. Enabled by default for HTTP and REST listeners; /_mina is reserved while enabled.", when: (config: any) => config.connectorMode !== "client" },
    { key: "apiDocsAccess", label: "API documentation access", options: ["authenticated", "public"], help: "Authenticated documentation uses the listener's configured authentication for its OpenAPI document and Postman download. Public exposes those documents without credentials. API operations always retain their own authentication.", when: (config: any) => config.connectorMode !== "client" },
    { key: "apiPublicBaseUrl", label: "Public API base URL", help: "Optional externally reachable HTTP or HTTPS URL, including a gateway prefix. Used by generated API clients. Run and Debug show the live listener address separately. Do not include credentials, query strings, or fragments.", when: (config: any) => config.connectorMode !== "client" },
    { key: "baseUrl", label: "Outbound base URL", when: (config: any) => config.connectorMode !== "server" },
    { key: "httpVersion", label: "HTTP protocol version", options: ["1.1", "2", "3"] },
    { key: "authentication", label: "Authentication", options: ["None", "Basic", "Digest", "NTLM", "Bearer", "OAuth2", "JWT", "HMAC", "API Key", "AWS Signature V4", "LDAP", "Certificate"] },
    { key: "username", label: "Username", when: (config: any) => ["Basic", "Digest", "NTLM"].includes(config.authentication) },
    { key: "password", label: "Password", password: true, when: (config: any) => ["Basic", "Digest", "NTLM"].includes(config.authentication) },
    { key: "nonPreemptiveAuthentication", label:"Non-preemptive Basic authentication", options:["false","true"], when:(config:any)=>config.authentication === "Basic" && config.connectorMode !== "server" },
    { key: "bearerToken", label: "Bearer access token", password: true, when: (config: any) => ["Bearer"].includes(config.authentication) },
    { key: "defaultConfidentiality", label: "Default confidentiality / system trust", options: ["false", "true"], help: "Require HTTPS, verify the provider certificate and hostname, and use system trust plus any configured trusted roots. A separate client certificate is needed only when the provider requires mutual TLS.", when: (config: any) => config.connectorMode !== "server" },
    { key: "confidentiality", label: "Custom confidentiality", options: ["false", "true"] },
    { key: "tlsEnabled", label: "Enable TLS", options: ["false", "true"] },
    { key: "verifyTls", label: "Verify server certificate and hostname", options: ["true", "false"], when: (config: any) => config.connectorMode !== "server" },
    { key: "tlsVersion", label: "Minimum TLS version", options: ["TLSv1.2", "TLSv1.3"] },
    { key: "maximumTlsVersion", label: "Maximum TLS version", options: ["", "TLSv1.2", "TLSv1.3"] },
    { key: "cipherSuites", label: "TLS 1.2 cipher list" },
    { key: "trustedCertificateFolder", label: "Trusted root certificate folder (chain certificates optional)", placeholder: "Folder path or ${properties.connections.http.trustedCertificateFolder}", help: "Place trusted root CA certificates in this folder. Intermediates are optional: the provider normally sends them during TLS negotiation. Do not copy the provider leaf certificate or private keys into the folder. A provider that omits an intermediate must correct its chain or supply the optional intermediate." },
    { key: "trustStoreType", label: "Trust store format", options: ["PEM", "PKCS12", "JKS"] },
    { key: "trustStoreFile", label: "Trust store / CA certificate path" },
    { key: "trustStorePassword", label: "Trust store password", password: true },
    { key: "identityStoreType", label: "Identity store format", options: ["PKCS12", "JKS"] },
    { key: "identityStoreFile", label: "Identity store path" },
    { key: "identityStorePassword", label: "Identity store password", password: true },
    { key: "keyAlias", label: "Identity key alias (JKS)" },
    { key: "certificateFile", label: "PEM certificate chain path" },
    { key: "privateKeyFile", label: "PEM private key path" },
    { key: "privateKeyPassword", label: "PEM private key password", password: true },
    { key: "clientAuthentication", label: "Inbound client certificates", options: ["none", "optional", "required"], when: (config: any) => config.connectorMode !== "client" },
    { key: "crlFile", label: "PEM certificate revocation list" },
    { key: "connectionTimeoutMs", label: "Connection timeout (ms; 0 unlimited)", when: (config: any) => config.connectorMode !== "server" },
    { key: "socketTimeoutMs", label: "Socket / read timeout (ms; 0 unlimited)", when: (config: any) => config.connectorMode !== "server" },
    { key: "writeTimeoutMs", label: "Write timeout (ms; 0 unlimited)", when: (config: any) => config.connectorMode !== "server" },
    { key: "poolTimeoutMs", label: "Connection pool wait timeout (ms; 0 unlimited)", when: (config: any) => config.connectorMode !== "server" },
    { key: "maximumTotalConnections", label: "Maximum total client connections", when: (config: any) => config.connectorMode !== "server" },
    { key: "maximumConnectionsPerHost", label: "Maximum client connections per host", when: (config: any) => config.connectorMode !== "server" },
    { key: "disableConnectionPooling", label: "Disable client pooling", options: ["false", "true"], when: (config: any) => config.connectorMode !== "server" },
    { key: "usePersistentConnections", label: "Persistent connections", options: ["true", "false"] },
    { key: "idleConnectionTimeoutMs", label: "Idle connection timeout (ms)" },
    { key: "followRedirects", label: "Follow redirects", options: ["false", "true"], when: (config: any) => config.connectorMode !== "server" },
    { key: "retryCount", label: "Connection retry count", when: (config: any) => config.connectorMode !== "server" },
    { key: "retryDelayMs", label: "Connection retry delay (ms)", when: (config: any) => config.connectorMode !== "server" },
    { key: "retryStatusCodes", label: "Retry response status codes", placeholder: "429,502,503,504", help: "Comma-separated HTTP statuses eligible for bounded retries. Disabled when empty. Non-idempotent methods require an Idempotency-Key or the explicit retry override.", when: (config: any) => config.connectorMode !== "server" },
    { key: "maxRetryDelayMs", label: "Maximum retry delay (ms)", help: "Caps exponential backoff and Retry-After waits. All attempts share the activity timeout budget.", when: (config: any) => config.connectorMode !== "server" },
    { key: "retryJitter", label: "Randomize retry backoff", options: ["true", "false"], help: "Spread simultaneous retries using bounded random backoff to reduce load spikes.", when: (config: any) => config.connectorMode !== "server" },
    { key: "respectRetryAfter", label: "Respect Retry-After", options: ["true", "false"], help: "Honor a server retry delay or HTTP date, bounded by Maximum retry delay and the remaining activity budget.", when: (config: any) => config.connectorMode !== "server" },
    { key: "retryNonIdempotent", label: "Allow retries of non-idempotent methods", options: ["false", "true"], help: "Enable only when the downstream operation safely deduplicates repeated POST/PATCH calls. Prefer a mapped Idempotency-Key.", when: (config: any) => config.connectorMode !== "server" },
    { key: "circuitFailureThreshold", label: "Circuit breaker failures (0 disabled)", help: "Consecutive connectivity/server failures before opening this runtime's outbound circuit. A half-open probe tests recovery.", when: (config: any) => config.connectorMode !== "server" },
    { key: "circuitResetSeconds", label: "Circuit recovery delay (seconds)", help: "Wait before permitting one half-open probe. Success closes the circuit; failure reopens it.", when: (config: any) => config.connectorMode !== "server" },
    { key: "backupUrls", label: "Backup base URLs", multiline: true, placeholder: "https://backup.example.com/api", help: "One URL per line. When the base URL cannot be reached or answers with a failover status, the request goes to the next URL and the failed one is left out for a while. POST and PATCH are repeated only when the endpoint was not reached, with an Idempotency-Key, or with the retry override. Every URL receives the same credentials.", when: (config: any) => config.connectorMode !== "server" },
    { key: "loadBalancing", label: "Endpoint selection", options: ["failover", "round_robin"], help: "failover uses the base URL whenever it works. round_robin takes the base URL and backup URLs in turn.", when: (config: any) => config.connectorMode !== "server" && Boolean(config.backupUrls) },
    { key: "failoverStatusCodes", label: "Failover status codes", placeholder: "502,503,504", help: "Comma-separated HTTP statuses that count as a failed endpoint. Defaults to 502,503,504.", when: (config: any) => config.connectorMode !== "server" && Boolean(config.backupUrls) },
    { key: "suspendSeconds", label: "First suspension (seconds)", placeholder: "30", help: "How long a failed endpoint is left out. Defaults to 30.", when: (config: any) => config.connectorMode !== "server" && Boolean(config.backupUrls) },
    { key: "suspendFactor", label: "Suspension growth factor", placeholder: "2", help: "Every further failure multiplies the suspension by this number. Defaults to 2.", when: (config: any) => config.connectorMode !== "server" && Boolean(config.backupUrls) },
    { key: "suspendMaximumSeconds", label: "Longest suspension (seconds)", placeholder: "600", help: "Upper limit of the suspension. Defaults to 600.", when: (config: any) => config.connectorMode !== "server" && Boolean(config.backupUrls) },
    { key: "corsAllowedOrigins", label: "Allowed browser origins", help: "Space/comma-separated exact origins. Empty disables CORS. Wildcard cannot be combined with credentialed requests.", when: (config: any) => config.connectorMode !== "client" },
    { key: "corsAllowCredentials", label: "Allow credentialed CORS", options: ["false", "true"], help: "Permit browser credentials only for explicitly listed origins; never combine with a wildcard origin.", when: (config: any) => config.connectorMode !== "client" },
    { key: "corsAllowedHeaders", label: "Allowed CORS request headers", help: "Comma-separated header names permitted by preflight. Defaults to content-type and authorization.", when: (config: any) => config.connectorMode !== "client" },
    { key: "corsExposeHeaders", label: "Response headers exposed to browsers", help: "Comma-separated response header names that browser code may read.", when: (config: any) => config.connectorMode !== "client" },
    { key: "corsMaxAgeSeconds", label: "CORS preflight cache (seconds)", help: "Browser preflight cache duration, bounded to 86400 seconds. Default 600.", when: (config: any) => config.connectorMode !== "client" },
    { key: "rateLimitRequests", label: "Requests per client/window (0 disabled)", help: "Fixed-window limit keyed by the actual remote IP and listener route. Excess requests return 429 with Retry-After.", when: (config: any) => config.connectorMode !== "client" },
    { key: "rateLimitWindowSeconds", label: "Rate limit window (seconds)", help: "Window duration for per-client throttling. Use Redis policy storage when limits must span replicas.", when: (config: any) => config.connectorMode !== "client" },
    { key: "policyStore", label: "Replay protection / rate limit storage", options: ["memory", "redis"], help: "Memory applies within one runtime. Redis uses atomic counters and nonce claims across replicas and fails closed if unavailable.", when: (config: any) => config.connectorMode !== "client" },
    { key: "policyRedisUrl", label: "Redis policy connection URL", password: true, help: "Property-bound redis:// or rediss:// connection URL. Use rediss:// for encrypted connections and protect credentials.", when: (config: any) => config.policyStore === "redis" },
    { key: "policyTimeoutSeconds", label: "Redis policy timeout (seconds)", help: "Bound Redis connection and socket waits. Default 3 seconds; failures reject protected requests with 503.", when: (config: any) => config.policyStore === "redis" },
    { key: "requestBodyMode", label: "Inbound body storage", options: ["memory", "file"], help: "File mode streams uploads to a temporary file; mappings receive fileName/size. The file is removed after the request flow finishes. Schema body validation requires memory mode.", when: (config: any) => config.connectorMode !== "client" },
    { key: "uploadDirectory", label: "Temporary upload directory", help: "Existing writable runtime directory for file-backed request bodies. Uploaded files are automatically cleaned on completion, failure and disconnect.", when: (config: any) => config.requestBodyMode === "file" },
    { key: "compressRequest", label: "Compress request bodies (gzip)", options: ["false", "true"], help: "Enable only when the endpoint accepts Content-Encoding: gzip. Streamed files cannot be compressed.", when: (config: any) => config.connectorMode !== "server" },
    { key: "compressResponses", label: "Compress responses (gzip)", options: ["false", "true"], help: "Compresses text, JSON and XML responses of 1 KB or more for callers that accept gzip.", when: (config: any) => config.connectorMode !== "client" },
    { key: "enableCookies", label: "Accept and resend cookies", options: ["false", "true"], when: (config: any) => config.connectorMode !== "server" },
    { key: "headers", label: "Default headers JSON", multiline: true, when: (config: any) => config.connectorMode !== "server" },
    { key: "query", label: "Default query parameters JSON", multiline: true, when: (config: any) => config.connectorMode !== "server" },
    { key: "proxyUrl", label: "Proxy URL", when: (config: any) => config.connectorMode !== "server" },
    { key: "proxyHost", label: "Proxy host", when: (config: any) => config.connectorMode !== "server" },
    { key: "proxyPort", label: "Proxy port", when: (config: any) => config.connectorMode !== "server" },
    { key: "proxyUsername", label: "Proxy username", when: (config: any) => config.connectorMode !== "server" },
    { key: "proxyPassword", label: "Proxy password", password: true, when: (config: any) => config.connectorMode !== "server" },
    { key: "minimumQtpThreads", label: "Minimum QTP-equivalent authentication workers", when: (config: any) => config.connectorMode !== "client" },
    { key: "maximumQtpThreads", label: "Maximum HTTP workers / concurrent executions", when: (config: any) => config.connectorMode !== "client" },
    { key: "maxQueueSize", label: "Maximum queued HTTP connections", when: (config: any) => config.connectorMode !== "client" },
    { key: "queueTimeoutMs", label: "Execution queue timeout (ms)", when: (config: any) => config.connectorMode !== "client" },
    { key: "acceptQueueSize", label: "Socket accept backlog", when: (config: any) => config.connectorMode !== "client" },
    { key: "readTimeoutMs", label: "Inbound read timeout (ms)", when: (config: any) => config.connectorMode !== "client" },
    { key: "maxHeaderBytes", label: "Maximum request header bytes", when: (config: any) => config.connectorMode !== "client" },
    { key: "maxRequestBodyBytes", label: "Maximum request body bytes" },
    { key: "maxResponseBodyBytes", label: "Maximum response body bytes" },
    { key: "allowedIps", label: "Allowed client IPs / CIDRs", when: (config: any) => config.connectorMode !== "client" },
    { key: "openApiApiKeySecrets", label: "OpenAPI API key secrets", password: true, when: (config: any) => config.connectorMode !== "client" },
    { key: "trustedProxyCidrs", label: "Trusted proxy IPs / CIDRs", when: (config: any) => config.connectorMode !== "client" },
    { key: "httpErrorFormat", label: "Listener error response format", options: ["json", "problem"], when: (config: any) => config.connectorMode !== "client" },
    { key: "conditionalResponses", label: "Conditional GET and HEAD", options: ["false", "true"], when: (config: any) => config.connectorMode !== "client" },
    { key: "fileByteRanges", label: "File byte-range downloads", options: ["false", "true"], when: (config: any) => config.connectorMode !== "client" },
    { key: "propagateTraceContext", label: "Propagate HTTP trace context", options: ["false", "true"] },
    { key: "sharedHttpCache", label: "Shared public response cache", options: ["false", "true"], when: (config: any) => config.connectorMode !== "server" },
    { key: "callbackAllowedOrigins", label: "Allowed callback HTTPS origins", when: (config: any) => config.connectorMode !== "server" },
    { key: "activityTimeoutSeconds", label: "Total activity / listener timeout (seconds)" },
    { key: "oauthGrantType", label: "OAuth2 grant", options: ["client_credentials", "password", "authorization_code", "refresh_token"], when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthTokenUrl", label: "OAuth2 token URL", when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthClientId", label: "OAuth2 client ID", when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthClientSecret", label: "OAuth2 client secret", password: true, when: (config: any) => config.authentication === "OAuth2" && config.oauthClientAuthentication !== "private_key_jwt" },
    { key: "oauthClientAuthentication", label: "OAuth2 client authentication", options: ["basic", "body", "private_key_jwt"], when: (config: any) => config.authentication === "OAuth2" },
    { key: "oauthClientPrivateKeyFile", label: "OAuth client signing key file", required: true, when: (config: any) => config.authentication === "OAuth2" && config.oauthClientAuthentication === "private_key_jwt" },
    { key: "oauthClientAssertionAlgorithm", label: "OAuth client assertion algorithm", options: ["RS256", "RS384", "RS512", "ES256", "ES384", "ES512"], when: (config: any) => config.authentication === "OAuth2" && config.oauthClientAuthentication === "private_key_jwt" },
    { key: "oauthClientAssertionKeyId", label: "OAuth client assertion key ID", when: (config: any) => config.authentication === "OAuth2" && config.oauthClientAuthentication === "private_key_jwt" },
    { key: "oauthUsername", label: "OAuth2 user name", required: true, when: (config: any) => config.authentication === "OAuth2" && config.oauthGrantType === "password" },
    { key: "oauthPassword", label: "OAuth2 user password", password: true, required: true, when: (config: any) => config.authentication === "OAuth2" && config.oauthGrantType === "password" },
    { key: "oauthAudience", label: "OAuth2 audience", help: "API identifier that some providers need to issue a token, for example Auth0.", when: (config: any) => config.authentication === "OAuth2" && config.connectorMode !== "server" },
    { key: "oauthResource", label: "OAuth2 resource", help: "Resource identifier for providers that use the resource parameter instead of an audience.", when: (config: any) => config.authentication === "OAuth2" && config.connectorMode !== "server" },
    { key: "oauthScope", label: "OAuth2 scopes", when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthAuthorizationCode", label: "OAuth2 authorization code", password: true, when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthRedirectUri", label: "OAuth2 redirect URI", when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthCodeVerifier", label: "OAuth2 PKCE verifier", password: true, when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthRefreshToken", label: "OAuth2 refresh token", password: true, when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthTimeoutSeconds", label: "OAuth2 endpoint timeout (seconds)", when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthIntrospectionUrl", label: "OAuth2 inbound token introspection URL", when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "oauthRequiredScopes", label: "Required inbound OAuth2 scopes", when: (config: any) => ["OAuth2"].includes(config.authentication) },
    { key: "jwtToken", label: "Outbound preissued JWT", password: true, when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtAlgorithm", label: "JWT signature algorithm", options: ["HS256", "HS384", "HS512", "RS256", "RS384", "RS512", "ES256", "ES384"], when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtSecret", label: "JWT HMAC secret", password: true, when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtPrivateKeyFile", label: "JWT signing private key path", when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtPublicKeyFile", label: "JWT verification public key path", when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtJwksUrl", label: "JWT verification JWKS URL (HTTPS)", help: "Trusted issuer's explicit HTTPS JWKS endpoint for RSA/EC verification. Tokens never select the URL. Configure the expected issuer, audience and asymmetric algorithm.", when: (config: any) => config.authentication === "JWT" && config.connectorMode !== "client" },
    { key: "jwtJwksCacheSeconds", label: "JWKS cache lifetime (seconds)", help: "Lifetime of verified discovery keys before refresh. Default 300 seconds. Expired cache does not bypass verification on discovery failure.", when: (config: any) => config.authentication === "JWT" && !!config.jwtJwksUrl },
    { key: "jwtJwksRefreshSeconds", label: "JWKS refresh cooldown (seconds)", help: "Minimum interval between unknown-key refreshes; limits discovery traffic from attacker-controlled key IDs. Default 10 seconds.", when: (config: any) => config.authentication === "JWT" && !!config.jwtJwksUrl },
    { key: "jwtJwksTimeoutSeconds", label: "JWKS fetch timeout (seconds)", help: "Maximum wait for key discovery. Default 5 seconds. Responses are bounded to 1 MiB and 128 keys.", when: (config: any) => config.authentication === "JWT" && !!config.jwtJwksUrl },
    { key: "jwtIssuer", label: "JWT issuer", when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtAudience", label: "JWT audience", when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtRequiredScopes", label: "Required inbound JWT scopes", help: "Space-separated scopes that the scope or scp claim must contain. A token without them receives 403.", when: (config: any) => config.authentication === "JWT" && config.connectorMode !== "client" },
    { key: "jwtClaims", label: "Outbound JWT claims JSON", multiline: true, when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtLifetimeSeconds", label: "JWT lifetime (seconds)", when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "jwtClockSkewSeconds", label: "JWT clock skew (seconds)", when: (config: any) => ["JWT"].includes(config.authentication) },
    { key: "apiKeyLocation", label: "API key location", options: ["header", "query", "cookie"], help: "Where the key travels. Prefer a header: query strings are often written to access logs.", when: (config: any) => config.authentication === "API Key" },
    { key: "apiKeyName", label: "API key name", placeholder: "X-API-Key", help: "Name of the header, query parameter or cookie.", when: (config: any) => config.authentication === "API Key" },
    { key: "apiKeySecret", label: "API key", password: true, required: true, when: (config: any) => config.authentication === "API Key" },
    { key: "awsRegion", label: "AWS region", placeholder: "eu-west-1", required: true, when: (config: any) => config.authentication === "AWS Signature V4" },
    { key: "awsService", label: "AWS service name", placeholder: "execute-api", required: true, help: "Signing name of the service, such as execute-api, s3, es or lambda.", when: (config: any) => config.authentication === "AWS Signature V4" },
    { key: "awsAccessKeyId", label: "AWS access key ID", required: true, when: (config: any) => config.authentication === "AWS Signature V4" },
    { key: "awsSecretAccessKey", label: "AWS secret access key", password: true, required: true, when: (config: any) => config.authentication === "AWS Signature V4" },
    { key: "awsSessionToken", label: "AWS session token", password: true, help: "Only for temporary credentials.", when: (config: any) => config.authentication === "AWS Signature V4" },
    { key: "hmacAlgorithm", label: "Request HMAC algorithm", options: ["SHA256", "SHA384", "SHA512"], when: (config: any) => ["HMAC"].includes(config.authentication) },
    { key: "hmacKeyId", label: "Request HMAC key ID", when: (config: any) => ["HMAC"].includes(config.authentication) },
    { key: "hmacSecret", label: "Request HMAC secret", password: true, when: (config: any) => ["HMAC"].includes(config.authentication) },
    { key: "hmacClockSkewSeconds", label: "Request HMAC clock skew (seconds)", when: (config: any) => ["HMAC"].includes(config.authentication) },
    { key: "ldapUrl", label: "LDAP / LDAPS URL", when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapStartTls", label: "Require LDAP StartTLS", options: ["true", "false"], when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapCaFile", label: "LDAP trusted CA PEM path", when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapTimeoutSeconds", label: "LDAP operation timeout (seconds)", when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapUserDnTemplate", label: "LDAP user DN template ({username})", when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapBindDn", label: "LDAP search bind DN", when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapBindPassword", label: "LDAP search bind password", password: true, when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapBaseDn", label: "LDAP user search base DN", when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapSearchFilter", label: "LDAP user filter ({username})", when: (config: any) => ["LDAP"].includes(config.authentication) },
    { key: "ldapRequiredGroup", label: "Required LDAP memberOf group DN", when: (config: any) => ["LDAP"].includes(config.authentication) },
  ],
  ftp: [
    { key: "tls", label: "Use verified TLS (FTPS)", options: ["true", "false"] },
    { key: "implicitTls", label: "Implicit TLS", options: ["true", "false"] },
    { key: "caFile", label: "Trusted CA bundle file" }, { key: "caDirectory", label: "Trusted CA directory" },
    { key: "certFile", label: "Client certificate file" }, { key: "keyFile", label: "Client private key file" },
    { key: "keyPassword", label: "Client private key password", password: true },
    { key: "host", label: "Host" }, { key: "port", label: "Port" }, { key: "username", label: "Username" },
    { key: "password", label: "Password", password: true }, { key: "workingDirectory", label: "Working directory" },
    { key: "passiveMode", label: "Passive mode", options: ["true", "false"] }, { key: "timeoutSeconds", label: "Timeout (seconds)" },
  ],
  sftp: [
    { key: "host", label: "Host" }, { key: "port", label: "Port" }, { key: "username", label: "Username" },
    { key: "password", label: "Password", password: true }, { key: "workingDirectory", label: "Working directory" },
    { key: "privateKeyFile", label: "Private key file" }, { key: "privateKeyPassphrase", label: "Private key passphrase", password: true },
    { key: "knownHostsFile", label: "Known hosts file" }, { key: "strictHostKeyChecking", label: "Strict host-key checking", options: ["true", "false"] },
    { key: "timeoutSeconds", label: "Timeout (seconds)" },
  ],
  ems: [
    { key: "serverUrl", label: "JMS connection URL", required: true, when: (config: any) => config.connectionFactoryType !== "JNDI", placeholder: "tcp://ems-host:7222" },
    { key: "driverDirectory", label: "EMS/JMS driver JAR directory", placeholder: "Blank uses C:\\ProgramData\\MINA Studio\\drivers\\jms" },
    { key: "connectionFactoryClass", label: "Native connection factory class", placeholder: "Fully qualified class name from your driver documentation", required: (config: any) => config.connectionFactoryType !== "JNDI" && config.mode !== "memory" },
    { key: "connectionFactoryType", label: "Connection factory type", options: ["Direct", "JNDI"] },
    { key: "messagingStyle", label: "Messaging style", options: ["Generic", "Queue/Topic"] },
    { key: "username", label: "Username", help: "Optional: blank credentials use provider/factory defaults. The provider may still require authentication." }, { key: "password", label: "Password", password: true, help: "Optional provider credential; explicit credentials are passed unchanged." },
    { key: "clientId", label: "Client ID", placeholder: "Generated automatically when blank", help: "Topic subscribers use it unchanged, and a durable subscriber needs it. Other activities add a suffix so that they can connect at the same time." },
    { key: "connectionFactory", label: "JNDI connection factory", required: true, when: (config: any) => config.connectionFactoryType === "JNDI", options: ["ConnectionFactory", "QueueConnectionFactory", "TopicConnectionFactory"] },
    { key: "queueConnectionFactory", label: "Queue connection factory", when: (config: any) => config.connectionFactoryType === "JNDI" && config.messagingStyle === "Queue/Topic" }, { key: "topicConnectionFactory", label: "Topic connection factory", when: (config: any) => config.connectionFactoryType === "JNDI" && config.messagingStyle === "Queue/Topic" },
    { key: "jndiContextFactory", label: "JNDI context factory", placeholder: "Fully qualified class name from your driver documentation", required: (config: any) => config.mode !== "memory", when: (config: any) => config.connectionFactoryType === "JNDI" }, { key: "jndiProviderUrl", label: "JNDI provider URL", required: true, when: (config: any) => config.connectionFactoryType === "JNDI" },
    { key: "jndiUsername", label: "JNDI username", when: (config: any) => config.connectionFactoryType === "JNDI", help: "Optional authentication identity for the naming provider." }, { key: "jndiPassword", label: "JNDI password", password: true, when: (config: any) => config.connectionFactoryType === "JNDI", help: "Optional naming-provider credential; required only if that provider requires it." },
    { key: "sslEnabled", label: "Enable SSL", options: ["false", "true"] }, { key: "sslTrustedCertificates", label: "SSL trusted certificates", when: (config: any) => String(config.sslEnabled) === "true", help: "PEM file, or several separated by semicolons; a .p12 or .jks trust store also works." }, ...jmsJavaFields,
    { key: "reconnectAttempts", label: "Reconnect attempts" }, { key: "reconnectDelayMs", label: "Reconnect delay (ms)" },
    { key: "connectionTimeoutSeconds", label: "Connection timeout (seconds)" },
  ],
  jms: [
    { key: "provider", label: "JMS provider", options: ["Generic JMS 2.0", "JBoss EAP 7/8 or WildFly (ActiveMQ Artemis)", "JBoss EAP 6 (HornetQ)", "JBoss AS 4/5 (JBoss MQ)"], help: "JBoss providers connect through the JBoss naming service (JNDI) and fill in its usual settings. Put the JBoss client JAR in the provider JAR directory." }, { key: "serverUrl", label: "JMS connection URL", required: true, when: (config: any) => config.connectionFactoryType !== "JNDI", placeholder: "tcp://jms-host:61613" },
    { key: "driverDirectory", label: "JMS provider JAR directory", placeholder: "Blank uses C:\\ProgramData\\MINA Studio\\drivers\\jms", help: (config: any) => String(config.provider || "").startsWith("JBoss AS") ? "Copy client/jbossall-client.jar from the JBoss server here." : String(config.provider || "").startsWith("JBoss") ? "Copy bin/client/jboss-client.jar from the JBoss server here." : undefined },
    { key: "connectionFactoryClass", label: "Connection factory class", required: (config: any) => config.connectionFactoryType !== "JNDI", when: (config: any) => !String(config.provider || "").startsWith("JBoss") },
    { key: "connectionFactoryType", label: "Connection factory type", options: ["Direct", "JNDI"], when: (config: any) => !String(config.provider || "").startsWith("JBoss") },
    { key: "jndiDestination", label: "Look up destinations in JNDI", options: ["false", "true"], when: (config: any) => config.connectionFactoryType === "JNDI", help: "true: destination names are JNDI names such as jms/queue/Orders. false: names are the broker's queue and topic names." },
    { key: "username", label: "Username", help: "Optional: blank credentials use provider/factory defaults. The provider may still require authentication." }, { key: "password", label: "Password", password: true, help: "Optional provider credential; explicit credentials are passed unchanged." }, { key: "clientId", label: "Client ID", placeholder: "Generated automatically when blank", help: "Topic subscribers use it unchanged, and a durable subscriber needs it. Other activities add a suffix so that they can connect at the same time." },
    { key: "connectionFactory", label: "JNDI connection factory", required: true, when: (config: any) => config.connectionFactoryType === "JNDI" },
    { key: "jndiContextFactory", label: "JNDI initial context factory", required: true, when: (config: any) => config.connectionFactoryType === "JNDI" }, { key: "jndiProviderUrl", label: "JNDI provider URL", required: true, when: (config: any) => config.connectionFactoryType === "JNDI" },
    { key: "jndiUsername", label: "JNDI username", when: (config: any) => config.connectionFactoryType === "JNDI", help: "Optional authentication identity for the naming provider." }, { key: "jndiPassword", label: "JNDI password", password: true, when: (config: any) => config.connectionFactoryType === "JNDI", help: "Optional naming-provider credential; required only if that provider requires it." },
    { key: "sslEnabled", label: "Enable SSL", options: ["false", "true"] }, { key: "sslTrustedCertificates", label: "Trusted certificates", when: (config: any) => String(config.sslEnabled) === "true", help: "PEM file, or several separated by semicolons; a .p12 or .jks trust store also works." }, ...jmsJavaFields,
    { key: "reconnectAttempts", label: "Reconnect attempts" }, { key: "reconnectDelayMs", label: "Reconnect delay (ms)" },
    { key: "connectionTimeoutSeconds", label: "Connection timeout (seconds)" },
  ],
  kafka: [
    { key: "bootstrapServers", label: "Bootstrap servers", required: true },
    { key: "clientId", label: "Client ID" }, { key: "groupId", label: "Default consumer group" },
    { key: "securityProtocol", label: "Security protocol", help: "Signing in needs SASL_SSL or SASL_PLAINTEXT. With PLAINTEXT or SSL the authentication type is not used.", options: ["PLAINTEXT", "SASL_PLAINTEXT", "SASL_SSL", "SSL"] },
    { key: "authenticationType", label: "Authentication type", options: ["None", "API Key / Secret", "PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512", "GSSAPI", "OAUTHBEARER"] },
    { key: "saslMechanism", label: "SASL mechanism", options: ["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512", "GSSAPI", "OAUTHBEARER"], when: (config: any) => String(config.securityProtocol || "").includes("SASL") && config.authenticationType !== "None" },
    { key: "username", label: "Username / API key", help: "With OAUTHBEARER this is the OAuth client ID.", required: (config: any) => ["API Key / Secret", "PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512", "OAUTHBEARER"].includes(config.authenticationType) && String(config.securityProtocol || "").includes("SASL"), when: (config: any) => ["API Key / Secret", "PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512", "OAUTHBEARER"].includes(config.authenticationType) },
    { key: "password", label: "Password / API secret", help: "With OAUTHBEARER this is the OAuth client secret.", password: true, required: (config: any) => ["API Key / Secret", "PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512", "OAUTHBEARER"].includes(config.authenticationType) && String(config.securityProtocol || "").includes("SASL"), when: (config: any) => ["API Key / Secret", "PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512", "OAUTHBEARER"].includes(config.authenticationType) },
    { key: "sslCaLocation", label: "SSL CA location", when: (config: any) => ["SSL", "SASL_SSL"].includes(config.securityProtocol) }, { key: "sslCertificateLocation", label: "SSL certificate location", when: (config: any) => ["SSL", "SASL_SSL"].includes(config.securityProtocol) },
    { key: "sslKeyLocation", label: "SSL key location", when: (config: any) => ["SSL", "SASL_SSL"].includes(config.securityProtocol) }, { key: "sslKeyPassword", label: "SSL key password", password: true, when: (config: any) => ["SSL", "SASL_SSL"].includes(config.securityProtocol) },
    { key: "schemaRegistryUrl", label: "Schema Registry URL" }, { key: "schemaRegistryUsername", label: "Schema Registry username" },
    { key: "schemaRegistryPassword", label: "Schema Registry password", password: true },
    { key: "schemaRegistryVendor", label: "Schema Registry vendor", options: ["Confluent", "Other", "Apicurio"] }, { key: "schemaRegistryCaLocation", label: "Schema Registry CA file", placeholder: "Only for a registry with an internal CA" },
    { key: "useTicketCache", label: "Use Kerberos ticket cache", options: ["false", "true"], when: (config: any) => config.authenticationType === "GSSAPI" }, { key: "keytabFile", label: "Kerberos keytab file", when: (config: any) => config.authenticationType === "GSSAPI" }, { key: "principalName", label: "Kerberos principal", when: (config: any) => config.authenticationType === "GSSAPI" },
    { key: "oauthTokenUrl", label: "OAuth token URL", placeholder: "https://login.example.com/oauth2/token", required: (config: any) => config.authenticationType === "OAUTHBEARER" && String(config.securityProtocol || "").includes("SASL"), when: (config: any) => config.authenticationType === "OAUTHBEARER" }, { key: "oauthScope", label: "OAuth scope", when: (config: any) => config.authenticationType === "OAUTHBEARER" },
    { key: "requestTimeoutMilliseconds", label: "Request timeout (ms)" }, { key: "connectionTimeoutMilliseconds", label: "Connection timeout (ms)" },
    { key: "reconnectBackoffMilliseconds", label: "Reconnect backoff (ms)" }, { key: "retryBackoffMilliseconds", label: "Retry backoff (ms)" },
    { key: "clientProperties", label: "Advanced client properties (JSON)" },
  ],
  pubsub: [
    { key: "authenticationType", label: "Authentication", required: true, options: ["Service Account JSON", "Application Default Credentials", "Emulator"] },
    { key: "serviceAccountJson", label: "Service account JSON (inline)", missing: "a service account JSON or file", required: (config: any) => config.authenticationType === "Service Account JSON" && !String(config.credentialsFile || "").trim(), multiline: true, jsonFile: true, when: (config: any) => config.authenticationType === "Service Account JSON" && !String(config.credentialsFile || "").trim() },
    { key: "credentialsFile", label: "Service account JSON file", missing: "", required: (config: any) => config.authenticationType === "Service Account JSON" && !String(config.serviceAccountJson || "").trim(), when: (config: any) => config.authenticationType === "Service Account JSON" && !String(config.serviceAccountJson || "").trim(), placeholder: "Environment property resolving to the complete .json file path" },
    { key: "projectId", label: "GCP project ID", required: (config: any) => config.authenticationType !== "Service Account JSON", when: (config: any) => config.authenticationType !== "Service Account JSON", placeholder: "Derived automatically from service-account JSON" },
    { key: "endpoint", label: "Service endpoint", when: (config: any) => config.authenticationType === "Application Default Credentials" },
    { key: "caCertificateFile", label: "Corporate CA certificate file (optional)", when: (config: any) => config.authenticationType !== "Emulator", placeholder: "Only required when TLS inspection uses an internal CA" },
    { key: "emulatorHost", label: "Emulator host", required: (config: any) => config.authenticationType === "Emulator", when: (config: any) => config.authenticationType === "Emulator", placeholder: "localhost:8085" }, { key: "ackDeadlineSeconds", label: "Ack deadline (seconds)" },
    { key: "connectionTimeoutSeconds", label: "Connection timeout (seconds)" },
    { key: "batchMaxMessages", label: "Publisher batch maximum messages" }, { key: "batchMaxBytes", label: "Publisher batch maximum bytes" },
    { key: "batchDelayThresholdMilliseconds", label: "Publisher batch delay threshold (ms)" },
    { key: "flowControlMaxMessages", label: "Publisher flow-control message limit" }, { key: "flowControlMaxBytes", label: "Publisher flow-control byte limit" },
  ],
  sap: [
    { key: "mode", label: "Runtime adapter", options: ["mock", "external"] },
    { key: "driverDirectory", label: "SAP JCo driver directory", placeholder: "Blank uses C:\\ProgramData\\MINA Studio\\drivers\\sap" },
    { key: "destinationName", label: "JCo destination name", placeholder: "mina-sap" },
    { key: "release", label: "SAP release", options: ["current", "720", "730"] },
    { key: "connectionType", label: "Connection type", options: ["dedicated", "logongroup", "snc", "sncwithlogongroup"] },
    { key: "applicationServerHost", label: "Application server host" }, { key: "systemNumber", label: "System number" },
    { key: "client", label: "Client number" }, { key: "language", label: "Language" }, { key: "username", label: "Username" },
    { key: "password", label: "Password", password: true }, { key: "messageServerHost", label: "Message server host" },
    { key: "systemId", label: "System ID" }, { key: "logonGroup", label: "Logon group" }, { key: "sapRouter", label: "SAP Router" },
    { key: "sncPartnerName", label: "SNC partner name", when: (config: any) => ["snc", "sncwithlogongroup"].includes(config.connectionType) },
    { key: "sncLibraryPath", label: "SNC library path", when: (config: any) => ["snc", "sncwithlogongroup"].includes(config.connectionType) },
    { key: "sncMyName", label: "SNC own name", when: (config: any) => ["snc", "sncwithlogongroup"].includes(config.connectionType) },
    { key: "sncQop", label: "SNC quality of protection", when: (config: any) => ["snc", "sncwithlogongroup"].includes(config.connectionType), options: ["", "1", "2", "3", "8", "9"] },
    { key: "programId", label: "Program ID (inbound)" }, { key: "gatewayHost", label: "Gateway host" },
    { key: "gatewayService", label: "Gateway service" }, { key: "maximumConnections", label: "Maximum connections" },
    { key: "outboundWorkerCount", label: "Persistent outbound JVM workers" },
    { key: "poolCapacity", label: "JCo destination pool capacity" }, { key: "peakLimit", label: "JCo destination peak limit" },
    { key: "connectionExpirationMilliseconds", label: "Idle connection expiration (ms)" },
    { key: "outboundPoolIdleSeconds", label: "Outbound pool idle timeout (seconds)" }, { key: "maximumOutboundPools", label: "Maximum distinct outbound pools" },
    { key: "maxPendingEvents", label: "Maximum buffered SAP requests" },
    { key: "jvmInitialHeapMb", label: "JCo bridge initial heap (MB)" },
    { key: "jvmMaximumHeapMb", label: "JCo bridge maximum heap (MB)" },
    { key: "timeoutMilliseconds", label: "Startup timeout (ms)" }, { key: "ackTimeoutSeconds", label: "Inbound processing/reply timeout (seconds)" },
    { key: "maximumDynamicSessions", label: "Maximum dynamic sessions" },
  ],
  sap_tid: [
    { key: "mode", label: "TID management", options: ["active", "disabled"] },
    { key: "storageFile", label: "Transaction ID storage file", placeholder: "Durable path shared by the deployed runtime" },
  ],
};
function missingConnectionFields(resource: any): string[] {
  return (connectionFieldSets[resource.type] || []).filter((field: any) => (!field.when || field.when(resource.config)) &&
    (typeof field.required === "function" ? field.required(resource.config) : field.required) && String(resource.config[field.key] ?? "").trim() === "").map((field: any) => field.missing ?? field.label).filter(Boolean);
}
const attentionRules = {
  validate: (project: Project) => validateProjectDefinition(project), missingFields: missingConnectionFields,
  // A field that the current settings hide is not used, so it cannot be missing.
  activityFields: (activity: any) => activityContract(activity).configuration.filter((field: any) => !field.when || field.when(activity.config)),
};
const reviewRules = { ...attentionRules, connectionFields: (type: string) => (connectionFieldSets[type] || []) as any[] };
/** What the connection dialog needs to know about a connector. */
const connectionDialogProps = (type: string, creating = false) => ({
  fields: connectionFieldSets[type] || [], defaults: connectionDefaults(type), propertyPrefix: connectorPropertyPrefix(type),
  newProperties: creating ? protocolPropertyTemplates([type]) : [],
});
function connectionDefaults(type: string) {
  const prefix = type === "sap_tid" ? "connections.sapTid" : `connections.${type}`;
  const defaults = new Map(defaultProperties.map(item => [item.key, item.value]));
  const values: Record<string, any> = {};
  for (const field of connectionFieldSets[type] || []) {
    values[field.key] = defaults.get(`${prefix}.${field.key}`) ?? "";
  }
  if (type === "http") Object.assign(values, { connectorMode: "client", scheme: "http", host: "localhost", port: 8080, authentication: "None", defaultConfidentiality: "false", tlsEnabled: "false", clientAuthentication: "none", tlsVersion: "TLSv1.2", verifyTls: "true", httpVersion: "1.1", connectionTimeoutMs: 30000, socketTimeoutMs: 60000, writeTimeoutMs: 60000, poolTimeoutMs: 30000, maximumTotalConnections: 200, maximumConnectionsPerHost: 20, idleConnectionTimeoutMs: 40000, minimumQtpThreads: 10, maximumQtpThreads: 75, maxQueueSize: 100, acceptQueueSize: 128, readTimeoutMs: 30000, maxHeaderBytes: 65536, maxRequestBodyBytes: 67108864, maxResponseBodyBytes: 67108864, activityTimeoutSeconds: 180, oauthTimeoutSeconds: 30, jwtLifetimeSeconds: 300, jwtClockSkewSeconds: 30, hmacClockSkewSeconds: 300, hmacKeyId: "default", ldapTimeoutSeconds: 10, ldapSearchFilter: "(uid={username})" });
  if (type === "sap") Object.assign(values, { mode: "external", release: "current", connectionType: "dedicated", maximumConnections: 8, outboundWorkerCount: 2, poolCapacity: 1, peakLimit: 1, connectionExpirationMilliseconds: 600000, outboundPoolIdleSeconds: 1800, maximumOutboundPools: 16, maxPendingEvents: 16, jvmInitialHeapMb: 64, jvmMaximumHeapMb: 512, ackTimeoutSeconds: 300 });
  if (type === "sap_tid") Object.assign(values, { mode: "active", storageFile: "data/sap-tids.properties" });
  if (type === "trading_partner") Object.assign(values, { encryptOutbound: "true", requireEncryption: "true", timeoutSeconds: 30, receiptMode: "synchronous", reconciliationBackend: "sqlite", reconciliationLeaseSeconds: 300 });
  if (type === "smtp") Object.assign(values, { security: "starttls", verifyTls: "true", timeoutSeconds: 30 });
  if (type === "imap") Object.assign(values, { security: "ssl", verifyTls: "true", timeoutSeconds: 30 });
  if (type === "ldap") Object.assign(values, { startTls: "true", verifyTls: "true", timeoutSeconds: 10 });
  if (type === "jdbc") Object.assign(values, { url: "", driver: "postgresql", connectionMode: "python", authentication: "SQL Server Authentication", encrypt: "true", trustServerCertificate: "false" });
  if (type === "ems") Object.assign(values, { connectionFactoryType: "Direct", connectionTimeoutSeconds: 30 });
  if (type === "jms") Object.assign(values, { connectionFactoryType: "Direct", connectionTimeoutSeconds: 30 });
  if (type === "snowflake") Object.assign(values, { mode: "external", authenticationType: "Username/Password", provider: "Snowflake" });
  if (type === "amqp") Object.assign(values, { brokerType: "RabbitMQ", amqpVersion: "AMQP-0-9-1", authenticationType: "SAS", connectionRecovery: "true", sslEnabled: "false" });
  if (type === "pubsub") Object.assign(values, { authenticationType: "Service Account JSON", projectId: "", serviceAccountJson: "", batchMaxMessages: 100, batchMaxBytes: 1048576, flowControlMaxMessages: 1000, flowControlMaxBytes: 10485760 });
  return values;
}
function EdgeConfig({ edge, project, task, update, onDelete }: {
  edge: Edge; project: Project; task: Task; update: (patch: Partial<Edge>) => void; onDelete: () => void;
}) {
  const [editing, setEditing] = useState(false);
  return <div className="transition-editor">
    <header><label>Transition type<select value={edge.type || "success"} onChange={(event) => { setEditing(false); update({ type: event.target.value as Edge["type"] }); }}><option value="success">Success</option><option value="success_condition">Success with condition</option><option value="success_no_match">Otherwise</option><option value="error">Error</option></select></label><label className="transition-label">Canvas label <small>optional</small><input value={edge.label || ""} onChange={(event) => update({ label: event.target.value })} placeholder="Plain transition" maxLength={80}/></label><label className="transition-color">Line color<input type="color" aria-label="Transition color" value={/^#[0-9a-f]{6}$/i.test(edge.color || "") ? edge.color : "#5b7590"} onChange={(event) => update({ color: event.target.value })}/></label><button type="button" className="transition-color-reset" onClick={() => update({ color: "" })} disabled={!edge.color}>Reset color</button><button className="delete-transition" title="Delete selected transition (Delete or Backspace)" onClick={onDelete}><Trash2/> Delete Transition</button></header>
    {edge.type === "success_condition" && <div className="transition-condition-summary">
      <button type="button" onClick={() => setEditing(true)} aria-haspopup="dialog">Edit condition</button>
      {edge.condition ? <code>{edge.condition}</code> : <span>No condition configured</span>}
      {editing && <TransitionConditionEditor edge={edge} project={project} task={task} onClose={() => setEditing(false)} onApply={condition => {
        if (condition !== (edge.condition || "")) update({ condition, bw_xpath: null });
        setEditing(false);
      }}/>}
    </div>}
    {edge.type !== "success_condition" && <p className="transition-help">{edge.type === "success_no_match" ? "Runs when none of the conditions on the source activity match. Plain Success transitions can also run." : edge.type === "error" ? "Runs when the source activity raises an unhandled error." : "Runs whenever the source activity completes successfully."}</p>}
  </div>;
}
function DebugRibbon({ state, act, stop, openLogs, openJobData, openTools, runToSelected, canRunTo, setNextToSelected, canSetNext, openTrace, inspectCurrent }: any) {
  const paused = state.status === "paused";
  const stopping = state.status === "stopping";
  const command = (label: string, Icon: any, action: () => void, disabled = false, title = label) =>
    <button type="button" disabled={disabled} onClick={action} title={title} aria-label={label}><Icon/><span>{label}</span></button>;
  return <ResponsiveRibbon label="Debug ribbon" status={<div className="debug-ribbon-status"><Bug/><b>DEBUG</b><span role="status">{state.pauseRequested ? "Pausing…" : state.status === "listening" ? "Waiting for event" : paused && state.pausePhase === "after" ? "Paused after activity" : state.status}</span>{state.debugMocks && <small title={`${state.debugMocks.activities} mocked activities${state.debugMocks.mockOnly ? "; unmocked connector activities are blocked" : ""}`}>Mocks · {state.debugMocks.label}</small>}</div>} sections={[
    {label:"Execution", icon:CirclePlay, commands:<>
      {command("Continue", CirclePlay, () => act("continue"), !paused, "Continue (F8)")}
      {command("Ignore Breakpoints", SkipForward, () => act("continue_without_breakpoints"), !paused, "Continue without breakpoints for this command")}
      {command("Pause", Pause, () => act("pause"), state.status !== "running" || state.pauseRequested, "Pause before the next activity")}
      {state.listenerMode && command(state.breakOnNextEvent ? "Cancel Next Event Break" : "Break on Next Event", Bug, () => act("break_next_event"), stopping)}
      {command("Stop", Square, stop, stopping, "Stop debugging and clean up resources")}
    </>},
    {label:"Step", caption:"Step & Navigate", icon:SkipForward, commands:<>
      {command("Step In", ArrowDown, () => act("step_in"), !paused, "Step In (F7)")}
      {command("Step Over", SkipForward, () => act("step_over"), !paused, "Step Over (Shift+F8)")}
      {command("Step Out", ArrowUp, () => act("step_out"), !paused || (state.callStack?.length || 0) < 2, "Step Out (Shift+F7)")}
      {command("Run to Selected", CirclePlay, runToSelected, !paused || !canRunTo)}
      {command("Skip Activity", SkipForward, () => act("skip_activity"), !paused || state.pausePhase === "after",
        "Do not execute the paused activity; pass the current payload to its success transition")}
      {command("Set Next Activity", ArrowDown, setNextToSelected, !paused || !canSetNext,
        "Move the execution point to the selected activity in the paused task without running the activities in between")}
      {command("Go to Current Activity", Workflow, inspectCurrent, !state.currentActivityId || stopping)}
    </>},
    {label:"Inspect", caption:"Inspect & Configure", icon:Search, commands:<>
      {command("Execution Logs", BookOpen, openLogs)}
      {command("Thread Paths", Workflow, () => openTrace("threads"))}
      {command("Debug Metrics", Activity, () => openTrace("metrics"))}
      {command("Breakpoints", Bug, () => openTools(0), stopping)}
      {command("Watches", Search, () => openTools(1), stopping)}
      {command("Variables", Database, () => openTools(2), stopping)}
      {command("Evaluate", CodeXml, () => openTools(3), !paused)}
      {command("Job Data", BookOpen, openJobData)}
    </>},
    {label:"Test", caption:"Data & Activity Testing", icon:CheckCircle2, commands:<>
      {command("Edit Payload", ClipboardPaste, () => openTools(4), !paused)}
      {command("Preview Inputs", Search, () => openTools(5), !paused, "Open the test bench to provide data and preview resolved inputs")}
      {command("Test Activity", CheckCircle2, () => openTools(5), !paused, "Open the test bench to configure and run a real activity test")}
      {command("Input Cases", Braces, () => openTools(5), false, "Generate fixtures and check saved cases against the task contract")}
      {command("Mock Output", WandSparkles, () => openTools(5), !paused || state.pausePhase === "after", "Open the test bench to supply mock output and step")}
    </>},
  ]}/>;
}
const ProjectEditor = React.memo(App);

function StudioWorkspace() {
  const [entries, setEntries] = useState<WorkspaceEntry[]>([]);
  const [activeId, setActiveId] = useState<string | null>(null);
  const tabStrip = useRef<HTMLDivElement>(null);
  const activeTab = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    const strip = tabStrip.current, tab = activeTab.current;
    if (!strip || !tab) return;
    const reveal = () => {
      const bounds = strip.getBoundingClientRect(), selected = tab.getBoundingClientRect();
      const left = selected.left - bounds.left, right = selected.right - bounds.right;
      if (left < 0) strip.scrollLeft += Math.floor(left);
      else if (right > 0 && selected.width <= bounds.width) strip.scrollLeft += Math.ceil(right);
    };
    reveal();
    const observer = new ResizeObserver(reveal);
    observer.observe(strip);
    observer.observe(tab);
    return () => observer.disconnect();
  }, [activeId]);
  const entriesRef = useRef<WorkspaceEntry[]>([]);
  const statuses = useRef(new Map<string, WorkspaceStatus>());
  const [, refreshStatus] = useState(0);
  const [dialog, setDialog] = useState<"saved" | "deployments" | null>(null);
  const [pending, setPending] = useState<{ ids: string[]; total: number; exit: boolean } | null>(null);
  const [tabMenu, setTabMenu] = useState<{ id: string; x: number; y: number } | null>(null);
  const [closeAction, setCloseAction] = useState<"save" | "discard" | "exit" | null>(null);
  const closing = useRef(false);
  const [error, setError] = useState("");
  const { screenFont, setScreenFont, configFont, setConfigFont } = useFontPreferences();
  const [selectedTheme, setTheme] = useState(() => {
    const saved = localStorage.getItem("mina-theme");
    return saved === "plain-bw" ? "plain-system" : saved || "midnight";
  });
  const [animatedThemes, setAnimatedThemes] = useState(() => localStorage.getItem("mina-animated-themes") !== "off");
  const theme = animatedThemes || !isDynamicTheme(selectedTheme) ? selectedTheme : "midnight";
  const [plainMode, setPlainMode] = useState<"light" | "dark">(() =>
    localStorage.getItem("mina-plain-theme-mode") === "dark" ? "dark" : "light");
  const [themeMotion, setThemeMotion] = useState(() => localStorage.getItem("mina-theme-motion") !== "off");
  useEffect(() => { localStorage.setItem("mina-theme-motion", themeMotion ? "on" : "off"); }, [themeMotion]);
  useEffect(() => {
    document.body.dataset.theme = theme;
    const scene = themeScene(theme);
    document.body.toggleAttribute("data-ambient", !!scene);
    document.body.toggleAttribute("data-seasonal-glass", scene === "autumn-leaves" || scene === "winter-snowfall" || scene === "gentle-rain" || scene === "morning-sun" || scene === "mina-phoenix" || theme === "arctic" || theme === "classic");
    localStorage.setItem("mina-theme", selectedTheme);
    localStorage.setItem("mina-animated-themes", animatedThemes ? "on" : "off");
    localStorage.setItem("mina-plain-theme-mode", plainMode);
    if (theme !== "plain-system") { document.body.dataset.plainMode = plainMode; return; }
    const system = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => { document.body.dataset.plainMode = system.matches ? "dark" : "light"; };
    update();
    system.addEventListener("change", update);
    return () => system.removeEventListener("change", update);
  }, [theme,selectedTheme,animatedThemes,plainMode]);
  const appearance = useMemo(() => ({screenFont,setScreenFont,configFont,setConfigFont,theme,setTheme,plainMode,setPlainMode,themeMotion,setThemeMotion,animatedThemes,setAnimatedThemes}),
    [screenFont,setScreenFont,configFont,setConfigFont,theme,plainMode,themeMotion,animatedThemes]);
  const [lostProjects, setLostProjects] = useState<LockedProject[]>([]);
  const [lockKeeper] = useState(() => new ProjectLockKeeper(() => entriesRef.current.map(entry => entry.project.id),
    lost => setLostProjects(current => [...current.filter(item => !lost.some(next => next.projectId === item.projectId)), ...lost])));
  useEffect(() => lockKeeper.start(), [lockKeeper]);
  // A project that just opened, a new one too, is reserved before its first automatic save.
  useEffect(() => { void lockKeeper.refresh(); }, [lockKeeper, entries]);
  useEffect(() => window.minaDesktop?.onProjectLockLost?.(items => {
    const lost = items.flatMap(({ target, openedBy }) => entriesRef.current
      .filter(entry => (statuses.current.has(entry.project.id) && (entry.location ?? rememberedProjectLocation(entry.project.id))?.destination === target))
      .map(entry => ({ code: "project_locked" as const, projectId: entry.project.id, message: "", openedBy, openedAt: "", ownWindow: false })));
    if (lost.length) setLostProjects(current => [...current, ...lost]);
  }), []);
  const lostProject = lostProjects.find(item => entries.some(entry => entry.project.id === item.projectId));
  const allowExit = useRef(false);
  const finishExit = async () => {
    allowExit.current = true;
    try {
      if (window.minaDesktop?.completeWindowClose) await window.minaDesktop.completeWindowClose();
      else {
        // A browser tab opened directly by the user may refuse window.close().
        // Complete the workspace exit and show Home if the tab stays open.
        releaseProjectLocks(entriesRef.current.map(entry => entry.project.id), true);
        entriesRef.current = [];
        statuses.current.clear();
        setEntries([]);
        setActiveId(null);
        setDialog(null);
        window.close();
        allowExit.current = false;
      }
    } catch (error) {
      allowExit.current = false;
      throw error;
    }
  };
  const workspace = useMemo<WorkspaceActions>(() => ({
    open(entry) {
      const id = entry.project.id;
      const existing = entriesRef.current.find(item => item.project.id.toLowerCase() === id.toLowerCase());
      if (!existing) {
        entriesRef.current = [...entriesRef.current, entry];
        setEntries(entriesRef.current);
      }
      setActiveId(existing?.project.id || id);
      setDialog(null);
    },
    focusOpen(id) {
      const existing = entriesRef.current.find(entry => entry.project.id.toLowerCase() === id.toLowerCase());
      if (!existing) return false;
      setActiveId(existing.project.id);
      setDialog(null);
      return true;
    },
    ids: () => entriesRef.current.map(entry => entry.project.id),
    close(id) {
      const index = entriesRef.current.findIndex(entry => entry.project.id === id);
      if (index < 0) return;
      // Let other users open this project again.
      lockKeeper.released(id);
      releaseProjectLocation(entriesRef.current[index].location);
      const remembered = rememberedProjectLocation(id);
      if (remembered?.destination !== entriesRef.current[index].location?.destination) releaseProjectLocation(remembered);
      entriesRef.current = entriesRef.current.filter(entry => entry.project.id !== id);
      statuses.current.delete(id);
      setEntries(entriesRef.current);
      setActiveId(current => current === id ? entriesRef.current[Math.min(index, entriesRef.current.length - 1)]?.project.id || null : current);
    },
    requestClose(id) {
      if (closing.current || allowExit.current) return;
      const status = statuses.current.get(id);
      if (status?.active) return;
      if (status?.isDirty() ?? !entriesRef.current.find(entry => entry.project.id === id)?.saved) {
        setPending(current => current ?? { ids: [id], total: 1, exit: false });
      } else workspace.close(id);
    },
    requestCloseMany(ids) {
      // Saved projects close at once; unsaved ones go through the same Save / Don't save prompt
      // one by one. A project whose execution is still running stays open.
      if (closing.current || allowExit.current) return;
      const closable = ids.filter(id => entriesRef.current.some(entry => entry.project.id === id) && !statuses.current.get(id)?.active);
      const dirty = closable.filter(id => statuses.current.get(id)?.isDirty() ?? !entriesRef.current.find(entry => entry.project.id === id)?.saved);
      closable.filter(id => !dirty.includes(id)).forEach(id => workspace.close(id));
      if (dirty.length) setPending(current => current ?? { ids: dirty, total: dirty.length, exit: false });
    },
    home: () => setActiveId(null),
    savedProjects: () => setDialog("saved"),
    deployments: () => setDialog("deployments"),
    exit() {
      if (closing.current || allowExit.current) return;
      const ids = entriesRef.current.filter(entry => statuses.current.get(entry.project.id)?.isDirty() ?? !entry.saved).map(entry => entry.project.id);
      if (!ids.length) void finishExit().catch(error => console.error("MINA could not close Studio", error));
      else setPending(current => current ?? { ids, total: ids.length, exit: true });
    },
    update(id, value) {
      if (!entriesRef.current.some(entry => entry.project.id === id)) return;
      const previous = statuses.current.get(id);
      statuses.current.set(id, value);
      if (previous?.dirty !== value.dirty || previous?.name !== value.name || previous?.active !== value.active)
        refreshStatus(version => version + 1);
    },
  }), []);
  useEffect(() => {
    const warn = (event: BeforeUnloadEvent) => {
      if (allowExit.current || !entriesRef.current.some(entry => statuses.current.get(entry.project.id)?.isDirty() ?? !entry.saved)) return;
      event.preventDefault();
      event.returnValue = "";
    };
    const off = window.minaDesktop?.onWindowCloseRequested(workspace.exit);
    // Desktop has its own close confirmation via IPC. Keep the browser's
    // unload prompt for browser tabs, where that IPC is unavailable.
    if (!off) window.addEventListener("beforeunload", warn);
    return () => { off?.(); window.removeEventListener("beforeunload", warn); };
  }, [workspace]);
  const cancelClose = () => {
    if (closing.current) return;
    setPending(null);
    setError("");
  };
  const currentCloseId = pending?.ids[0];
  const currentCloseName = currentCloseId
    ? statuses.current.get(currentCloseId)?.name ?? entries.find(entry => entry.project.id === currentCloseId)?.project.name
    : undefined;
  const resolveClose = async (action: "save" | "discard" | "exit") => {
    if (!pending || closing.current) return;
    const [id, ...remaining] = pending.ids;
    if (action === "exit" ? id || !pending.exit : !id) return;
    closing.current = true;
    setCloseAction(action);
    setError("");
    try {
      if (id && entriesRef.current.some(entry => entry.project.id === id)) {
        const status = statuses.current.get(id);
        if (action === "save") {
          if (!status || !await status.save()) throw new Error(`${currentCloseName || "The project"} was not saved. Try again or cancel closing.`);
        } else {
          await status?.discard(pending.exit);
        }
        workspace.close(id);
      }
      if (remaining.length) setPending({ ...pending, ids: remaining });
      else if (pending.exit) {
        setPending({ ...pending, ids: [] });
        setCloseAction("exit");
        await finishExit();
        setPending(null);
      } else setPending(null);
    } catch (failure) { setError(failure instanceof Error ? failure.message : "Could not close Studio."); }
    finally {
      closing.current = false;
      setCloseAction(null);
    }
  };
  return <div className={`studio-workspace${entries.length ? " has-workspace-tabs" : ""}`}>
    <ThemeBackdrop theme={theme} enabled={themeMotion && animatedThemes} home={!activeId}/>
    {entries.length > 0 && <header className="workspace-brandbar"><IntegrationBrandArtwork className="workspace-brand-art"/>
    <nav className="workspace-tabs" aria-label="Open projects">
      <button type="button" className="workspace-tab-home" aria-pressed={!activeId} onClick={workspace.home}>Home</button>
      <div className="workspace-project-tabs" ref={tabStrip}>{entries.map(({project, saved}) => {
        const status = statuses.current.get(project.id);
        const label = status?.name || project.name;
        return <div className="workspace-tab" key={project.id} data-active={project.id === activeId}
          onContextMenu={event => { event.preventDefault(); event.stopPropagation(); setTabMenu({ id: project.id, x: event.clientX, y: event.clientY }); }}
          ref={project.id === activeId ? activeTab : undefined}>
          <button type="button" aria-pressed={project.id === activeId} onClick={() => setActiveId(project.id)} title={label}>
            <IntegrationApplicationIcon/><span>{label}</span>{(status?.dirty ?? !saved) && <span className="workspace-dirty" title="Unsaved changes">●</span>}
            {status?.active && <small title="Execution active">Active</small>}
          </button>
          <button type="button" aria-label={`Close ${label}`} title={status?.active ? "Stop execution before closing" : `Close ${label}`}
            disabled={status?.active} onClick={() => workspace.requestClose(project.id)}>×</button>
        </div>;
      })}</div>
      <button type="button" className="workspace-open-saved" onClick={workspace.savedProjects}><FolderOpen/> Saved projects</button>
    </nav></header>}
    {tabMenu && (() => {
      const ids = entries.map(entry => entry.project.id), index = ids.indexOf(tabMenu.id);
      const run = (mode: TabCloseMode) => { setTabMenu(null); workspace.requestCloseMany(projectTabCloseTargets(ids, tabMenu.id, mode)); };
      return index < 0 ? null : <ViewportMenu className="task-tab-context workspace-tab-context" aria-label="Project tab commands" role="group"
        x={tabMenu.x} y={tabMenu.y} close={() => setTabMenu(null)}>
        <button onClick={() => run("one")}>Close Tab</button>
        <button disabled={ids.length < 2} onClick={() => run("others")}>Close Other Tabs</button>
        <button onClick={() => run("all")}>Close All Tabs</button>
        <button disabled={index === 0} onClick={() => run("left")}>Close Tabs to the Left</button>
        <button disabled={index === ids.length - 1} onClick={() => run("right")}>Close Tabs to the Right</button>
      </ViewportMenu>;
    })()}
    <React.Activity mode={activeId ? "hidden" : "visible"}><WorkspaceFront.Provider value={!activeId}><ProjectEditor workspace={workspace} appearance={appearance}/></WorkspaceFront.Provider></React.Activity>
    {entries.map(entry => <React.Activity key={entry.project.id} mode={activeId === entry.project.id ? "visible" : "hidden"}>
      <WorkspaceFront.Provider value={activeId === entry.project.id}><ProjectEditor workspace={workspace} entry={entry} appearance={appearance}/></WorkspaceFront.Provider>
    </React.Activity>)}
    {dialog === "saved" && <SavedProjects open={workspace.open} focusOpen={workspace.focusOpen} onClose={() => setDialog(null)}/>}
    {lostProject && <LostProjectDialog key={lostProject.projectId} lost={lostProject}
      name={statuses.current.get(lostProject.projectId)?.name || lostProject.projectId}
      changed={statuses.current.get(lostProject.projectId)?.isDirty() ?? false}
      project={() => statuses.current.get(lostProject.projectId)?.project()}
      onClose={() => setLostProjects(current => current.filter(item => item !== lostProject))}
      onCloseTab={() => workspace.close(lostProject.projectId)}
      onCopied={(copy, response) => {
        const project = normalizeProject(copy);
        rememberProjectRevision(project.id, response);
        workspace.close(lostProject.projectId);
        workspace.open({ project, saved: true, message: `Saved your version as ${project.name}.` });
      }}/>}
    {dialog === "deployments" && <DeploymentExplorer onClose={() => setDialog(null)}/>}
    {pending && <ModalLayer key={currentCloseId ?? "finish-exit"}><div className="runtime-modal workspace-modal workspace-close-dialog"
      role="dialog" aria-modal="true" aria-labelledby="workspace-close-title" onKeyDown={event => {
        if (event.key === "Escape") { event.stopPropagation(); cancelClose(); }
      }}>
      <header><b id="workspace-close-title">{currentCloseId ? "Save changes before closing?" : "Exit Studio"}</b>
        <button type="button" aria-label="Cancel closing" disabled={!!closeAction} onClick={cancelClose}>×</button></header>
      <main>
        {currentCloseId && <>
          {pending.total > 1 && <p className="workspace-close-count">Project {pending.total - pending.ids.length + 1} of {pending.total}</p>}
          <strong className="workspace-close-name">{currentCloseName || currentCloseId}</strong>
          {pending.total > 1 && <p>Each decision closes this project. Cancel keeps the remaining projects open.</p>}
        </>}
        {error && <p role="alert">{error}</p>}
      </main>
      <footer><button type="button" disabled={!!closeAction} onClick={cancelClose}>Cancel</button>
        {currentCloseId ? <>
          <button type="button" disabled={!!closeAction} onClick={() => void resolveClose("discard")}>{closeAction === "discard" ? "Discarding…" : "Discard changes"}</button>
          <button type="button" className="primary" disabled={!!closeAction} onClick={() => void resolveClose("save")}>{closeAction === "save" ? "Saving…" : "Save and close"}</button>
        </> : <button type="button" className="primary" disabled={!!closeAction} onClick={() => void resolveClose("exit")}>
          {closeAction === "exit" ? "Closing…" : "Exit Studio"}
        </button>}
      </footer>
    </div></ModalLayer>}
  </div>;
}

function SavedProjects({ open, focusOpen, onClose }: {
  open: WorkspaceActions["open"]; focusOpen: WorkspaceActions["focusOpen"]; onClose: () => void;
}) {
  const [projects, setProjects] = useState<SavedProject[]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [ownWindow, setOwnWindow] = useState("");
  const [name, setName] = useState(userName);
  const requests = useMemo(() => new AbortController(), []);
  const load = async () => {
    try {
      const response = await fetch("/api/workspace/projects", { signal: requests.signal });
      if (!response.ok) throw new Error("Could not load saved projects.");
      setProjects(await response.json());
    } catch (failure) { if (!requests.signal.aborted) setError(String(failure)); }
  };
  useEffect(() => {
    void load();
    return () => requests.abort();
  }, [requests]);
  const loadProject = async (id: string, takeOver = false) => {
    if (focusOpen(id)) return;
    setBusy(true); setError(""); setOwnWindow("");
    let reserved = false;
    try {
      // Refuse to open a project that is open in another window.
      await openProjectLock(id, takeOver);
      reserved = true;
      const response = await fetch(`/api/projects/${encodeURIComponent(id)}`, { signal: requests.signal });
      if (!response.ok) throw new Error("Could not open the saved project.");
      const project = normalizeProject(await response.json());
      rememberProjectRevision(project.id, response);
      const location = rememberedProjectLocation(project.id) ?? undefined;
      // Refuse to open a shared project another user has open.
      await lockProjectLocation(location);
      if (requests.signal.aborted) { releaseProjectLocation(location); releaseProjectLocks([id]); return; }
      open({ project, saved: true, location });
    } catch (failure) {
      if (reserved) releaseProjectLocks([id]);
      if (requests.signal.aborted) return;
      setError(desktopErrorMessage(failure, "Could not open the saved project."));
      if (failure instanceof ProjectLockedError) {
        if (failure.locked.ownWindow) setOwnWindow(id);
        void load();
      }
    }
    finally { if (!requests.signal.aborted) setBusy(false); }
  };
  return <ModalLayer onEscape={onClose}><div className="runtime-modal workspace-modal" role="dialog" aria-modal="true" aria-label="Saved projects">
    <header><b>Saved projects</b><button type="button" aria-label="Close saved projects" onClick={onClose}>×</button></header>
    <main>
      {!window.minaDesktop && <label className="saved-projects-name">Your name, shown to others while you have a project open
        <input value={name} maxLength={60} autoComplete="name" onChange={event => { setName(event.target.value); localStorage.setItem(USER_NAME, event.target.value.trim()); }}/></label>}
      {error && <p role="alert" className="saved-projects-error">{error}{ownWindow && <> <button type="button" disabled={busy} onClick={() => void loadProject(ownWindow, true)}>Open it here instead</button></>}</p>}
      {!projects && !error && <p role="status">Loading projects…</p>}
      {projects && <React.Suspense fallback={<p role="status">Loading projects…</p>}><SavedProjectList projects={projects} busy={busy} icon={<IntegrationApplicationIcon/>}
        onOpen={id => void loadProject(id)} onCopied={load} onError={message => { setError(message); setOwnWindow(""); }}/></React.Suspense>}
    </main><footer><button type="button" onClick={onClose}>Close</button></footer>
  </div></ModalLayer>;
}

window.addEventListener("error", () => recordStudioDiagnostic("studio.script_error"));
window.addEventListener("unhandledrejection", () => recordStudioDiagnostic("studio.unhandled_rejection"));
recordStudioDiagnostic("studio.opened");
createRoot(document.getElementById("root")!).render(<StudioErrorBoundary><StudioWorkspace /></StudioErrorBoundary>);
