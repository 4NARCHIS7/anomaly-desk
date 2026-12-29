import { readdirSync, readFileSync, statSync } from "node:fs";
import { extname, join, relative, resolve } from "node:path";
import { gzipSync } from "node:zlib";

const DIST_DIR = resolve(process.cwd(), "dist");
const MAX_GZIP_BYTES = 120 * 1024; // 120 KB strict JS + CSS gzip budget

// Only benign non-CDN/non-asset URI references are allowed in built output:
// - XML/SVG standard namespaces (w3.org)
// - Explicit user-action navigation deep-links (https://t.me/)
// - React internal doc links embedded in react-dom error strings (react.dev)
const ALLOWED_EXTERNAL_PREFIXES = [
  "http://www.w3.org/",
  "https://www.w3.org/",
  "https://t.me/",
  "https://react.dev/",
];

// Explicit forbidden CDN / external asset hosts that must NEVER appear
const FORBIDDEN_CDN_PATTERNS = [
  /fonts\.googleapis\.com/i,
  /fonts\.gstatic\.com/i,
  /cdn\.jsdelivr\.net/i,
  /unpkg\.com/i,
  /cdnjs\.cloudflare\.com/i,
  /ajax\.googleapis\.com/i,
  /stackpath\.bootstrapcdn\.com/i,
  /use\.fontawesome\.com/i,
];

function walk(dir) {
  const entries = readdirSync(dir);
  const files = [];
  for (const entry of entries) {
    const full = join(dir, entry);
    const st = statSync(full);
    if (st.isDirectory()) {
      files.push(...walk(full));
    } else {
      files.push(full);
    }
  }
  return files;
}

const allFiles = walk(DIST_DIR);
if (allFiles.length === 0) {
  console.error("FAIL: dist/ is empty. Run `npm run build` first.");
  process.exit(1);
}

// 1. Measure JS + CSS gzip budget
let totalRawBytes = 0;
let totalGzipBytes = 0;
const bundleRows = [];

for (const file of allFiles) {
  const ext = extname(file).toLowerCase();
  if (ext === ".js" || ext === ".css") {
    const buf = readFileSync(file);
    const gz = gzipSync(buf, { level: 9 });
    totalRawBytes += buf.length;
    totalGzipBytes += gz.length;
    bundleRows.push({
      file: relative(DIST_DIR, file),
      rawKb: (buf.length / 1024).toFixed(2),
      gzipKb: (gz.length / 1024).toFixed(2),
    });
  }
}

// 2. Verify self-hosted .woff2 fonts exist in dist/fonts/
const fontFiles = allFiles.filter((f) => extname(f).toLowerCase() === ".woff2");
let totalFontBytes = 0;
for (const ff of fontFiles) {
  totalFontBytes += statSync(ff).size;
}

// 3. Scan built HTML/JS/CSS/SVG for external CDN / asset URLs
const violations = [];
const URL_REGEX = /https?:\/\/[^\s"'`)<>\\]+/gi;
const PROTOCOL_REL_ATTR_REGEX = /(?:href|src|url)\s*[=(]\s*["']?\/\/[^\s"'`)]+/gi;

for (const file of allFiles) {
  const ext = extname(file).toLowerCase();
  if (![".html", ".js", ".css", ".svg"].includes(ext)) continue;
  const rawText = readFileSync(file, "utf8");
  const rel = relative(DIST_DIR, file);

  for (const pat of FORBIDDEN_CDN_PATTERNS) {
    if (pat.test(rawText)) {
      violations.push(`${rel}: matched forbidden CDN pattern ${pat}`);
    }
  }

  // Strip CSS MIT license banner comments (e.g. /*! tailwindcss v4 | https://tailwindcss.com */)
  // while keeping all CSS rules, @import, and url(...) declarations intact.
  const scanText = ext === ".css" ? rawText.replace(/\/\*![\s\S]*?\*\//g, "") : rawText;

  for (const match of scanText.matchAll(URL_REGEX)) {
    const url = match[0];
    const allowed = ALLOWED_EXTERNAL_PREFIXES.some((prefix) => url.startsWith(prefix));
    if (!allowed) {
      violations.push(`${rel}: unexpected external URL "${url}"`);
    }
  }

  for (const match of scanText.matchAll(PROTOCOL_REL_ATTR_REGEX)) {
    violations.push(`${rel}: protocol-relative external asset "${match[0]}"`);
  }
}

console.log("=== AnomalyDesk Frontend Bundle & Zero-CDN Gate ===");
for (const row of bundleRows) {
  console.log(`  ${row.file.padEnd(36)} raw=${row.rawKb} KB  gzip=${row.gzipKb} KB`);
}
console.log(
  `  TOTAL JS+CSS: raw=${(totalRawBytes / 1024).toFixed(2)} KB, ` +
    `gzip=${(totalGzipBytes / 1024).toFixed(2)} KB / ${(MAX_GZIP_BYTES / 1024).toFixed(0)} KB budget`,
);
console.log(
  `  Self-hosted fonts: ${fontFiles.length} .woff2 files (${(totalFontBytes / 1024).toFixed(1)} KB total)`,
);

let failed = false;
if (totalGzipBytes > MAX_GZIP_BYTES) {
  console.error(
    `FAIL: JS+CSS gzip size (${totalGzipBytes} B) exceeds limit (${MAX_GZIP_BYTES} B).`,
  );
  failed = true;
}
if (fontFiles.length < 2) {
  console.error("FAIL: Expected self-hosted Inter & JetBrains Mono .woff2 fonts in dist/fonts/.");
  failed = true;
}
if (violations.length > 0) {
  console.error("FAIL: External CDN/asset URL violations detected:");
  for (const v of violations) {
    console.error(`  - ${v}`);
  }
  failed = true;
}

if (failed) {
  process.exit(1);
}

console.log("PASS: Bundle <= 120 KB gzip, self-hosted .woff2 verified, 0 external CDN/asset URLs.");
