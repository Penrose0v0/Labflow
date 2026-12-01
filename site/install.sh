#!/bin/sh
# Labflow installer — https://labflow.huyang.ai
#
#   curl -fsSL https://labflow.huyang.ai/install.sh | sh                    # install or upgrade
#   curl -fsSL https://labflow.huyang.ai/install.sh | sh -s -- --version 0.2.0
#   curl -fsSL https://labflow.huyang.ai/install.sh | sh -s -- --uninstall
#
# Installs a self-contained build (no Python needed) from GitHub Releases into
#   ~/.local/share/labflow/versions/<version>/   (LABFLOW_HOME, default $XDG_DATA_HOME/labflow)
# and links it as
#   ~/.local/bin/labflow                         (LABFLOW_BIN_DIR)
# Never uses sudo and never touches your research workspaces or their .labflow/ state.
#
# Environment overrides:
#   LABFLOW_VERSION          version to install (default: latest release)
#   LABFLOW_HOME             install root
#   LABFLOW_BIN_DIR          where the `labflow` link goes
#   LABFLOW_NO_MODIFY_PATH=1 do not edit shell startup files
#   LABFLOW_REPO             GitHub owner/repo to download from
#   LABFLOW_DOWNLOAD_BASE    release download base URL (mirrors, testing)

set -eu

REPO="${LABFLOW_REPO:-Penrose0v0/labflow}"
DOWNLOAD_BASE="${LABFLOW_DOWNLOAD_BASE:-https://github.com/$REPO/releases/download}"
INSTALL_HOME="${LABFLOW_HOME:-${XDG_DATA_HOME:-$HOME/.local/share}/labflow}"
BIN_DIR="${LABFLOW_BIN_DIR:-$HOME/.local/bin}"
VERSION="${LABFLOW_VERSION:-}"
MODIFY_PATH=1
[ "${LABFLOW_NO_MODIFY_PATH:-0}" = 1 ] && MODIFY_PATH=0
MARKER="# added by the labflow installer"
OWNER_FILE=".labflow-installer"

say() { printf 'labflow-install: %s\n' "$*"; }
err() { printf 'labflow-install: error: %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<EOF
Usage: install.sh [--version X.Y.Z] [--no-modify-path] [--uninstall]

  (no options)       install or upgrade to the latest release
  --version X.Y.Z    install a specific version
  --no-modify-path   do not add $BIN_DIR to PATH in shell startup files
  --uninstall        remove labflow installed by this script (workspaces are untouched)
EOF
}

need() { command -v "$1" >/dev/null 2>&1 || err "'$1' is required but not found"; }

detect_target() {
  case "$(uname -s)" in
    Darwin) os=darwin ;;
    Linux) os=linux ;;
    *) err "unsupported OS $(uname -s); try: uv tool install git+https://github.com/Penrose0v0/labflow" ;;
  esac
  case "$(uname -m)" in
    arm64 | aarch64) arch=arm64 ;;
    x86_64 | amd64) arch=x86_64 ;;
    *) err "unsupported CPU $(uname -m); try: uv tool install git+https://github.com/Penrose0v0/labflow" ;;
  esac
  # An x86_64 shell under Rosetta on Apple silicon should still get the native build.
  if [ "$os" = darwin ] && [ "$arch" = x86_64 ] && [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || echo 0)" = 1 ]; then
    arch=arm64
  fi
  if [ "$os" = linux ] && ldd --version 2>&1 | grep -qi musl; then
    err "musl-based Linux (e.g. Alpine) is not supported by the prebuilt binaries; try: uv tool install git+https://github.com/Penrose0v0/labflow"
  fi
  TARGET="$os-$arch"
}

latest_version() {
  # Follow the /releases/latest redirect instead of the API (no rate limit, no JSON parsing).
  url=$(curl -fsSLI -o /dev/null -w '%{url_effective}' "https://github.com/$REPO/releases/latest") ||
    err "cannot reach GitHub to find the latest release (set LABFLOW_VERSION to pin one)"
  tag=${url##*/}
  case "$tag" in
    v[0-9]*) echo "${tag#v}" ;;
    *) err "no published release found at https://github.com/$REPO/releases" ;;
  esac
}

sha256_of() {
  if command -v sha256sum >/dev/null 2>&1; then
    sha256sum "$1" | cut -d' ' -f1
  elif command -v shasum >/dev/null 2>&1; then
    shasum -a 256 "$1" | cut -d' ' -f1
  else
    err "need sha256sum or shasum to verify the download"
  fi
}

# True if $1 is a symlink pointing into our install root.
is_our_link() {
  [ -L "$1" ] || return 1
  case "$(readlink "$1")" in
    "$INSTALL_HOME"/*) return 0 ;;
    *) return 1 ;;
  esac
}

rc_files() {
  # Startup files we may have edited (and the one we would edit for $SHELL).
  echo "${ZDOTDIR:-$HOME}/.zshrc"
  echo "$HOME/.bashrc"
  echo "$HOME/.bash_profile"
  echo "$HOME/.profile"
}

rc_for_shell() {
  case "$(basename "${SHELL:-sh}")" in
    zsh) echo "${ZDOTDIR:-$HOME}/.zshrc" ;;
    bash)
      if [ "$(uname -s)" = Darwin ]; then echo "$HOME/.bash_profile"; else echo "$HOME/.bashrc"; fi ;;
    fish) echo "$HOME/.config/fish/conf.d/labflow.fish" ;;
    *) echo "$HOME/.profile" ;;
  esac
}

ensure_path() {
  case ":${PATH:-}:" in
    *":$BIN_DIR:"*) return 0 ;;
  esac
  if [ "$MODIFY_PATH" = 0 ]; then
    say "add $BIN_DIR to your PATH to use labflow"
    return 0
  fi
  rc=$(rc_for_shell)
  if [ -f "$rc" ] && grep -qF "$MARKER" "$rc"; then
    return 0
  fi
  mkdir -p "$(dirname "$rc")"
  case "$rc" in
    *.fish) line="fish_add_path -g \"$BIN_DIR\" $MARKER" ;;
    *) line="export PATH=\"$BIN_DIR:\$PATH\" $MARKER" ;;
  esac
  printf '\n%s\n' "$line" >> "$rc"
  say "added $BIN_DIR to PATH in $rc (open a new shell, or run: export PATH=\"$BIN_DIR:\$PATH\")"
}

install() {
  need curl
  need tar
  detect_target
  [ -n "$VERSION" ] || VERSION=$(latest_version)
  VERSION=${VERSION#v}
  name="labflow-$VERSION-$TARGET"
  url="$DOWNLOAD_BASE/v$VERSION/$name.tar.gz"

  link="$BIN_DIR/labflow"
  if { [ -e "$link" ] || [ -L "$link" ]; } && ! is_our_link "$link"; then
    err "$link already exists and was not installed by this script (uv tool or manual install?).
  Remove it first (e.g. 'uv tool uninstall labflow'), or set LABFLOW_BIN_DIR to another directory."
  fi

  tmp=$(mktemp -d 2>/dev/null || mktemp -d -t labflow)
  trap 'rm -rf "$tmp"' EXIT
  trap 'exit 130' INT TERM

  say "downloading labflow $VERSION for $TARGET"
  curl -fsSL --retry 3 -o "$tmp/$name.tar.gz" "$url" || err "download failed: $url"
  curl -fsSL --retry 3 -o "$tmp/$name.tar.gz.sha256" "$url.sha256" || err "download failed: $url.sha256"
  expected=$(cut -d' ' -f1 < "$tmp/$name.tar.gz.sha256")
  actual=$(sha256_of "$tmp/$name.tar.gz")
  if [ -z "$expected" ] || [ "$expected" != "$actual" ]; then
    err "checksum mismatch for $name.tar.gz (expected $expected, got $actual); nothing was installed"
  fi

  tar -xzf "$tmp/$name.tar.gz" -C "$tmp"
  [ -x "$tmp/$name/labflow" ] || err "archive does not contain $name/labflow"
  "$tmp/$name/labflow" --version >/dev/null 2>&1 || err "the downloaded labflow does not run on this system"

  mkdir -p "$INSTALL_HOME/versions" "$BIN_DIR"
  : > "$INSTALL_HOME/$OWNER_FILE"
  dest="$INSTALL_HOME/versions/$VERSION"
  rm -rf "$dest.new"
  mv "$tmp/$name" "$dest.new"
  rm -rf "$dest"
  mv "$dest.new" "$dest"

  # Switch the link atomically, then drop the other versions.
  ln -s "$dest/labflow" "$link.new.$$"
  mv -f "$link.new.$$" "$link"
  for old in "$INSTALL_HOME"/versions/*; do
    [ "$old" = "$dest" ] || rm -rf "$old"
  done

  say "installed $("$link" --version) -> $link"
  ensure_path
  found=$(command -v labflow 2>/dev/null || true)
  if [ -n "$found" ] && [ "$found" != "$link" ]; then
    say "note: another labflow at $found comes first on your PATH"
  fi
}

uninstall() {
  link="$BIN_DIR/labflow"
  if is_our_link "$link"; then
    rm -f "$link"
    say "removed $link"
  elif [ -e "$link" ]; then
    say "left $link alone (not installed by this script)"
  fi
  if [ -f "$INSTALL_HOME/$OWNER_FILE" ]; then
    rm -rf "$INSTALL_HOME"
    say "removed $INSTALL_HOME"
  fi
  rc_files | while IFS= read -r rc; do
    if [ -f "$rc" ] && grep -qF "$MARKER" "$rc"; then
      # rewrite in place (cat >) so symlinked dotfiles and their permissions are kept
      grep -vF "$MARKER" "$rc" > "$rc.labflow-tmp" || true
      cat "$rc.labflow-tmp" > "$rc" && rm -f "$rc.labflow-tmp"
      say "removed PATH entry from $rc"
    fi
  done
  fish_conf="$HOME/.config/fish/conf.d/labflow.fish"
  if [ -f "$fish_conf" ] && grep -qF "$MARKER" "$fish_conf"; then
    rm -f "$fish_conf"
    say "removed $fish_conf"
  fi
  say "done; research workspaces and their .labflow/ state were not touched"
}

main() {
  action=install
  while [ $# -gt 0 ]; do
    case "$1" in
      --uninstall) action=uninstall ;;
      --version)
        [ $# -ge 2 ] || err "--version needs a value"
        VERSION="$2"
        shift ;;
      --version=*) VERSION="${1#*=}" ;;
      --no-modify-path) MODIFY_PATH=0 ;;
      -h | --help) usage; exit 0 ;;
      *) usage >&2; err "unknown option: $1" ;;
    esac
    shift
  done
  [ -n "${HOME:-}" ] || err "HOME is not set"
  "$action"
}

main "$@"
