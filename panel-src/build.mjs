// Bundles entry.mjs into galaxia_fileedit/panel/vendor/editor.js (the library's panel), and the licenses of every
// package in it into editor.LICENSE beside it. Run: npm ci && npm run build (here, in panel-src/), with GALAXIA naming
// a checkout of Galaxia (default: ../../galaxia, beside this repository): the dashboard's highlighter
// (@galaxia/ui/highlight, its frontend/packages/ui/src/highlight/) is bundled from there, so an actor's changes are
// coloured as the dashboard's Chat colours them.
import * as esbuild from "esbuild";
import fs from "node:fs";
import path from "node:path";

const GALAXIA = path.resolve(process.env.GALAXIA || path.join(import.meta.dirname, "../../galaxia"));
const HIGHLIGHT = path.join(GALAXIA, "frontend/packages/ui/src/highlight/index.ts");
if (!fs.existsSync(HIGHLIGHT)) {
  console.error(`build: no ${HIGHLIGHT} -- GALAXIA=<a checkout of Galaxia> npm run build`);
  process.exit(2);
}
const vendor = path.resolve(import.meta.dirname, "../galaxia_fileedit/panel/vendor");
const built = await esbuild.build({
  entryPoints: [path.join(import.meta.dirname, "entry.mjs")], bundle: true, minify: true, format: "iife",
  target: "es2020", outfile: path.join(vendor, "editor.js"), metafile: true, legalComments: "none",
  alias: { "@galaxia/ui/highlight": HIGHLIGHT },
  banner: { js: "/* The editor of galaxia_fileedit (the Files app, the LaTeX editor): CodeMirror 6 and Yjs, bundled by panel-src/build.mjs. Licenses: editor.LICENSE */" },
});

const packages = new Set();
for (const file of Object.keys(built.metafile.inputs)) {
  const at = file.lastIndexOf("node_modules/");
  if (at < 0) continue;
  const parts = file.slice(at + "node_modules/".length).split("/");
  packages.add(file.slice(0, at) + "node_modules/" + (parts[0].startsWith("@") ? parts.slice(0, 2) : parts.slice(0, 1)).join("/"));
}
const notices = [...packages].sort().map((dir) => {
  const pkg = JSON.parse(fs.readFileSync(path.join(dir, "package.json"), "utf8"));
  const file = fs.readdirSync(dir).find((n) => /^(licen[cs]e|copying)/i.test(n));
  const text = file ? fs.readFileSync(path.join(dir, file), "utf8").trim() : `License: ${pkg.license}`;
  return `${pkg.name} ${pkg.version} (${pkg.license})\n\n${text}\n`;
});
fs.writeFileSync(path.join(vendor, "editor.LICENSE"), notices.join("\n" + "-".repeat(72) + "\n\n"));
const size = fs.statSync(path.join(vendor, "editor.js")).size;
console.log(`editor.js: ${(size / 1024).toFixed(0)} KB, ${packages.size} packages`);
