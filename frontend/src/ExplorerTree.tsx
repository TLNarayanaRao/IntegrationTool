// Rows of Project Explorer as a tree: every level is joined to its parent by a line.
import type { ReactNode } from "react";

/** The + or − box in front of a folder. */
export const TreeBox = ({ open }: { open: boolean }) => <i className={`tree-box${open ? " open" : ""}`} aria-hidden="true"/>;

export const TreeLevel = ({ children, className = "" }: { children: ReactNode; className?: string }) => <div className={`tree-level ${className}`.trim()}>{children}</div>;

export const TreeNode = ({ children }: { children: ReactNode }) => <div className="tree-node">{children}</div>;