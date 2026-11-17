// Build the existing Tailwind input through its official PostCSS integration.
import { watch } from "node:fs";
import { on } from "node:events";
import { mkdir, readFile, rename, rm, writeFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import postcss from "postcss";
import tailwindcss from "@tailwindcss/postcss";

const root = fileURLToPath(new URL("../", import.meta.url));
const { values } = parseArgs({ options: {
  input: { type: "string", short: "i", default: "frontend/v2/styles/tailwind.input.css" },
  output: { type: "string", short: "o", default: "frontend/v2/styles/tailwind.generated.css" },
  watch: { type: "boolean", short: "w", default: false },
  minify: { type: "boolean", default: true },
} });
const input = path.resolve(root, values.input);
const output = path.resolve(root, values.output);
const temporary = `${output}.tmp-${process.pid}`;

async function build() {
  const source = await readFile(input, "utf8");
  const result = await postcss([
    tailwindcss({ base: root, optimize: { minify: values.minify } }),
  ]).process(source, { from: input, to: output, map: false });
  await mkdir(path.dirname(output), { recursive: true });
  try {
    await writeFile(temporary, result.css);
    await rename(temporary, output);
  } finally {
    await rm(temporary, { force: true });
  }
  console.log(`CSS generated: ${path.relative(root, output)}`);
}

const watcher = values.watch ? watch(path.join(root, "frontend/v2"), { recursive: true }) : null;
const events = watcher ? on(watcher, "change") : null;
try {
  await build();
  if (events) {
    for await (const [, filename] of events) {
      const changed = path.resolve(root, "frontend/v2", filename || "");
      if (changed === output || !/\.(?:css|html|m?js)$/.test(changed)) continue;
      try { await build(); }
      catch (error) { console.error(error.message); }
    }
  }
} finally {
  watcher?.close();
}
