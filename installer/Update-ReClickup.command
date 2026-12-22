#!/bin/bash
# macOS: double-click in Finder (same as the Windows .bat on Windows)
cd "$(dirname "$0")"
if [ ! -f files/install.py ]; then echo "  [!] Thiếu thư mục files: giải nén cả file zip rồi chạy lại."; read -n1 -s; exit 2; fi
export PATH="$HOME/.local/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
  echo "==> Cài uv..."; curl -LsSf https://astral.sh/uv/install.sh | sh || { echo "[!!] Không cài được uv"; read -n1 -p "Nhấn phím bất kỳ để đóng"; exit 1; }
  export PATH="$HOME/.local/bin:$PATH"
fi
uv run --no-project --python 3.12 --with cryptography "./files/install.py" "$@"
rc=$?
printf "  \033[2mNhấn phím bất kỳ để đóng cửa sổ...\033[0m"; read -n1 -s; echo
exit $rc
