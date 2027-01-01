#!/usr/bin/env bash
# Linux root 安装到 /usr/local，普通用户安装到 ~/.local。登录配置始终按用户保存。
set -euo pipefail
umask 077

install_colab_setup() {
    local prefix="${COLAB_SETUP_PREFIX:-}"
    if [[ -z "$prefix" ]]; then
        prefix="$HOME/.local"
        if [[ "$EUID" == 0 && "$(uname -s)" == Linux ]]; then prefix=/usr/local; fi
    fi
    [[ "$prefix" == /* ]] || { echo 'COLAB_SETUP_PREFIX must be an absolute path.' >&2; return 1; }
    local base="$prefix/share/colab-setup" bin="$prefix/bin"
    local url="https://codeload.github.com/doubleDimple/shell-tools/tar.gz/refs/heads/master"
    local marker="# Managed by shell-tools/google-colab/install.sh"
    local cmd="$bin/colab-setup" old="$HOME/.local/bin/colab-setup" tool
    for tool in curl tar python3; do
        if ! command -v "$tool" >/dev/null; then
            echo "缺少依赖 / Missing command: $tool" >&2
            return 1
        fi
    done
    if [[ -L "$cmd" && "$(readlink "$cmd")" == "$base/app/setup.sh" ]]; then
        : # 本安装器创建的链接
    elif [[ -e "$cmd" || -L "$cmd" ]] && { [[ -L "$cmd" || ! -f "$cmd" ]] || ! grep -Fxq "$marker" "$cmd"; }; then
        echo "保留已有命令，请先检查 / Existing command left untouched: $cmd" >&2
        return 1
    fi
    if [[ -L "$base/app" || ( -e "$base/app" && ! -f "$base/app/.managed" ) ]]; then
        echo "保留已有目录，请先检查 / Existing installation left untouched: $base/app" >&2
        return 1
    fi

    (umask 022; mkdir -p "$base" "$bin")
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
    if ! grep -q -- '--manager-status' "$stage/help" || ! grep -q -- '--panel' "$stage/app/telegram_manager.py"; then
        echo '下载的版本缺少管理面板，请稍后重试 / Missing control panel. Retry later.' >&2
        return 1
    fi
    touch "$stage/app/.managed"
    chmod 755 "$stage/app" "$stage/app"/*.sh
    chmod 644 "$stage/app"/*.py "$stage/app/README.md"
    ln -s "$base/app/setup.sh" "$stage/launcher"
    if [[ -d "$base/app" ]]; then mv "$base/app" "$stage/previous"; fi
    if ! mv "$stage/app" "$base/app"; then
        if [[ -d "$stage/previous" ]]; then mv "$stage/previous" "$base/app"; fi
        return 1
    fi
    mv -f "$stage/launcher" "$cmd"
    # 老版本的私有启动器可能排在 /usr/local/bin 前。只迁移本安装器创建的文件。
    if [[ "$old" != "$cmd" && -f "$old" && ! -L "$old" ]] && grep -Fxq "$marker" "$old"; then
        ln -s "$base/app/setup.sh" "$stage/old-launcher"
        mv -f "$stage/old-launcher" "$old"
    fi
    printf '安装完成 / Installed  %s\n' "$cmd"
    case ":${PATH}:" in
        *":$bin:"*) ;;
        *) printf 'export PATH=%q:"$PATH"\n' "$bin" ;;
    esac
    printf '%s\n' '输入以下命令打开控制台 / Open the control panel' 'colab-setup'
}

install_colab_setup
