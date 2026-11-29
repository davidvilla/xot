# xot

Icono en el área de notificaciones (GNOME/Cinnamon, X11) para capturar una
región de la pantalla.

1. Clic en el icono (en GNOME, clic → «Capturar región», o clic central).
2. Arrastra para seleccionar la región. Se puede ajustar:
   - arrastrando el interior para moverla,
   - arrastrando los tiradores de bordes y esquinas para redimensionarla,
   - con las flechas (mover) o Mayús+flechas (redimensionar); Ctrl = pasos de 10 px.
3. **ENTER** (o doble clic dentro) captura; **ESC** o clic derecho cancela.

La captura se guarda como PNG en el directorio XDG de imágenes
(`xdg-user-dir PICTURES`, p. ej. `~/Imágenes`) y se copia al portapapeles.

## Requisitos

Python 3 con PyGObject y GTK 3 (`python3-gi`, `gir1.2-gtk-3.0`). Según el
escritorio:

- Cinnamon: `gir1.2-xapp-1.0` (normalmente ya instalado).
- GNOME: `gir1.2-ayatanaappindicator3-0.1` y la extensión
  *AppIndicator and KStatusNotifierItem Support*.
- Opcional, notificaciones: `gir1.2-notify-0.7`.

Sólo funciona en sesiones X11 (en Wayland no se puede leer la pantalla
directamente).

## Uso

```sh
./xot.py            # arranca el icono
./xot.py            # si ya está en marcha, inicia una captura
./install.sh        # añade lanzador al menú y arranque automático
```

Como ejecutar `xot.py` otra vez con la aplicación en marcha lanza una
captura, se puede asociar a un atajo de teclado del escritorio.

## Configuración

`~/.config/xot/config.ini` (se crea al primer arranque, todo comentado):
`save_dir`, `filename` (formato strftime), `notify`, `delay_ms`.
