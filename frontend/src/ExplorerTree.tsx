// Rows of Project Explorer as a tree: every level is joined to its parent by a line.
import type { MouseEvent, ReactNode } from "react";

/** The + or − box in front of a folder. */
export const TreeBox = ({ open }: { open: boolean }) => <i className={`tree-box${open ? " open" : ""}`} aria-hidden="true"/>;

/** A click on a folder's name only selects it. The box in front (with a small margin around it) opens and closes it. */
export const folderClick = (select: () => void, toggle: () => void) => (event: MouseEvent<HTMLElement>) => {
  const box = event.currentTarget.querySelector(".tree-box");
  if (event.target === box || (event.detail > 0 && box && event.clientX <= box.getBoundingClientRect().right + 4)) toggle();
  else select();
};

export const TreeLevel = ({ children, className = "" }: { children: ReactNode; className?: string }) => <div className={`tree-level ${className}`.trim()}>{children}</div>;

export const TreeNode = ({ children }: { children: ReactNode }) => <div className="tree-node">{children}</div>;