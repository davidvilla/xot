#!/bin/sh
# Instala xot para el usuario actual desde el código fuente (sin paquete):
# lanzador en el menú y arranque automático.
set -e
DIR=$(cd "$(dirname "$0")" && pwd)
APPS="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
AUTOSTART="${XDG_CONFIG_HOME:-$HOME/.config}/autostart"
mkdir -p "$APPS" "$AUTOSTART"
chmod +x "$DIR/xot.py"
sed -e "s|^Exec=.*|Exec=$DIR/xot.py|" -e "s|^Icon=.*|Icon=$DIR/data/xot.svg|" \
    "$DIR/data/xot.desktop" > "$APPS/xot.desktop"
cp "$APPS/xot.desktop" "$AUTOSTART/xot.desktop"
echo "Instalado: $APPS/xot.desktop y $AUTOSTART/xot.desktop"
