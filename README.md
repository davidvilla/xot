# xot

Icono en el área de notificaciones (GNOME/Cinnamon, X11 y Wayland) para
capturar una región de la pantalla.

1. Clic en el icono → «Capturar región» (o clic central directamente sobre
   el icono). Es el mismo comportamiento en GNOME y en Cinnamon.
2. Arrastra para seleccionar la región. Se puede ajustar:
   - arrastrando el interior para moverla,
   - arrastrando los tiradores de bordes y esquinas para redimensionarla,
   - con las flechas (mover) o Mayús+flechas (redimensionar); Ctrl = pasos de 10 px.
3. **ENTER** (o doble clic dentro) captura; **ESC** o clic derecho cancela.

La captura se guarda como PNG en el directorio XDG de imágenes
(`xdg-user-dir PICTURES`, p. ej. `~/Imágenes`) y se copia al portapapeles.

En X11 la pantalla se lee directamente. En Wayland se pide al portal
`org.freedesktop.portal.Screenshot` (paquete `xdg-desktop-portal` y el
backend del escritorio); la primera vez el escritorio puede pedir permiso.

## Paquete Debian

```sh
ian build             # el .orig se genera con los ficheros que conoce git (git ls-files)
sudo dpkg -i ../xot_*_all.deb
```

Instala `/usr/bin/xot`, el icono, el lanzador del menú y el arranque
automático en `/etc/xdg/autostart`.

Dependencias: `python3-gi`, `python3-gi-cairo`, `gir1.2-gtk-3.0`.
Recomendadas: `gir1.2-xapp-1.0` (Cinnamon) o
`gir1.2-ayatanaappindicator3-0.1` (GNOME, junto con la extensión
*AppIndicator and KStatusNotifierItem Support*), `gir1.2-notify-0.7` y
`xdg-desktop-portal`.

## Desde el código fuente

```sh
./xot.py            # arranca el icono en segundo plano y libera la shell
./xot.py            # si ya está en marcha, inicia una captura
./xot.py -f         # en primer plano, con la salida en el terminal (depurar)
./install.sh        # lanzador en el menú y arranque automático del usuario
```

Como ejecutar `xot` otra vez con la aplicación en marcha lanza una captura,
se puede asociar a un atajo de teclado del escritorio.

En segundo plano, la salida va a `~/.cache/xot/xot.log`.

## Configuración

`~/.config/xot/config.ini` (se crea al primer arranque, todo comentado):
`save_dir`, `filename` (formato strftime), `notify`, `delay_ms`.
