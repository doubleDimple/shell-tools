#!/usr/bin/env bash
# 在 VPS 当前用户下安装或更新 colab-setup。首次启动时再安装官方 CLI 和登录。
set -euo pipefail
umask 077

install_colab_setup() {
    local base="$HOME/.local/share/colab-setup" bin="$HOME/.local/bin"
    local url="https://codeload.github.com/doubleDimple/shell-tools/tar.gz/refs/heads/master"
    local marker="# Managed by shell-tools/google-colab/install.sh"
    local cmd="$bin/colab-setup" tool
    for tool in curl tar python3; do
        if ! command -v "$tool" >/dev/null; then
            echo "缺少依赖 / Missing command: $tool" >&2
            return 1
        fi
    done
    if [[ -e "$cmd" || -L "$cmd" ]]; then
        if [[ -L "$cmd" || ! -f "$cmd" ]] || ! grep -Fxq "$marker" "$cmd"; then
            echo "保留已有命令，请先检查 / Existing command left untouched: $cmd" >&2
            return 1
        fi
    fi
    if [[ -L "$base/app" || ( -e "$base/app" && ! -f "$base/app/.managed" ) ]]; then
        echo "保留已有目录，请先检查 / Existing installation left untouched: $base/app" >&2
        return 1
    fi

    mkdir -p "$base" "$bin"
    stage=$(mktemp -d "$base/.install.XXXXXX")
    trap 'rm -rf "$stage"' EXIT
    # 整个版本一次下载。缺件或下载失败时，已经安装的版本仍可使用。
    curl -fsSL --retry 3 --connect-timeout 15 -o "$stage/src.tar.gz" "$url"
    mkdir "$stage/src"
    tar -xzf "$stage/src.tar.gz" -C "$stage/src" --strip-components=2 shell-tools-master/google-colab
    # shellcheck disable=SC1091
    source "$stage/src/lib.sh"
    copy_colab_files "$stage/src" "$stage/app" required
    bash "$stage/app/setup.sh" --help >"$stage/help"
    grep -q -- '--foreground' "$stage/help" || {
        echo '下载的版本缺少 --foreground，请稍后重试 / Downloaded version lacks --foreground. Retry later.' >&2
        return 1
    }
    touch "$stage/app/.managed"
    cat >"$stage/launcher" <<'EOF'
#!/usr/bin/env bash
# Managed by shell-tools/google-colab/install.sh
export PATH="$HOME/.local/bin:$PATH"
exec bash "$HOME/.local/share/colab-setup/app/setup.sh" "$@"
EOF
    chmod 700 "$stage/launcher"
    if [[ -d "$base/app" ]]; then mv "$base/app" "$stage/previous"; fi
    if ! mv "$stage/app" "$base/app"; then
        if [[ -d "$stage/previous" ]]; then mv "$stage/previous" "$base/app"; fi
        return 1
    fi
    mv -f "$stage/launcher" "$cmd"
    printf '安装完成 / Installed  %s\n' "$cmd"
    printf '%s\n' 'export PATH="$HOME/.local/bin:$PATH"' 'colab-setup --help'
}

install_colab_setup
