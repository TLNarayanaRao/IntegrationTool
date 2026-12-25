import { Database } from "lucide-react";
import { connectionIconUrl } from "./studioIcons";

export default function ResourceVendorIcon({ type, role }: { type: string; role?: string }) {
  const src = connectionIconUrl(type, role);
  return src ? <img className={`resource-vendor-icon resource-${type}`} src={src} alt=""/> : <Database/>;
}
