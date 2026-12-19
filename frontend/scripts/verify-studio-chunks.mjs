import { stat } from "node:fs/promises";
import { resolve } from "node:path";

// index.html only references the initial renderer. Check the complete bundle
// before the installer copies it, including chunks loaded by later UI actions.
export async function verifyStudioChunks(directory, files) {
  const chunks = files.filter(file => file.type === "chunk");
  if (!chunks.some(file => file.isEntry)) throw new Error("Studio entry module is missing.");
  await Promise.all(chunks.map(async chunk => {
    const path = resolve(directory, chunk.fileName);
    const info = await stat(path).catch(error => {
      throw new Error(`Cannot read Studio module ${chunk.fileName}: ${error.message}`, { cause: error });
    });
    if (!info.isFile() || !info.size || info.size < Buffer.byteLength(chunk.code)) {
      throw new Error(`Incomplete Studio module: ${chunk.fileName}`);
    }
  }));
}
