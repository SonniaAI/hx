#!/bin/sh
# Installs HX with uv, which also brings the Python that it runs on.
#
#   curl -LsSf https://hx.sonnia.ai/install.sh | sh
#
# To remove it: uv tool uninstall hx, and rm -r ~/.hx for your setup.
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

bin_dir="$(uv tool dir --bin 2>/dev/null || echo "$HOME/.local/bin")"
name=hx
other="$(command -v hx 2>/dev/null || true)"
if [ -n "$other" ] && ! "$other" --version 2>/dev/null | grep -q '^hx '; then
    name=sonnia-hx      # the editor Helix has a command with the same name
    if [ -e "$bin_dir/hx" ] || [ -L "$bin_dir/hx" ]; then       # and it lies where uv would put ours
        UV_TOOL_BIN_DIR="$HOME/.hx/bin"
        export UV_TOOL_BIN_DIR
        mkdir -p "$UV_TOOL_BIN_DIR"
    fi
fi
if uv tool list 2>/dev/null | grep -q '^sonnia-hx '; then      # the name of the package up to 0.7.1; uv does not replace the commands of another package
    uv tool run --python 3.12 --from "$spec" hx --version >/dev/null        # so the old one goes, once the new one is known to start
    uv tool uninstall sonnia-hx
fi
uv tool install --upgrade --python 3.12 "$spec"
if [ -n "${UV_TOOL_BIN_DIR:-}" ] && [ "$UV_TOOL_BIN_DIR" = "$HOME/.hx/bin" ]; then
    ln -sf "$UV_TOOL_BIN_DIR/sonnia-hx" "$bin_dir/sonnia-hx"
fi

echo
echo "HX is installed. To start:"
case ":$PATH:" in *":$bin_dir:"*) ;; *) echo "  export PATH=\"$bin_dir:\$PATH\"     # and add this line to the startup file of your shell" ;; esac
[ "$name" = hx ] || echo "  Another program is called hx here ($other), so this one is called sonnia-hx."
echo "  cd your/project"
echo "  $name"
echo
echo "Choose your working model and optional reviewer on first launch, using your own subscriptions or API keys."
