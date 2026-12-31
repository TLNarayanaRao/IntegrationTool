import { createContext, useContext, type CSSProperties } from "react";

/** False for an open project behind another tab. React hides its editor, but not what it draws
 * in the page itself (windows and messages), so those ask here. */
export const WorkspaceFront = createContext(true);

/** The style of an element drawn outside the editor: out of sight, with its state kept, while the project is not in front. */
export function useFrontStyle(style?: CSSProperties): CSSProperties | undefined {
  return useContext(WorkspaceFront) ? style : { ...style, display: "none" };
}
