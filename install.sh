#!/usr/bin/env bash
# Installs SimpleDeckyTDP-MSI-Claw, the Decky TDP/power plugin tuned for the
# MSI Claw 8 EX AI+ (Panther Lake / Arc B390 "Xe3", model CG3EM).
#
# Usage:
#   curl -L https://raw.githubusercontent.com/IOTech17/SimpleDeckyTDP-MSI-Claw/main/install.sh | bash
#   curl -L https://raw.githubusercontent.com/IOTech17/SimpleDeckyTDP-MSI-Claw/main/install.sh | VERSION=v1.0.8+claw8ex.2 bash
#
# The plugin directory must match plugin.json's "name" (SimpleDeckyTDP-MSI-Claw)
# because Decky Loader derives the plugin folder from that field.
set -euo pipefail

VERSION=${VERSION:-"LATEST"}
PLUGIN_NAME="SimpleDeckyTDP-MSI-Claw"
GITHUB_OWNER="IOTech17"
GITHUB_REPO="SimpleDeckyTDP-MSI-Claw"
ASSET_NAME="simpledeckytdp-msi-claw.zip"
PLUGINS_DIR="$HOME/homebrew/plugins"

if [ "$(id -u)" -eq 0 ]; then
  echo "Please do not run as root" >&2
  exit 1
fi

if [ ! -d "$PLUGINS_DIR" ]; then
  echo "Decky Loader does not seem to be installed ($PLUGINS_DIR not found)" >&2
  exit 1
fi

API_URL="https://api.github.com/repos/$GITHUB_OWNER/$GITHUB_REPO/releases/latest"
if [ "$VERSION" != "LATEST" ]; then
  API_URL="https://api.github.com/repos/$GITHUB_OWNER/$GITHUB_REPO/releases/tags/$VERSION"
fi

TMP_DIR=$(mktemp -d)
trap 'rm -rf "$TMP_DIR"' EXIT

# Pick the plugin zip by name, not "first asset", so extra release assets are ignored.
DOWNLOAD_URL=$(curl -fsSL "$API_URL" | grep -o "\"browser_download_url\": *\"[^\"]*/$ASSET_NAME\"" | head -n1 | cut -d '"' -f 4 || true)
if [ -z "$DOWNLOAD_URL" ]; then
  echo "Could not find $ASSET_NAME in release '$VERSION' of $GITHUB_OWNER/$GITHUB_REPO" >&2
  exit 1
fi

echo "downloading $DOWNLOAD_URL"
curl -fL "$DOWNLOAD_URL" -o "$TMP_DIR/$ASSET_NAME"

# Validate and unpack before touching the existing install. python3 is always
# present on SteamOS/Bazzite/CachyOS, unlike 7z or unzip.
python3 -m zipfile -t "$TMP_DIR/$ASSET_NAME" >/dev/null
python3 -m zipfile -e "$TMP_DIR/$ASSET_NAME" "$TMP_DIR/extract"
if [ ! -s "$TMP_DIR/extract/$PLUGIN_NAME/dist/index.js" ]; then
  echo "Downloaded archive does not contain $PLUGIN_NAME/dist/index.js; aborting" >&2
  exit 1
fi

# Remove only this plugin. The upstream SimpleDeckyTDP is left alone: running
# both at once makes them fight over TDP, so disable/uninstall it yourself.
echo "installing $PLUGIN_NAME into $PLUGINS_DIR"
sudo rm -rf "${PLUGINS_DIR:?}/$PLUGIN_NAME"
sudo cp -r "$TMP_DIR/extract/$PLUGIN_NAME" "$PLUGINS_DIR/"

sudo systemctl restart plugin_loader.service

if [ -d "$PLUGINS_DIR/SimpleDeckyTDP" ]; then
  echo "WARNING: upstream SimpleDeckyTDP is also installed. Remove it so the two plugins do not fight over TDP:"
  echo "  sudo rm -rf $PLUGINS_DIR/SimpleDeckyTDP && sudo systemctl restart plugin_loader.service"
fi

echo "Installation complete"
