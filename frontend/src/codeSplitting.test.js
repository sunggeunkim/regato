import { describe, it, expect } from "vitest";
import { readFileSync, existsSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const SRC = dirname(fileURLToPath(import.meta.url));

// What the browser has to download before it can draw anything is whatever is
// reachable from the entry by *static* import. A page reached only through
// `import(...)` is its own file and is fetched when somebody opens it; a page
// reached by `import X from "./pages/X"` anywhere along that chain is back in
// the first bundle, and nothing says so - the app still works, the build still
// succeeds, and the only evidence is a larger file.
//
// So the rule is checked as the graph rather than as the text of any one file.
const STATIC_IMPORT = [
  // import X from "./y" / import { a } from "./y" - but not import("./y")
  /^\s*import\s+[^("'\s][^;]*?\s+from\s+["']([^"']+)["']/gm,
  // import "./y" - a side-effect import
  /^\s*import\s+["']([^"']+)["']/gm,
  // export { a } from "./y"
  /^\s*export\s+[^;]*?\s+from\s+["']([^"']+)["']/gm,
];

function specifiersIn(source) {
  const found = [];
  for (const pattern of STATIC_IMPORT) {
    for (const match of source.matchAll(pattern)) found.push(match[1]);
  }
  return found;
}

function resolveSpecifier(fromFile, specifier) {
  if (!specifier.startsWith(".")) return null; // a package, not our code
  const base = resolve(dirname(fromFile), specifier);
  for (const candidate of [base, `${base}.js`, `${base}.jsx`, join(base, "index.js")]) {
    if (existsSync(candidate) && !candidate.endsWith("/")) return candidate;
  }
  return null;
}

/** Every file of ours the browser must have before `entry` can run. */
function staticallyReachableFrom(entry) {
  const seen = new Set();
  const stack = [resolve(SRC, entry)];
  while (stack.length) {
    const file = stack.pop();
    if (seen.has(file)) continue;
    seen.add(file);
    if (!/\.jsx?$/.test(file)) continue;
    for (const specifier of specifiersIn(readFileSync(file, "utf8"))) {
      const target = resolveSpecifier(file, specifier);
      if (target) stack.push(target);
    }
  }
  return new Set([...seen].map((f) => relative(SRC, f)));
}

const PAGES = [
  "pages/LoginPage.jsx",
  "pages/PendingPage.jsx",
  "pages/DashboardPage.jsx",
  "pages/JobDetailPage.jsx",
  "pages/ProjectPage.jsx",
  "pages/ClipLibraryPage.jsx",
  "pages/ABTestPage.jsx",
  "pages/AdminPage.jsx",
  "pages/TenantPage.jsx",
  "pages/ProfilePage.jsx",
];

describe("the first bundle", () => {
  const shell = staticallyReachableFrom("main.jsx");

  it("carries no page", () => {
    expect([...shell].filter((f) => f.startsWith("pages/"))).toEqual([]);
  });

  it("carries no clip editor", () => {
    expect(shell.has("components/UnifiedClipEditor.jsx")).toBe(false);
  });

  it("still carries what every page needs", () => {
    // Not vacuous: the walk does reach things, it just does not reach a page.
    for (const file of ["App.jsx", "contexts/AuthContext.jsx", "api.js", "pageChunk.js"]) {
      expect(shell.has(file)).toBe(true);
    }
  });
});

describe("the clip editor", () => {
  it("is not pulled in by any page", () => {
    for (const page of PAGES) {
      const reachable = staticallyReachableFrom(page);
      expect({ page, editor: reachable.has("components/UnifiedClipEditor.jsx") })
        .toEqual({ page, editor: false });
    }
  });

  it("is what a card would have pulled in - the walk sees the card", () => {
    // The card is where the editor was imported, so a walk that could not see
    // the card could not see the regression either.
    expect(staticallyReachableFrom("pages/JobDetailPage.jsx")).toContain(
      "components/ClipCard.jsx",
    );
  });
});

describe("the walk itself", () => {
  it("distinguishes a static import from a dynamic one", () => {
    const source = [
      'import A from "./a";',
      'const b = () => import("./b");',
      'export { c } from "./c";',
      'import "./d.css";',
    ].join("\n");
    expect(specifiersIn(source)).toEqual(["./a", "./d.css", "./c"]);
  });
});
