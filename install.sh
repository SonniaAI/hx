#!/bin/sh
# Installs HX with uv, which also brings the Python that it runs on.
#
#   curl -LsSf https://hx.sonnia.ai/install.sh | sh
#
# To remove it: uv tool uninstall sonnia-hx. This keeps settings and history.
set -eu

spec="${HX_INSTALL_SPEC:-git+https://github.com/SonniaAI/hx}"

for need in git bash; do
    if ! command -v "$need" >/dev/null 2>&1; then
        echo "HX needs $need. Install it first (macOS: xcode-select --install)." >&2
        exit 1
    fi
done
if ! command -v uv >/dev/null 2>&1; then
    echo "Installing uv (https://docs.astral.sh/uv/), which manages the Python that HX runs on..."
    if command -v curl >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- https://astral.sh/uv/install.sh | sh
    else
        echo "Neither curl nor wget is here to download uv." >&2
        exit 1
    fi
    PATH="${XDG_BIN_HOME:-$HOME/.local/bin}:$HOME/.cargo/bin:$PATH"
    export PATH
fi

bin_dir="$(uv tool dir --bin)"
tools="$(uv tool dir)"
name=hx
other="$(command -v hx 2>/dev/null || true)"

# Only the paired launchers in uv's own environment identify a previous HX.
# Never execute or replace an unknown program just because it's called hx.
owns() {
    [ -L "$1" ] && [ -f "$tools/$2/bin/sonnia-hx" ] && [ "$1" -ef "$tools/$2/bin/${1##*/}" ]
}
exists() { [ -e "$1" ] || [ -L "$1" ]; }
if [ -n "$other" ] && ! owns "$other" hx && ! owns "$other" sonnia-hx; then
    name=sonnia-hx
fi
launchers="$bin_dir"
if exists "$bin_dir/hx" && ! owns "$bin_dir/hx" hx && ! owns "$bin_dir/hx" sonnia-hx; then
    name=sonnia-hx
    other="$bin_dir/hx"
    launchers="$HOME/.hx/bin"
    export UV_TOOL_BIN_DIR="$launchers"
fi
for cmd in hx sonnia-hx; do
    path="$launchers/$cmd"
    if exists "$path" && ! owns "$path" hx && ! owns "$path" sonnia-hx; then
        echo "Not replacing an existing command: $path" >&2
        exit 1
    fi
done
if [ "$launchers" != "$bin_dir" ] && exists "$bin_dir/sonnia-hx"; then
    if [ ! -L "$bin_dir/sonnia-hx" ] || [ "$(readlink "$bin_dir/sonnia-hx")" != "$launchers/sonnia-hx" ]; then
        echo "Not replacing an existing command: $bin_dir/sonnia-hx" >&2
        exit 1
    fi
fi

if owns "$launchers/sonnia-hx" hx || owns "$launchers/hx" hx; then
    echo 'An older HX installation is still in place. Run uv tool uninstall hx, then run the installer again. Your settings are kept.' >&2
    exit 1
fi
uv tool install --upgrade --python 3.12 "$spec"
if [ "$launchers" != "$bin_dir" ] && ! exists "$bin_dir/sonnia-hx"; then
    ln -s "$launchers/sonnia-hx" "$bin_dir/sonnia-hx"
fi

echo
echo "HX is installed. To start:"
case ":$PATH:" in *":$bin_dir:"*) ;; *) echo "  export PATH=\"$bin_dir:\$PATH\"     # and add this line to the startup file of your shell" ;; esac
[ "$name" = hx ] || echo "  Another program is called hx here ($other), so this one is called sonnia-hx."
echo "  cd your/project"
echo "  $name"
echo
echo "Choose your working model and optional reviewer on first launch, using your own subscriptions or API keys."
