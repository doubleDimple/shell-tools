#!/usr/bin/env bash
# 离线检查 curl | bash 安装、更新、失败恢复和同名命令保护。
set -euo pipefail
cd "$(dirname "$0")"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export HOME="$tmp/empty home" PATH="$tmp:$PATH" ARCHIVE="$tmp/source.tar.gz"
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
bash <install.sh
"$cmd" --help >"$tmp/help"
grep -Fq 'tmux attach -t colab' "$tmp/help"
grep -Fq -- '--manager-setup' "$tmp/help"
[[ -s "$app/telegram_manager.py" ]]
[[ ! -e "$app/bot.env" && ! -e "$HOME/.ssh" && ! -e "$HOME/.config" ]]
echo '# test update' >> "$source_dir/setup.sh"
archive
bash <install.sh
cmp "$source_dir/setup.sh" "$app/setup.sh"
rm "$source_dir/kernel_gateway.py"
archive
if bash <install.sh >"$tmp/log" 2>&1; then exit 1; fi
grep -Fq 'kernel_gateway.py' "$tmp/log"
"$cmd" --help | cmp - "$tmp/help"
[[ -f "$app/kernel_gateway.py" ]]
printf 'other command\n' >"$cmd"
if bash <install.sh >"$tmp/log" 2>&1; then exit 1; fi
grep -Fxq 'other command' "$cmd"
echo 'install.sh OK'
