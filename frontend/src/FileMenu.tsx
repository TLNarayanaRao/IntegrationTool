import { Blocks, BookOpen, Download, FolderOpen, Package, Save, Server, ShieldAlert, Square, Trash2, Upload } from "lucide-react";

export default function FileMenu({
  ApplicationIcon,
  dismiss,
  newProject,
  exitStudio,
  save,
  saveJson,
  exportProject,
  importProject,
  importProjectFolder,
  openLibraries,
  openProjects,
  deployments,
  sampleProjects,
  catchAI,
  closeProject,
  deleteProject,
}: any) {
  const go = (action: () => void) => () => {
    dismiss();
    action();
  };
  return (
    <>
      <div className="menu-column">
        <b>PROJECT</b>
        <button onClick={go(newProject)}><ApplicationIcon /><span>New Project<small>Create a new integration project</small></span></button>
        <button onClick={go(importProject)}><Download /><span>Open Project<small>Open a project file or package</small></span></button>
        <button onClick={go(save)}>
          <Save />
          <span>
            Save Project<small>Save to the project’s current location</small>
          </span>
          <kbd>Ctrl+S</kbd>
        </button>
        <button onClick={go(saveJson)}>
          <Download />
          <span>
            Save Project to File System<small>Complete readable JSON file</small>
          </span>
        </button>
        <button onClick={go(exportProject)}>
          <Package />
          <span>
            Export Project Package<small>Portable .mpackage archive</small>
          </span>
        </button>
        <button onClick={go(importProject)}>
          <Download />
          <span>
            Import Project<small>Choose a package, ZIP, JSON, folder or library</small>
          </span>
        </button>
        <button onClick={go(importProjectFolder)}>
          <FolderOpen />
          <span>
            Open Project Folder<small>Open a saved structured project folder</small>
          </span>
        </button>
        <button onClick={go(openProjects)}>
          <FolderOpen />
          <span>
            Open Saved Project<small>Projects stored by the runtime</small>
          </span>
        </button>
        <hr />
        <button onClick={go(closeProject)}>
          <Square />
          <span>
            Close Project<small>Return to project home</small>
          </span>
        </button>
        <button className="danger" onClick={go(deleteProject)}>
          <Trash2 />
          <span>
            Delete Project<small>Remove backend JSON files</small>
          </span>
        </button>
        <hr />
        <button onClick={go(exitStudio)}><Square /><span>Exit<small>Close MINA Studio</small></span></button>
      </div>
      {/* Beside the project commands, so a laptop screen shows these without scrolling. */}
      <div className="menu-column">
        <b>INTEGRATION LIBRARIES</b>
        <button onClick={go(() => openLibraries("publish"))}><BookOpen /><span>Create Integration Library<small>Publish reusable subtasks, connections, and schemas</small></span></button>
        <button onClick={go(() => openLibraries("install"))}><Download /><span>Import Integration Library<small>Open the library catalog or import an .mlib file</small></span></button>
        <button onClick={go(() => openLibraries("export"))}><Upload /><span>Export Integration Library<small>Save a library release as an .mlib file</small></span></button>
        <b>WORKSPACE</b>
        <button onClick={go(deployments)}><Server/><span>Deployment Explorer<small>View applications deployed to a Control Plane</small></span></button>
        <button onClick={go(sampleProjects)}>
          <Blocks />
          <span>
            Sample Projects<small>Open installed editable integration examples</small>
          </span>
        </button>
        <button onClick={go(catchAI)}>
          <ShieldAlert />
          <span>
            Build Catch<small>Analyze task exceptions and generate mapped handlers</small>
          </span>
        </button>
      </div>
    </>
  );
}
