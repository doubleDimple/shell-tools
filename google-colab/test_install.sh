#!/usr/bin/env bash
# 离线检查 curl | bash 安装、更新、失败恢复和同名命令保护。
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export HOME="$tmp/empty home" PATH="$tmp:$PATH" ARCHIVE="$tmp/source.tar.gz"
export COLAB_SETUP_PREFIX="$HOME/.local"
source_dir="$tmp/shell-tools-master/google-colab"
# shellcheck disable=SC1091
source ./lib.sh
copy_colab_files . "$source_dir" required
touch "$source_dir/bot.env"
archive() {
    COPYFILE_DISABLE=1 tar -czf "$ARCHIVE" -C "$tmp" shell-tools-master/google-colab
}
cat >"$tmp/curl" <<'EOF'
#!/usr/bin/env bash
set -eu
while [[ "$1" != -o ]]; do shift; done
cp "$ARCHIVE" "$2"
EOF
chmod +x "$tmp/curl"
archive
cmd="$HOME/.local/bin/colab-setup"
app="$HOME/.local/share/colab-setup/app"
bash <install.sh >"$tmp/installed"
grep -Fxq 'colab-setup' "$tmp/installed"
[[ -L "$cmd" && "$(readlink "$cmd")" == "$app/setup.sh" ]]
"$cmd" --help >"$tmp/help"
grep -Fq '选 1 管理机器人' "$tmp/help"
grep -Fq -- '--manager-setup --background' "$tmp/help"
grep -Fq -- '--manager-status' "$tmp/help"
[[ -s "$app/telegram_manager.py" ]]
[[ -s "$app/vm_models.py" ]]
grep -Fq '确认安装' "$tmp/help"
[[ -s "$app/colab_keyring.py" ]]
grep -Fq -- '--logout' "$tmp/help"
[[ ! -e "$app/bot.env" && ! -e "$HOME/.ssh" && ! -e "$HOME/.config" ]]
echo '# test update' >> "$source_dir/setup.sh"
archive
bash <install.sh
cmp "$source_dir/setup.sh" "$app/setup.sh"
# 模拟 root 的系统安装，升级原先的个人启动器，命令在 PATH 里直接可用。
rm "$cmd"
echo '# Managed by shell-tools/google-colab/install.sh' >"$cmd"
COLAB_SETUP_PREFIX="$tmp/system" bash <install.sh
[[ -L "$cmd" && "$(readlink "$cmd")" == "$tmp/system/share/colab-setup/app/setup.sh" ]]
[[ -L "$tmp/system/bin/colab-setup" ]]
PATH="$tmp/system/bin:$PATH" colab-setup --help | cmp - "$tmp/help"
rm "$cmd"
ln -s "$app/setup.sh" "$cmd"
mv "$source_dir/telegram_manager.py" "$tmp/manager.py"
echo '# stale version' > "$source_dir/telegram_manager.py"
archive
if bash <install.sh >"$tmp/log" 2>&1; then exit 1; fi
grep -Fq 'Missing control panel' "$tmp/log"
cmp "$tmp/manager.py" "$app/telegram_manager.py"
mv "$tmp/manager.py" "$source_dir/telegram_manager.py"
rm "$source_dir/kernel_gateway.py"
archive
if bash <install.sh >"$tmp/log" 2>&1; then exit 1; fi
grep -Fq 'kernel_gateway.py' "$tmp/log"
"$cmd" --help | cmp - "$tmp/help"
[[ -f "$app/kernel_gateway.py" ]]
rm "$cmd"
printf 'other command\n' >"$cmd"
if bash <install.sh >"$tmp/log" 2>&1; then exit 1; fi
grep -Fxq 'other command' "$cmd"
rm "$cmd"
ln -s "$tmp/unrelated" "$cmd"
if bash <install.sh >"$tmp/log" 2>&1; then exit 1; fi
[[ "$(readlink "$cmd")" == "$tmp/unrelated" ]]
echo 'install.sh OK'
