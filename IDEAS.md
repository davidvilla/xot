# Ideas pendientes

## Captura de ventana en Wayland

Ahora «Capturar ventana» solo funciona en X11: en Wayland una aplicación no
puede elegir una ventana ajena con un clic, conocer su geometría, moverla,
redimensionarla, traerla al frente ni poner una ventana propia justo debajo
(el fondo liso). Las APIs D-Bus de captura de ventana de GNOME Shell y KWin
están restringidas a sus propias herramientas.

Plan: usar el portal ScreenCast (`org.freedesktop.portal.ScreenCast`).

1. `CreateSession` → `SelectSources` con `types = WINDOW` (2), `cursor_mode`
   según la opción `pointer` y `persist_mode = 2` guardando el
   `restore_token` (p. ej. en `~/.cache/xot/`) para no mostrar el diálogo
   del escritorio en cada captura.
2. `Start` → nodo PipeWire de la ventana elegida → `OpenPipeWireRemote`.
3. Tomar un solo fotograma con GStreamer (`pipewiresrc fd=… path=…` →
   `videoconvert` → `appsink`) y cerrar la sesión.
4. Componer la imagen en xot: fondo liso de `window_background` y
   `window_margin` alrededor, sin ventana de fondo, más el acabado y los
   efectos de siempre.

Limitaciones: sin redimensión ni colocación (`window_resize`,
`window_place` no aplican); la ventana se elige en el diálogo del escritorio,
no con un clic; según el compositor pueden faltar la barra de título o la
sombra.

Dependencias, solo recomendadas (sin ellas, la opción no aparece):
`gir1.2-gstreamer-1.0`, `gstreamer1.0-pipewire`.

Alternativa más simple, descartada por ahora: el portal Screenshot con
`interactive = true` abre la herramienta de capturas del escritorio, pero
entonces no hay fondo liso, margen ni redimensión garantizados.

Probar en una sesión GNOME Wayland (la sesión habitual es Cinnamon X11).
