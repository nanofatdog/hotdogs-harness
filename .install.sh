#!/usr/bin/env bash
# hotdogs-harness — one-line installer (stdlib-only, no pip, no sudo)
#
#   curl -fsSL https://raw.githubusercontent.com/nanofatdog/hotdogs-harness/main/.install.sh | bash
#   ... or with the web UI auto-start:  curl -fsSL .../.install.sh | bash -s -- --web
#
# Installs to $HDH_HOME (default: ~/hotdogs-harness), links `hd` into
# ~/.local/bin, creates config.toml from the example on first run.
set -euo pipefail

REPO_URL="https://github.com/nanofatdog/hotdogs-harness.git"
BRANCH="main"
DEST="${HDH_HOME:-$HOME/hotdogs-harness}"
BIN_DIR="$HOME/.local/bin"

say()  { printf '\033[1;33m[hd]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[hd] ERROR:\033[0m %s\n' "$*" >&2; exit 1; }

# 1) Python 3.11+ (stdlib tomllib) — the only real requirement
PY="$(command -v python3 || true)"
[ -n "$PY" ] || die "python3 not found — install Python 3.11+ first"
"$PY" -c 'import sys, tomllib; sys.exit(0 if sys.version_info >= (3, 11) else 1)' \
  || die "Python 3.11+ required (stdlib tomllib). Found: $("$PY" -V 2>&1)"
say "python: $("$PY" -V 2>&1)"

# 2) Get the code (git if available, tarball otherwise)
if [ -d "$DEST/.git" ]; then
  say "updating existing checkout: $DEST"
  git -C "$DEST" pull --ff-only
elif [ -d "$DEST" ] && [ -f "$DEST/hd" ]; then
  say "using existing directory (not a git checkout): $DEST"
else
  mkdir -p "$DEST"
  if command -v git >/dev/null 2>&1; then
    say "cloning $REPO_URL"
    git clone --branch "$BRANCH" "$REPO_URL" "$DEST"
  else
    say "git not found — downloading tarball"
    curl -fsSL "https://codeload.github.com/nanofatdog/hotdogs-harness/tar.gz/refs/heads/$BRANCH" \
      | tar -xz --strip-components=1 -C "$DEST" \
      || die "download failed"
  fi
fi
[ -f "$DEST/hd" ] || die "install incomplete: $DEST/hd missing"

# 3) Web host choice: --lan / --local flags, HDH_WEB_HOST env, or interactive
HOST_CHOICE="${HDH_WEB_HOST:-}"
for arg in "$@"; do
  case "$arg" in
    --lan)   HOST_CHOICE="0.0.0.0" ;;
    --local) HOST_CHOICE="127.0.0.1" ;;
  esac
done
if [ -z "$HOST_CHOICE" ]; then
  # interactive prompt ONLY when a controlling terminal is actually writable
  # (curl|bash from a pipe has no tty -> safe local-only default)
  if { printf '' > /dev/tty; } 2>/dev/null; then
    printf '\033[1;33m[hd]\033[0m Bind web UI to LAN (0.0.0.0 — anyone on your network) or local-only (127.0.0.1)? [local/LAN] ' > /dev/tty
    read -r ans < /dev/tty || ans=""
    case "$ans" in
      [Ll][Aa][Nn]*|0.0.0.0) HOST_CHOICE="0.0.0.0" ;;
      *) HOST_CHOICE="127.0.0.1" ;;
    esac
  else
    HOST_CHOICE="127.0.0.1"   # non-interactive: safe local-only default
  fi
fi

# 4) Config on first run (+ apply the host choice)
if [ ! -f "$DEST/config.toml" ]; then
  cp "$DEST/config.example.toml" "$DEST/config.toml"
  if [ "$HOST_CHOICE" = "0.0.0.0" ]; then
    sed -i 's|^host = "127.0.0.1"|host = "0.0.0.0"|' "$DEST/config.toml"
  fi
  say "created $DEST/config.toml from the example — edit [provider] (base_url / model / api_key)"
  say "web UI host: $HOST_CHOICE (change later in config.toml [web] host; add [web] password or set HDH_WEB_PASSWORD for a login)"
fi

# 5) Launcher on PATH (no sudo needed)
mkdir -p "$BIN_DIR"
ln -sf "$DEST/hd" "$BIN_DIR/hd"
case ":$PATH:" in
  *":$BIN_DIR:"*) ;;
  *) say "note: $BIN_DIR is not on PATH — add it, or call $DEST/hd directly" ;;
esac

# 6) Done
say "installed to $DEST (launcher: $BIN_DIR/hd)"
cat <<EOF

  next steps:
    1. edit $DEST/config.toml  ->  [provider] base_url / model / api_key
       (or export HDH_BASE_URL / HDH_API_KEY / HDH_MODEL)
    2. $DEST/run.sh            ->  web UI (bind: $HOST_CHOICE, port = [web] port in config.toml)
       $DEST/run.sh run -q "hello" ->  one-shot
       $DEST/run.sh              ->  (no args = web UI) · $DEST/hd = interactive REPL
       optional: set [web] password in config.toml (or HDH_WEB_PASSWORD) for a login page

EOF

for arg in "$@"; do
  if [ "$arg" = "--web" ]; then
    say "starting web UI (--web)…"
    cd "$DEST" && exec ./run.sh
  fi
done
