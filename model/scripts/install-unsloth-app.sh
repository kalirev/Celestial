#!/usr/bin/env bash
# Make Unsloth Studio behave like a desktop app on Fedora:
#   - server runs as a systemd *user* service (no terminal, logs go to journald)
#   - app-menu entry "Unsloth" starts the service if needed and opens a standalone window
#   - right-click actions: Stop server, Show logs
# Usage: bash ~/llm-tune/scripts/install-unsloth-app.sh
# Undo:  systemctl --user disable --now unsloth-studio
#        rm ~/.config/systemd/user/unsloth-studio.service ~/.local/bin/unsloth-app \
#           ~/.local/share/applications/unsloth-app.desktop
set -euo pipefail

PORT=8888
UNSLOTH_BIN="$(command -v unsloth || true)"
if [[ -z "$UNSLOTH_BIN" ]]; then
  for c in "$HOME/.local/bin/unsloth" "$HOME/.unsloth/studio/unsloth_studio/bin/unsloth"; do
    [[ -x "$c" ]] && UNSLOTH_BIN="$c" && break
  done
fi
[[ -n "$UNSLOTH_BIN" ]] || { echo "unsloth binary not found"; exit 1; }

# Reuse the icon from the installer's own launcher, if it set one.
ICON="$(grep -m1 '^Icon=' "$HOME/.local/share/applications/unsloth-studio.desktop" 2>/dev/null | cut -d= -f2- || true)"
ICON="${ICON:-applications-science}"

mkdir -p "$HOME/.config/systemd/user" "$HOME/.local/bin" "$HOME/.local/share/applications"

# 1. Background service (localhost only; no -H 0.0.0.0)
cat > "$HOME/.config/systemd/user/unsloth-studio.service" <<EOF
[Unit]
Description=Unsloth Studio (local, port $PORT)
After=network.target

[Service]
ExecStart=$UNSLOTH_BIN studio -p $PORT
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
EOF

# 2. Launcher: start service if needed, wait for health, open an app window
cat > "$HOME/.local/bin/unsloth-app" <<'EOF'
#!/usr/bin/env bash
PORT=8888
URL="http://localhost:$PORT"
case "${1:-}" in
  --stop) systemctl --user stop unsloth-studio; notify-send "Unsloth" "Server stopped" 2>/dev/null; exit 0 ;;
  --logs) exec ${TERMINAL:-ptyxis} -- journalctl --user -u unsloth-studio -f 2>/dev/null \
            || exec gnome-terminal -- journalctl --user -u unsloth-studio -f ;;
esac

systemctl --user start unsloth-studio
for _ in $(seq 1 60); do
  curl -fs "$URL/api/health" >/dev/null 2>&1 && break
  sleep 1
done

# First Chromium-family browser found → standalone app window (no tabs/URL bar)
if flatpak info org.chromium.Chromium >/dev/null 2>&1; then
  exec flatpak run org.chromium.Chromium --app="$URL"
elif flatpak info com.brave.Browser >/dev/null 2>&1; then
  exec flatpak run com.brave.Browser --app="$URL"
elif flatpak info com.google.Chrome >/dev/null 2>&1; then
  exec flatpak run com.google.Chrome --app="$URL"
fi
for b in chromium chromium-browser google-chrome google-chrome-stable brave-browser brave; do
  command -v "$b" >/dev/null 2>&1 && exec "$b" --app="$URL"
done
exec xdg-open "$URL"   # fallback: normal browser tab
EOF
chmod +x "$HOME/.local/bin/unsloth-app"

# 3. App-menu entry
cat > "$HOME/.local/share/applications/unsloth-app.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Unsloth
Comment=Run and fine-tune local models (Unsloth Studio)
Exec=$HOME/.local/bin/unsloth-app
Icon=$ICON
Terminal=false
Categories=Development;Science;
Actions=stop;logs;

[Desktop Action stop]
Name=Stop server
Exec=$HOME/.local/bin/unsloth-app --stop

[Desktop Action logs]
Name=Show logs
Exec=$HOME/.local/bin/unsloth-app --logs
EOF

# Hide the installer's terminal-style launcher so there's one Unsloth icon.
if [[ -f "$HOME/.local/share/applications/unsloth-studio.desktop" ]] \
   && ! grep -q '^NoDisplay=true' "$HOME/.local/share/applications/unsloth-studio.desktop"; then
  echo 'NoDisplay=true' >> "$HOME/.local/share/applications/unsloth-studio.desktop"
fi

systemctl --user daemon-reload
update-desktop-database "$HOME/.local/share/applications" 2>/dev/null || true

echo "Installed. Server binary: $UNSLOTH_BIN"
echo "Open 'Unsloth' from the app menu. Start at login too?  systemctl --user enable unsloth-studio"
