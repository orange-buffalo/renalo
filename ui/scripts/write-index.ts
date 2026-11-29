import { createHash } from "node:crypto";
import {
  copyFile,
  readdir,
  readFile,
  rename,
  rm,
  writeFile,
} from "node:fs/promises";
import { dirname, join } from "node:path";

const distDir = join(import.meta.dir, "..", "dist");
const assetsDir = join(distDir, "assets");
const srcDir = join(import.meta.dir, "..", "src");
const templatePath = join(import.meta.dir, "index.template");
const assets = await readdir(assetsDir);
const script = assets.find((asset) => asset.endsWith(".js"));
const stylesheet = await fingerprintStylesheet(assets);

if (!script) {
  throw new Error("Bun build did not emit a JavaScript bundle");
}

const logoUrl = await fingerprintLogo("logo.svg");
const logoExtendedUrl = await fingerprintLogo("logo-extended.svg");

const manifestContent = JSON.stringify({
  name: "Renalo",
  short_name: "Renalo",
  start_url: "/",
  display: "standalone",
  background_color: "#ffffff",
  theme_color: "#555f9f",
  icons: [
    {
      src: logoUrl,
      sizes: "any",
      type: "image/svg+xml",
      purpose: "any",
    },
  ],
});

const manifestFingerprint = createHash("sha256")
  .update(manifestContent)
  .digest("hex")
  .slice(0, 8);
const manifestName = `manifest-${manifestFingerprint}.json`;
await writeFile(join(assetsDir, manifestName), manifestContent);

const loaderStyle = `<style>
  #app-loader {
    position: fixed;
    inset: 0;
    z-index: 99999;
    display: flex;
    align-items: center;
    justify-content: center;
    background: #fff;
    opacity: 1;
    transition: opacity 0.4s ease;
    pointer-events: auto;
  }
  #app-loader.app-loader--fade-out {
    opacity: 0;
    pointer-events: none;
  }
  #app-loader img {
    width: 80px;
    height: 80px;
  }
</style>`;

function loaderHtml(logoUrl: string) {
  return `<div id="app-loader"><img src="${logoUrl}" alt="" /></div>`;
}

await rm(join(distDir, "index.html"), { force: true });

const template = await readFile(templatePath, "utf8");

await writeFile(
  join(distDir, "index.html"),
  template
    .replace(
      "{{favicon}}",
      `<link rel="icon" type="image/svg+xml" href="${logoUrl}" />`,
    )
    .replace("{{logoUrl}}", logoUrl)
    .replace("{{logoExtendedUrl}}", logoExtendedUrl)
    .replace("{{loaderStyle}}", loaderStyle)
    .replace("{{loaderHtml}}", loaderHtml(logoExtendedUrl))
    .replace(
      "{{manifest}}",
      `<link rel="manifest" href="/assets/${manifestName}" />`,
    )
    .replace(
      "{{styles}}",
      stylesheet
        ? `<link rel="stylesheet" href="/assets/${stylesheet}" />`
        : "",
    )
    .replace("{{script}}", `/assets/${script}`),
);

// Only static imports are required to start the app. Don't download the
// optional Markdown/chart language packs on a metered Android connection.
const shellFiles = new Set([
  logoUrl,
  logoExtendedUrl,
  `/assets/${manifestName}`,
]);
if (stylesheet) shellFiles.add(`/assets/${stylesheet}`);
const scanner = new Bun.Transpiler({ loader: "js" });
async function includeScript(path: string) {
  if (shellFiles.has(path)) return;
  shellFiles.add(path);
  const imports = scanner.scanImports(
    await readFile(join(distDir, path), "utf8"),
  );
  for (const dependency of imports) {
    if (dependency.kind === "import-statement")
      await includeScript(join(dirname(path), dependency.path));
  }
}
await includeScript(`/assets/${script}`);
const offlineAssets = [...shellFiles].sort();
const shellHash = createHash("sha256")
  .update(await readFile(join(distDir, "index.html")))
  .update(JSON.stringify(offlineAssets))
  .digest("hex")
  .slice(0, 16);
const worker = await Bun.build({
  entrypoints: [join(srcDir, "sw.js")],
  target: "browser",
});
if (!worker.success)
  throw new AggregateError(worker.logs, "Service worker build failed");
await writeFile(
  join(distDir, "sw.js"),
  (await worker.outputs[0].text())
    .replace("__SHELL_VERSION__", shellHash)
    .replace('["__ASSET_LIST__"]', JSON.stringify(offlineAssets)),
);

async function fingerprintStylesheet(assetList: string[]) {
  const stylesheet = assetList.find((asset) => asset.endsWith(".css"));
  if (!stylesheet || /-[a-f0-9]{8}\.css$/.test(stylesheet)) {
    return stylesheet;
  }

  const stylesheetPath = join(assetsDir, stylesheet);
  const contents = await readFile(stylesheetPath);
  const hash = createHash("sha256").update(contents).digest("hex").slice(0, 8);
  const fingerprintedStylesheet = stylesheet.replace(/\.css$/, `-${hash}.css`);

  await rename(stylesheetPath, join(assetsDir, fingerprintedStylesheet));
  return fingerprintedStylesheet;
}

async function fingerprintLogo(filename: string) {
  const svgPath = join(srcDir, "assets", filename);
  const contents = await readFile(svgPath);
  const hash = createHash("sha256").update(contents).digest("hex").slice(0, 8);
  const name = filename.replace(/\.svg$/, "");
  const fingerprintedName = `${name}-${hash}.svg`;
  await copyFile(svgPath, join(assetsDir, fingerprintedName));
  return `/assets/${fingerprintedName}`;
}
