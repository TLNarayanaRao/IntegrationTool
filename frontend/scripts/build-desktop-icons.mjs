// Copy the MINA phoenix app icons into the PNG sizes macOS (.icns via iconutil)
// and Linux (hicolor theme) need. Windows uses electron/mina-icon.ico.
// The icons are generated from the brand artwork by
// images/logos/build_phoenix_assets.py --install; this script refreshes them
// from that kit when it is present and otherwise keeps the committed copies.
import { access, copyFile, mkdir } from 'node:fs/promises';

const kit = new URL('../../images/logos/mina-phoenix/', import.meta.url);
const output = new URL('../build/icons/', import.meta.url);
await mkdir(output, { recursive: true });
const sizes = [16, 32, 48, 64, 128, 256, 512, 1024];
let copied = 0;
for (const size of sizes) {
  const source = new URL(`mina-phoenix-app-icon-${size}.png`, kit);
  try { await access(source); } catch { continue; }
  await copyFile(source, new URL(`${size}x${size}.png`, output));
  copied++;
}
for (const size of sizes) await access(new URL(`${size}x${size}.png`, output));
// Linux window icons must be raster; the packaged app ships electron/**.
await access(new URL('../electron/mina-icon.png', import.meta.url));
await access(new URL('../electron/mina-icon.ico', import.meta.url));
console.log(copied ? `Desktop icons refreshed from the MINA phoenix kit (${copied} sizes)` : 'Desktop icons present in build/icons');
