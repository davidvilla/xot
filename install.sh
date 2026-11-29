#!/bin/sh
# Instala xot para el usuario actual: lanzador en el menú y arranque automático.
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
mkdir -p "$APPS" "$AUTOSTART"
chmod +x "$DIR/xot.py"
sed -e "s|@EXEC@|$DIR/xot.py|" -e "s|@ICON@|$DIR/data/xot.svg|" \
    "$DIR/data/xot.desktop.in" > "$APPS/xot.desktop"
cp "$APPS/xot.desktop" "$AUTOSTART/xot.desktop"
echo "Instalado: $APPS/xot.desktop y $AUTOSTART/xot.desktop"
