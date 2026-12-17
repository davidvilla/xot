# xot

Icono en el área de notificaciones (GNOME/Cinnamon, X11 y Wayland) para
capturar una región de la pantalla.

1. Clic en el icono → «Capturar región».
2. Arrastra para seleccionar la región. Se puede ajustar:
   - arrastrando el interior para moverla,
   - arrastrando los tiradores de bordes y esquinas para redimensionarla,
   - con las flechas (mover) o Mayús+flechas (redimensionar); Ctrl = pasos de 10 px.
3. **ENTER** (o doble clic dentro) captura; **ESC** o clic derecho cancela.

El **clic central** sobre el icono repite, por omisión, el último tipo de
captura hecha en la sesión (región, ventana o repetir la última región); en
las preferencias se puede cambiar para que capture siempre una región o una
ventana. En modo «último», si aún no se ha hecho ninguna captura, abre el
menú; en GNOME (AppIndicator) no se puede abrir el menú desde la
aplicación, así que hace una captura de región. En GNOME el menú lleva además
una entrada con la acción del clic central («Repetir la última captura»,
«Capturar región» o «Capturar ventana»).

Al capturar suena el evento `screen-capture` del tema de sonidos del
escritorio (con libcanberra, `gir1.2-gsound-1.0`) y la zona capturada
destella: en la captura de región, toda la pantalla; en la de ventana, la
zona capturada, con el destello del propio escritorio pedido por D-Bus
(`org.Cinnamon.FlashArea`; GNOME Shell solo se lo permite a sus
herramientas) o, si no lo da, uno de xot.

Otras opciones (ver «Configuración»):

- **Repetir la última región** (menú o `xot --repeat`): captura otra vez la
  misma zona sin seleccionarla, para series de capturas idénticas.
- **Retardo** con cuenta atrás en pantalla, para desplegar un menú antes de
  que se congele la pantalla. En la captura de ventana, la cuenta empieza
  después de elegir la ventana. La **rueda del ratón** sobre el icono lo
  sube o baja de segundo en segundo (0–60) y muestra el nuevo valor en el
  mismo recuadro de la cuenta atrás; queda guardado en la configuración.
- **Puntero del ratón** en la captura (solo X11, extensión XFixes).
- **Acabado**: esquinas redondeadas y sombra sobre fondo transparente.

La captura se guarda como PNG en el directorio XDG de imágenes
(`xdg-user-dir PICTURES`, p. ej. `~/Imágenes`) y se copia al portapapeles.

## Captura de ventana (X11)

«Capturar ventana» en el menú (o `xot --window`, también asociable a un
atajo): el cursor pasa a ser una cruz, se hace clic en una ventana y se
captura con un margen alrededor sobre un fondo liso (blanco por defecto),
aunque en el escritorio haya otras ventanas o un fondo de pantalla detrás:
xot pone una ventana de ese color justo debajo mientras captura. Antes se
puede redimensionar a un tamaño fijo y colocar centrada o en una posición
fija, útil para que varias capturas salgan iguales. Usa `xwininfo` (paquete
`x11-utils`) y, si está, `wmctrl`.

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
*AppIndicator and KStatusNotifierItem Support*), `gir1.2-notify-0.7`,
`xdg-desktop-portal`, `gir1.2-gsound-1.0` y `sound-theme-freedesktop`
(sonido), y `x11-utils` y `wmctrl` (captura de ventana).

## Desde el código fuente

```sh
./xot.py            # arranca el icono en segundo plano y libera la shell
./xot.py            # si ya está en marcha, inicia una captura
./xot.py --window   # captura de ventana (X11), arranque o no la aplicación
./xot.py --repeat   # repite la última región
./xot.py --preferences
./xot.py -f         # en primer plano, con la salida en el terminal (depurar)
./install.sh        # lanzador en el menú y arranque automático del usuario
```

Como ejecutar `xot` otra vez con la aplicación en marcha lanza una captura,
se puede asociar a un atajo de teclado del escritorio.

En segundo plano, la salida va a `~/.cache/xot/xot.log`.

## Configuración

«Preferencias…» en el menú (o `xot --preferences`) abre un diálogo con todas
las opciones: carpeta y nombre de las capturas, notificación, clic central,
retardo, puntero, sonido, destello, acabado y, para la captura de ventana,
tamaño fijo, posición, margen y fondo liso con su color.

La casilla «Iniciar xot al entrar en la sesión» no va en `config.ini`: activa
o desactiva el arranque automático para el usuario con
`~/.config/autostart/xot.desktop` (una copia de la del sistema con `Hidden` y
`X-GNOME-Autostart-enabled`, como hacen las herramientas de «Aplicaciones al
inicio» de los escritorios).

Se guardan en `~/.config/xot/config.ini` (se crea al primer arranque, todo
comentado), que también se puede editar a mano: `save_dir`, `filename`
(formato strftime), `notify`, `middle_click` (`last`, `region` o
`window`), `delay_ms`, `sound`, `flash`, `capture_delay`,
`pointer`, `rounded`, `corner_radius`, `shadow`, `window_resize`,
`window_size` (p. ej. `1100x600`), `window_place` (`keep`, `center` o
`fixed`), `window_x`, `window_y`, `window_margin`, `window_backdrop` y
`window_background`. La última región se guarda en `~/.cache/xot/last-region`.
