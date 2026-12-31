/// <reference types="vite/client" />

interface Window {
  minaDesktop?: {
    isDesktop: boolean;
    getAppInfo?(): Promise<{ version: string; platform: string; packaged: boolean }>;
    getStartupStatus?(): Promise<import("./RuntimeStatus").StartupStatus>;
    onStartupStatus?(listener: (status:import("./RuntimeStatus").StartupStatus) => void): () => void;
    getRuntimeRecovery?(): Promise<import("./RuntimeStatus").RuntimeRecovery>;
    restartRuntime?(): Promise<boolean>;
    onRuntimeRecovery?(listener: (status:import("./RuntimeStatus").RuntimeRecovery) => void): () => void;
    platform: string;
    saveFile(options: { path?: string; filename: string; bytes: Uint8Array; filters?: Array<{ name: string; extensions: string[] }> }): Promise<string | null>;
    selectArchiveOutput(options: { title?: string; filename: string; filters?: Array<{ name: string; extensions: string[] }> }): Promise<string | null>;
    saveProjectFolder(options: { path?: string; folderName: string; project: unknown; keepLock?: boolean }): Promise<string | null>;
    openProject(fileType?: "mpackage" | "mpkg" | "legacy" | "ifproject" | "ifpackage" | "zip" | "json" | "bwp"): Promise<{ path: string; name: string; bytes?: Uint8Array | number[]; project?: unknown; kind?: "file" | "folder" } | null>;
    openProjectFolder(): Promise<{ path: string; name: string; project?: unknown; kind?: "folder" } | null>;
    openProjectSource(): Promise<{ path: string; name: string; bytes?: Uint8Array | number[]; project?: unknown; kind?: "file" | "folder" } | null>;
    lockProjectLocation?(options: { path: string; kind: "folder" | "file" }): Promise<{ locked: boolean }>;
    releaseProjectLocation?(target: string): Promise<boolean>;
    onProjectLockLost?(listener: (lost: { target: string; openedBy: string }[]) => void): () => void;
    selectCodeArtifact(kind: "java" | "python"): Promise<{ path: string; name: string; kind: string } | null>;
    openUtilityFile(options?: { title?: string; filterName?: string; extensions?: string[] }): Promise<{ id: string; name: string; size: number; modified: number } | null>;
    readUtilityFileChunk(options: { id: string; offset: number; length: number }): Promise<{ offset: number; length: number; size: number; base64: string; eof: boolean }>;
    saveUtilityFileWindow(options: { id: string; offset: number; originalLength: number; base64: string; expectedModified?: number }): Promise<{ name: string; size: number; modified: number }>;
    saveUtilityFileAs(options: { filename: string; title?: string; filterName?: string; extensions?: string[]; base64: string }): Promise<{ id: string; name: string; size: number; modified: number } | null>;
    closeUtilityFile(id: string): Promise<boolean>;
    exit(): Promise<boolean>;
    completeWindowClose(): Promise<boolean>;
    onWindowCloseRequested(listener: () => void): () => void;
  };
}
