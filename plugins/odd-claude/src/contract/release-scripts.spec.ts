// Black-box tests of the release scripts (release-payload, bump-version), moved from installer/release-scripts.spec.ts.
import { test } from "node:test";
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { createHash } from "node:crypto";
import { cpSync, existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { basename, dirname, join } from "node:path";
import { entry, IMPL, PLUGIN_ROOT } from "./impl.testkit.js";

// The shipped payload top-level items, frozen here as the contract (the in-process installer/payload.ts list stays tested there).
const PAYLOAD_ITEMS: readonly string[] = ["dist", "agents", "workflows", "skills", "claude-md", "rules", "output-styles", "support", "hooks", "statusline", "package.json"];

// The cases below drive the TS scripts (compiled dist/, package.json, plugin.json, marketplace.json, npm build); under py the Python
// scripts have no such inputs, so these are skipped with this reason and the py variants at the end of the file assert the S2 behaviour.
const skip = IMPL === "py" ? "TS-only by construction (dist/ drift, npm build, package.json/plugin.json/marketplace.json); see the py variants below" : false;

const sha = (b: Buffer): string => createHash("sha256").update(b).digest("hex");
// `script` is the plugin-relative path inside the temp layout, where makeRepo copied the entry script.
const run = (cwd: string, script: string, args: string[]) => spawnSync(entry(script.includes("bump") ? "bump-version" : "release-payload").command, [script, ...args], { cwd, encoding: "utf8" });
const tar = (args: string[]): string => {
  const r = spawnSync("tar", args, { encoding: "utf8", maxBuffer: 64 * 1024 * 1024 });
  assert.equal(r.status, 0, r.stderr);
  return r.stdout;
};

/** A temp layout `<root>/plugins/odd-claude/{scripts,dist,...}` with a small fake payload and a real copy of the compiled installer. */
function makeRepo() {
  const root = mkdtempSync(join(tmpdir(), "odd-rel-"));
  const plugin = join(root, "plugins", "odd-claude");
  mkdirSync(join(plugin, "scripts"), { recursive: true });
  for (const [name, file] of [["release-payload", "release-payload.mjs"], ["bump-version", "bump-version.mjs"]] as const) cpSync(entry(name).args[0]!, join(plugin, "scripts", file));
  for (const d of ["installer", "lib"]) cpSync(join(PLUGIN_ROOT, "dist", d), join(plugin, "dist", d), { recursive: true });
  const put = (rel: string, body: string, mode = 0o644) => {
    mkdirSync(dirname(join(plugin, rel)), { recursive: true });
    writeFileSync(join(plugin, rel), body, { mode });
  };
  put("agents/odd-worker.md", "worker ${CLAUDE_PLUGIN_ROOT}\n");
  put("support/a/b.md", "doc\n");
  put("hooks/run.sh", "#!/bin/sh\n", 0o755);
  put("package.json", '{\n  "name": "odd-claude",\n  "version": "5.3.0",\n  "scripts": { "build": "node -e 0" }\n}\n');
  put("node_modules/x/index.js", "never shipped\n");
  put("src/not-shipped.ts", "x\n");
  // The release script requires dist/ to match what the build produces, judged by git.
  for (const g of [["init", "-q"], ["add", "dist"], ["-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "dist"]]) spawnSync("git", g, { cwd: plugin });
  return { root, plugin, put, done: () => rmSync(root, { recursive: true, force: true }) };
}

test("release-payload: tarball has the versioned top dir with only PAYLOAD_ITEMS and checksums verify", { skip }, () => {
  const r = makeRepo();
  try {
    const out = join(r.root, "out");
    const bundle = join(r.root, "b.mjs");
    writeFileSync(bundle, "// bundle\n");
    const res = run(r.plugin, "scripts/release-payload.mjs", ["--version", "5.3.0", "--out", out, "--bundle", bundle]);
    assert.equal(res.status, 0, res.stderr);
    const tgz = join(out, "odd-claude-payload-5.3.0.tar.gz");
    const names = tar(["-tzf", tgz]).split("\n").filter(Boolean).filter((n) => !n.endsWith("/")).sort();
    for (const n of ["agents/odd-worker.md", "support/a/b.md", "hooks/run.sh", "package.json"]) assert.ok(names.includes(`odd-claude-5.3.0/${n}`), n);
    assert.ok(names.some((n) => n.startsWith("odd-claude-5.3.0/dist/installer/payload.js")));
    for (const n of names) {
      assert.ok(n.startsWith("odd-claude-5.3.0/"), n);
      assert.ok((PAYLOAD_ITEMS).includes(n.split("/")[1]!), `unexpected top item in ${n}`);
    }
    // content is raw (placeholders unresolved) and the exec bit survives
    const ex = mkdtempSync(join(tmpdir(), "odd-rel-x-"));
    try {
      tar(["-xzf", tgz, "-C", ex]);
      assert.equal(readFileSync(join(ex, "odd-claude-5.3.0/agents/odd-worker.md"), "utf8"), "worker ${CLAUDE_PLUGIN_ROOT}\n");
      assert.equal(statSync(join(ex, "odd-claude-5.3.0/hooks/run.sh")).mode & 0o111, 0o111);
    } finally {
      rmSync(ex, { recursive: true, force: true });
    }
    const lines = readFileSync(join(out, "checksums.txt"), "utf8").trim().split("\n");
    assert.deepEqual(lines.map((l) => l.split("  ")[1]).sort(), ["odd-claude-payload-5.3.0.tar.gz", "odd-claude.mjs"]);
    for (const l of lines) {
      const [h, f] = l.split("  ");
      assert.equal(h, sha(readFileSync(join(out, f!))), f);
    }
    assert.equal(readFileSync(join(out, "odd-claude.mjs"), "utf8"), "// bundle\n");
  } finally {
    r.done();
  }
});

test("release-payload: deterministic output", { skip }, () => {
  const r = makeRepo();
  try {
    const a = join(r.root, "a");
    const b = join(r.root, "b");
    const bundle = join(r.root, "b.mjs");
    writeFileSync(bundle, "// bundle\n");
    assert.equal(run(r.plugin, "scripts/release-payload.mjs", ["--version", "1.0.0", "--out", a, "--bundle", bundle]).status, 0);
    assert.equal(run(r.plugin, "scripts/release-payload.mjs", ["--version", "1.0.0", "--out", b, "--bundle", bundle]).status, 0);
    assert.equal(readFileSync(join(a, "checksums.txt"), "utf8"), readFileSync(join(b, "checksums.txt"), "utf8"));
  } finally {
    r.done();
  }
});

test("release-payload: --bundle is required, writing nothing", { skip }, () => {
  const r = makeRepo();
  try {
    const out = join(r.root, "out");
    const res = run(r.plugin, "scripts/release-payload.mjs", ["--version", "1.0.0", "--out", out]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /--bundle <path> is required/);
    assert.equal(existsSync(out), false);
  } finally {
    r.done();
  }
});

test("release-payload: fails when dist/ has an untracked new file", { skip }, () => {
  const r = makeRepo();
  try {
    const out = join(r.root, "out");
    const bundle = join(r.root, "b.mjs");
    writeFileSync(bundle, "// bundle\n");
    writeFileSync(join(r.plugin, "dist", "installer", "new-file.js"), "// new\n");
    const res = run(r.plugin, "scripts/release-payload.mjs", ["--version", "1.0.0", "--out", out, "--bundle", bundle]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /dist\/ is stale/);
    assert.equal(existsSync(out), false);
  } finally {
    r.done();
  }
});

test("release-payload: --bundle without a value is rejected, writing nothing", { skip }, () => {
  const r = makeRepo();
  try {
    const out = join(r.root, "out");
    const res = run(r.plugin, "scripts/release-payload.mjs", ["--version", "1.0.0", "--out", out, "--bundle"]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /--bundle <path> is required/);
    assert.equal(existsSync(out), false);
  } finally {
    r.done();
  }
});

test("release-payload: a failing build stops the release, writing nothing", { skip }, () => {
  const r = makeRepo();
  try {
    const out = join(r.root, "out");
    const bundle = join(r.root, "b.mjs");
    writeFileSync(bundle, "// bundle\n");
    r.put("package.json", '{\n  "name": "odd-claude",\n  "version": "5.3.0",\n  "scripts": { "build": "node -e \\"process.exit(2)\\"" }\n}\n');
    const res = run(r.plugin, "scripts/release-payload.mjs", ["--version", "1.0.0", "--out", out, "--bundle", bundle]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /build failed/);
    assert.equal(existsSync(out), false);
  } finally {
    r.done();
  }
});

test("release-payload: fails when the build leaves dist/ different from what is committed", { skip }, () => {
  const r = makeRepo();
  try {
    const out = join(r.root, "out");
    const bundle = join(r.root, "b.mjs");
    writeFileSync(bundle, "// bundle\n");
    writeFileSync(join(r.plugin, "dist", "installer", "update.js"), "// stale\n");
    const res = run(r.plugin, "scripts/release-payload.mjs", ["--version", "1.0.0", "--out", out, "--bundle", bundle]);
    assert.notEqual(res.status, 0);
    assert.match(res.stderr, /dist\/ is stale/);
    assert.equal(existsSync(out), false);
  } finally {
    r.done();
  }
});

test("release-payload: rejects a missing or unsafe version, writing nothing", { skip }, () => {
  const r = makeRepo();
  try {
    const out = join(r.root, "out");
    const none = run(r.plugin, "scripts/release-payload.mjs", ["--out", out]);
    assert.notEqual(none.status, 0);
    assert.match(none.stderr, /--version/);
    const bad = run(r.plugin, "scripts/release-payload.mjs", ["--version", "../x", "--out", out]);
    assert.notEqual(bad.status, 0);
    assert.match(bad.stderr, /invalid version/);
    assert.equal(existsSync(out), false);
  } finally {
    r.done();
  }
});

const pj = (root: string): string => JSON.parse(readFileSync(join(root, "plugins/odd-claude/package.json"), "utf8")).version as string;

test("bump-version: updates package.json, plugin.json and marketplace.json preserving format", { skip }, () => {
  const r = makeRepo();
  try {
    r.put(".claude-plugin/plugin.json", '{\n  "name": "odd-claude",\n  "version": "5.3.0"\n}\n');
    mkdirSync(join(r.root, ".claude-plugin"), { recursive: true });
    writeFileSync(join(r.root, ".claude-plugin/marketplace.json"), '{\n  "plugins": [\n    { "name": "odd-claude", "version": "5.3.0" }\n  ]\n}\n');
    const res = run(r.plugin, "scripts/bump-version.mjs", ["5.4.0"]);
    assert.equal(res.status, 0, res.stderr);
    assert.equal(pj(r.root), "5.4.0");
    assert.equal(readFileSync(join(r.plugin, ".claude-plugin/plugin.json"), "utf8"), '{\n  "name": "odd-claude",\n  "version": "5.4.0"\n}\n');
    assert.match(readFileSync(join(r.root, ".claude-plugin/marketplace.json"), "utf8"), /"version": "5.4.0" \}/);
  } finally {
    r.done();
  }
});

test("bump-version: tolerates missing plugin.json and marketplace.json", { skip }, () => {
  const r = makeRepo();
  try {
    const res = run(r.plugin, "scripts/bump-version.mjs", ["6.0.0-rc.1"]);
    assert.equal(res.status, 0, res.stderr);
    assert.equal(pj(r.root), "6.0.0-rc.1");
    assert.equal(existsSync(join(r.plugin, ".claude-plugin")), false);
  } finally {
    r.done();
  }
});

test("bump-version: rejects bad semver and downgrades, leaving files untouched; --allow-downgrade permits", { skip }, () => {
  const r = makeRepo();
  try {
    for (const v of ["5.4", "v5.4.0", "01.2.3", "x"]) {
      const res = run(r.plugin, "scripts/bump-version.mjs", [v]);
      assert.notEqual(res.status, 0, v);
      assert.match(res.stderr, /invalid semver/);
    }
    const down = run(r.plugin, "scripts/bump-version.mjs", ["5.2.9"]);
    assert.notEqual(down.status, 0);
    assert.match(down.stderr, /downgrade/);
    assert.notEqual(run(r.plugin, "scripts/bump-version.mjs", ["5.3.0-rc.1"]).status, 0, "a prerelease of the same version is lower");
    assert.equal(pj(r.root), "5.3.0");
    const ok = run(r.plugin, "scripts/bump-version.mjs", ["5.2.9", "--allow-downgrade"]);
    assert.equal(ok.status, 0, ok.stderr);
    assert.equal(pj(r.root), "5.2.9");
  } finally {
    r.done();
  }
});

// py variants: scripts/release_payload.py and scripts/bump_version.py copied into a temp repo layout, `uv` faked on PATH (no real build, no network).
if (IMPL === "py") {
  const FAKE_UV = '#!/bin/sh\n[ -z "${FAKE_UV_FAIL:-}" ] || { echo "uv exploded" >&2; exit 3; }\nwhile [ $# -gt 0 ]; do [ "$1" = "--out-dir" ] && out="$2"; shift; done\nmkdir -p "$out"\nprintf wheel > "$out/odd_claude-${FAKE_WHEEL_VERSION}-py3-none-any.whl"\n';
  const PYPROJECT = '[project]\nname = "odd-claude"\nversion = "5.3.0"\n';

  function makePyRepo() {
    const root = mkdtempSync(join(tmpdir(), "odd-relpy-"));
    mkdirSync(join(root, "scripts"), { recursive: true });
    for (const n of ["release-payload", "bump-version"] as const) cpSync(entry(n).args[0]!, join(root, "scripts", basename(entry(n).args[0]!)));
    const put = (rel: string, body: string, mode = 0o644) => {
      mkdirSync(dirname(join(root, rel)), { recursive: true });
      writeFileSync(join(root, rel), body, { mode });
    };
    put("plugins/odd-claude/agents/odd-worker.md", "worker ${CLAUDE_PLUGIN_ROOT}\n");
    put("plugins/odd-claude/support/a/b.md", "doc\n");
    put("plugins/odd-claude/hooks/run.sh", "#!/bin/sh\n", 0o755);
    put("plugins/odd-claude/node_modules/x/index.js", "never shipped\n");
    put("pyproject.toml", PYPROJECT);
    put("fakebin/uv", FAKE_UV, 0o755);
    return { root, put, done: () => rmSync(root, { recursive: true, force: true }) };
  }
  const runPy = (r: { root: string }, name: "release-payload" | "bump-version", args: string[], env: Record<string, string> = {}) =>
    spawnSync(entry(name).command, [join(r.root, "scripts", basename(entry(name).args[0]!)), ...args], {
      cwd: r.root,
      encoding: "utf8",
      env: { PATH: `${join(r.root, "fakebin")}:/usr/bin:/bin`, HOME: r.root, FAKE_WHEEL_VERSION: "5.3.0", ...env },
    });
  const pyVersion = (r: { root: string }): string => /^version = "(.*)"$/m.exec(readFileSync(join(r.root, "pyproject.toml"), "utf8"))![1]!;

  test("py release-payload: writes the wheel, the versioned payload tarball (only PAYLOAD_ITEMS plus VERSION) and verifying checksums", () => {
    const r = makePyRepo();
    try {
      const out = join(r.root, "out");
      const res = runPy(r, "release-payload", ["--version", "5.3.0", "--bundle", out]);
      assert.equal(res.status, 0, res.stderr);
      const tgz = join(out, "odd-claude-payload-5.3.0.tar.gz");
      const names = tar(["-tzf", tgz]).split("\n").filter(Boolean).filter((n) => !n.endsWith("/")).sort();
      assert.deepEqual(names, ["odd-claude-5.3.0/VERSION", "odd-claude-5.3.0/agents/odd-worker.md", "odd-claude-5.3.0/hooks/run.sh", "odd-claude-5.3.0/support/a/b.md"]);
      const ex = mkdtempSync(join(tmpdir(), "odd-relpy-x-"));
      try {
        tar(["-xzf", tgz, "-C", ex]);
        assert.equal(readFileSync(join(ex, "odd-claude-5.3.0/VERSION"), "utf8"), "5.3.0\n");
        assert.equal(readFileSync(join(ex, "odd-claude-5.3.0/agents/odd-worker.md"), "utf8"), "worker ${CLAUDE_PLUGIN_ROOT}\n");
        assert.equal(statSync(join(ex, "odd-claude-5.3.0/hooks/run.sh")).mode & 0o111, 0o111);
      } finally {
        rmSync(ex, { recursive: true, force: true });
      }
      const lines = readFileSync(join(out, "checksums.txt"), "utf8").trim().split("\n");
      assert.deepEqual(lines.map((l) => l.split("  ")[1]), ["odd-claude-payload-5.3.0.tar.gz", "odd_claude-5.3.0-py3-none-any.whl"]);
      for (const l of lines) {
        const [h, f] = l.split("  ");
        assert.equal(h, sha(readFileSync(join(out, f!))), f);
      }
    } finally {
      r.done();
    }
  });

  test("py release-payload: deterministic output", () => {
    const r = makePyRepo();
    try {
      for (const d of ["a", "b"]) assert.equal(runPy(r, "release-payload", ["--version", "5.3.0", "--bundle", join(r.root, d)]).status, 0);
      for (const n of ["odd-claude-payload-5.3.0.tar.gz", "checksums.txt"]) assert.deepEqual(readFileSync(join(r.root, "a", n)), readFileSync(join(r.root, "b", n)));
    } finally {
      r.done();
    }
  });

  test("py release-payload: a missing --bundle, a --bundle without a value, a missing or unsafe version and a failing build write nothing", () => {
    const r = makePyRepo();
    try {
      const out = join(r.root, "out");
      const cases: Array<[string[], RegExp, Record<string, string>?]> = [
        [["--version", "5.3.0"], /--bundle <path> is required/],
        [["--version", "5.3.0", "--bundle"], /--bundle <path> is required/],
        [["--bundle", out], /--version <v> is required/],
        [["--version", "../x", "--bundle", out], /invalid version/],
        [["--version", "5.3.0", "--bundle", out], /uv exploded/, { FAKE_UV_FAIL: "1" }],
        [["--version", "6.0.0", "--bundle", out], /bump pyproject\.toml first/],
      ];
      for (const [args, msg, env] of cases) {
        const res = runPy(r, "release-payload", args, env);
        assert.notEqual(res.status, 0, args.join(" "));
        assert.match(res.stderr, msg);
        assert.equal(existsSync(out), false, args.join(" "));
      }
    } finally {
      r.done();
    }
  });

  test("py bump-version: updates pyproject.toml preserving format; rejects bad semver and downgrades untouched; --allow-downgrade permits", () => {
    const r = makePyRepo();
    try {
      const ok = runPy(r, "bump-version", ["5.4.0"]);
      assert.equal(ok.status, 0, ok.stderr);
      assert.equal(readFileSync(join(r.root, "pyproject.toml"), "utf8"), PYPROJECT.replace("5.3.0", "5.4.0"));
      for (const v of ["5.4", "v5.4.0", "01.2.3", "x"]) {
        const res = runPy(r, "bump-version", [v]);
        assert.notEqual(res.status, 0, v);
        assert.match(res.stderr, /invalid semver/);
      }
      assert.match(runPy(r, "bump-version", ["5.3.9"]).stderr, /downgrade/);
      assert.notEqual(runPy(r, "bump-version", ["5.4.0-rc.1"]).status, 0, "a prerelease of the same version is lower");
      assert.equal(pyVersion(r), "5.4.0");
      assert.equal(runPy(r, "bump-version", ["5.3.9", "--allow-downgrade"]).status, 0);
      assert.equal(pyVersion(r), "5.3.9");
    } finally {
      r.done();
    }
  });
}
