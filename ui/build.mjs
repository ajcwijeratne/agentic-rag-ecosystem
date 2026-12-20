import * as esbuild from "esbuild";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = dirname(fileURLToPath(import.meta.url));
const watch = process.argv.includes("--watch");

const jsOptions = {
  entryPoints: [resolve(__dirname, "src/main.jsx")],
  outfile: resolve(__dirname, "dist/command_centre.bundle.js"),
  bundle: true,
  format: "iife",
  jsx: "automatic",
  minify: true,
  sourcemap: true,
  target: ["es2020"],
  logLevel: "info",
};

const cssOptions = {
  entryPoints: [resolve(__dirname, "src/styles/command_centre.css")],
  outfile: resolve(__dirname, "dist/command_centre.css"),
  bundle: true,
  minify: true,
  sourcemap: true,
  target: ["es2020"],
  logLevel: "info",
};

if (watch) {
  const [jsCtx, cssCtx] = await Promise.all([
    esbuild.context(jsOptions),
    esbuild.context(cssOptions),
  ]);
  await Promise.all([jsCtx.watch(), cssCtx.watch()]);
  console.log("Watching ui/src for changes...");
} else {
  await Promise.all([
    esbuild.build(jsOptions),
    esbuild.build(cssOptions),
  ]);
}
