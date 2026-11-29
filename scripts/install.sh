#!/bin/sh
# odd-claude v10 bootstrap: installs the Python release (wheel + payload) and a launcher, then runs it.
#   sh scripts/install.sh [--version <v>] [--repo <owner/name>] [--no-run] [--help] [-- <odd-claude args>]
# Needs uv and an authenticated gh (the repo is private); no node. It never touches ~/.claude;
# `odd-claude install` does that.
set -eu

DEFAULT_REPO="carsimax/odd-plugin"
REPO="${ODD_CLAUDE_REPO:-$DEFAULT_REPO}"
HOME_DIR="${ODD_CLAUDE_HOME:-$HOME/.odd-claude}"
BIN_DIR="${ODD_CLAUDE_BIN_DIR:-$HOME/.local/bin}"
VERSION=""
RUN=1

die() { printf 'odd-claude install: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'USAGE'
Usage: install.sh [options] [-- odd-claude args]

  --version <v>      install release v<v> (default: latest)
  --repo <o/n>       GitHub repository (default: carsimax/odd-plugin, or $ODD_CLAUDE_REPO)
  --no-run           install only; do not run `odd-claude install --yes` afterwards
  --help             show this help

Any other argument is passed to odd-claude instead of `install --yes`.
Environment: ODD_CLAUDE_HOME (default ~/.odd-claude), ODD_CLAUDE_BIN_DIR (default ~/.local/bin).
Requires uv and an authenticated gh (run `gh auth login`).
USAGE
}

while [ $# -gt 0 ]; do
  case "$1" in
    --version) [ $# -ge 2 ] || die "--version needs a value"; VERSION="$2"; shift 2 ;;
    --repo) [ $# -ge 2 ] || die "--repo needs a value"; REPO="$2"; shift 2 ;;
    --no-run) RUN=0; shift ;;
    --help|-h) usage; exit 0 ;;
    --) shift; break ;;
    *) break ;;
  esac
done

case "$(uname -s)" in
  Darwin|Linux) ;;
  *) die "unsupported platform $(uname -s); only macOS and Linux are supported" ;;
esac

command -v uv >/dev/null 2>&1 || die "uv is required. Install it from https://docs.astral.sh/uv and retry."
command -v gh >/dev/null 2>&1 || die "gh (GitHub CLI) is required because the repository is private. Install it from https://cli.github.com, then run: gh auth login"
gh auth status >/dev/null 2>&1 || die "gh is not authenticated. Run: gh auth login"

case "$REPO" in
  */*) ;;
  *) die "invalid repository '$REPO' (expected owner/name)" ;;
esac
case "$HOME_DIR$BIN_DIR" in
  *[\"\$\`\\]*) die "ODD_CLAUDE_HOME and ODD_CLAUDE_BIN_DIR must not contain quotes, \$, backticks or backslashes" ;;
esac

if [ -n "$VERSION" ]; then
  TAG="v${VERSION#v}"
else
  TAG=$(gh release view --repo "$REPO" --json tagName -q .tagName) || die "could not resolve the latest release of $REPO"
  [ -n "$TAG" ] || die "no release found in $REPO"
fi
V="${TAG#v}"
WHEEL="odd_claude-$V-py3-none-any.whl"
PAYLOAD="odd-claude-payload-$V.tar.gz"

TMP=$(mktemp -d)
BUILDING=""
OLD=""
# Idempotent: removes only what this run created and restores a version dir that existed before.
cleanup() {
  rm -rf "$TMP"
  if [ -n "$BUILDING" ]; then BUILDING=""; rm -rf "$VDIR"; fi
  if [ -n "$OLD" ] && [ -e "$OLD" ] && [ ! -e "$VDIR" ]; then mv "$OLD" "$VDIR"; fi
  OLD=""
}
trap cleanup EXIT
trap 'cleanup; exit 129' HUP
trap 'cleanup; exit 130' INT
trap 'cleanup; exit 143' TERM

printf 'Downloading odd-claude %s from %s\n' "$TAG" "$REPO"
gh release download "$TAG" --repo "$REPO" --dir "$TMP" --pattern "$WHEEL" --pattern "$PAYLOAD" --pattern checksums.txt \
  || die "download of $TAG failed"
for f in "$WHEEL" "$PAYLOAD" checksums.txt; do
  [ -f "$TMP/$f" ] || {
    [ "$f" = "$WHEEL" ] && die "release $TAG has no $f: it is not a v10 release. To install v9 run: gh api 'repos/$REPO/contents/scripts/install.sh?ref=v9.2.0' -H 'Accept: application/vnd.github.raw' | sh -s -- --version 9.2.0"
    die "release $TAG has no $f"
  }
done

sha256() {
  if command -v sha256sum >/dev/null 2>&1; then sha256sum "$1" | cut -d' ' -f1
  elif command -v shasum >/dev/null 2>&1; then shasum -a 256 "$1" | cut -d' ' -f1
  else die "sha256sum or shasum is required to verify the download"
  fi
}

# Verify both assets before anything is written under the install root.
for f in "$WHEEL" "$PAYLOAD"; do
  EXPECTED=$(awk -v n="$f" '$2 == n || $2 == "*" n { print $1; exit }' "$TMP/checksums.txt")
  [ -n "$EXPECTED" ] || die "checksums.txt has no entry for $f; refusing to install"
  ACTUAL=$(sha256 "$TMP/$f")
  [ "$ACTUAL" = "$EXPECTED" ] || die "checksum mismatch for $f (expected $EXPECTED, got $ACTUAL); refusing to install"
done

VDIR="$HOME_DIR/versions/$V"
# The payload must hold exactly one top-level dir (odd-claude-<v>/); it is stripped on extraction.
TOPS=$(tar -tzf "$TMP/$PAYLOAD" | awk -F/ 'NF < 2 || $1 == "" || $1 == "." || $1 == ".." { print "!"; next } { print $1 }' | sort -u) \
  || die "could not read $PAYLOAD"
[ "$TOPS" = "odd-claude-$V" ] || die "payload $PAYLOAD must contain exactly one top-level directory, odd-claude-$V; refusing to install"

if [ "$(readlink "$HOME_DIR/current" 2>/dev/null || true)" = "versions/$V" ] && [ -x "$VDIR/venv/bin/odd-claude" ]; then
  printf 'odd-claude %s is already installed; keeping it\n' "$V"
else
  mkdir -p "$HOME_DIR/versions"
  if [ -e "$VDIR" ]; then OLD="$HOME_DIR/versions/.$V.old-$$"; mv "$VDIR" "$OLD"; fi
  mkdir -p "$VDIR"
  BUILDING=1
  uv venv --clear "$VDIR/venv" || die "uv venv failed"
  uv pip install --python "$VDIR/venv/bin/python" "$TMP/$WHEEL" || die "installing the wheel failed"
  tar -xzf "$TMP/$PAYLOAD" --strip-components=1 -C "$VDIR" || die "extracting the payload failed"
  ln -sfn "versions/$V" "$HOME_DIR/current"
  BUILDING=""
  [ -z "$OLD" ] || rm -rf "$OLD"
fi
mkdir -p "$BIN_DIR"

LAUNCHER="$BIN_DIR/odd-claude"
LSTAGE="$BIN_DIR/.odd-claude.$$"
# After a rollback to v9 `current` has no venv: run the v9 bundle (`bin/` survives rollback; only a purge removes it) or say what to do.
cat > "$LSTAGE" <<LAUNCHER_EOF
#!/bin/sh
if [ -x "$HOME_DIR/current/venv/bin/odd-claude" ]; then exec "$HOME_DIR/current/venv/bin/odd-claude" "\$@"; fi
if [ -f "$HOME_DIR/bin/odd-claude.mjs" ]; then exec node "$HOME_DIR/bin/odd-claude.mjs" "\$@"; fi
echo "odd-claude: no v10 install under $HOME_DIR/current (rolled back to v9?) and no v9 bundle at $HOME_DIR/bin/odd-claude.mjs; reinstall with scripts/install.sh" >&2
exit 1
LAUNCHER_EOF
chmod 755 "$LSTAGE"
mv -f "$LSTAGE" "$LAUNCHER"
printf 'Installed %s and %s\n' "$VDIR" "$LAUNCHER"

case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) printf 'warning: %s is not on your PATH. Add it, for example: export PATH="%s:$PATH"\n' "$BIN_DIR" "$BIN_DIR" >&2 ;;
esac

[ "$RUN" -eq 1 ] || exit 0

# Release the temp dir now: exec below skips the EXIT trap.
cleanup
trap - EXIT HUP INT TERM

[ $# -gt 0 ] || set -- install --yes
exec "$LAUNCHER" "$@"
