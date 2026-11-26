# Geometría de vídeo en el Panel (Portal): franjas y aspecto

Informe desde el firmware (fork `adocampo/techo5-panel`, rama `video`) sobre el reporte del
usuario: «en el Panel se ve una franja negra grande abajo; en el Echo Show 5 no; cambiar la
calidad 540→720 no la cambia». Conclusión corta: **la mayor parte era un bug de centrado del
Panel, ya arreglado en el firmware**. Queda una decisión de producto para VA (¿llenar o
letterbox?). Detalle medido:

## Lo que se midió

- **Pantalla del Portal:** 800×1280 nativo → **1280×800 en landscape, aspecto 1.600 (16:10)**.
  El Show 5 es ~1024×600 (≈1.70), más panorámico que el Portal: por eso la misma fuente
  16:9 deja menos franja en el Show que en el Portal. No es un defecto, es geometría.
- **El transcode de VA** (`va/transcode/core.py:342`) escala con `scale=-2:{altura}`: ancho
  automático, **aspecto del original intacto**. Por eso la franja **no** cambia al pasar de
  540 a 720: la altura baja, el aspecto no, y la franja depende del aspecto. Comportamiento
  correcto; no hay bug aquí.
- **Captura de pantalla real** reproduciendo un TS 1330×720 (aspecto 1.847) en el Portal:
  imagen 1280×693 **pegada arriba** (banda arriba 0px, banda abajo 107px). Un reproductor
  centraría: 53px arriba y 53px abajo. Eso era un bug del `VideoView` del Panel (el
  `FrameLayout` aparcaba la caja arriba-izquierda). **Arreglado en el firmware** (centrado
  vertical). Tras el arreglo, una fuente 16:9 en el Portal luce ~53px arriba y abajo, igual
  que en cualquier reproductor.

## Qué NO es (para descartar)

- No es la calidad del transcode: la franja es aspecto, no resolución.
- No es un recorte de VA: VA manda el aspecto original, que es lo correcto.
- No es el decodificador: imagen y sonido van perfectos (verificado Plex/VOD/local/IPTV).

## Lo que sí puede decidir VA (producto, no bug)

Tras el centrado, una fuente más ancha que 16:10 (casi todo el cine y la TV 16:9) deja franja
en el Portal porque **16:9 no llena 16:10**. Es letterbox correcto, idéntico al que haría VLC.
Aun así, si el usuario quiere **pantalla llena** en el Panel, hay dos caminos y ambos son de VA:

1. **Modo recorte/zoom (recomendado si se pide):** para el Panel, transcodar con
   `scale=1280:800:force_original_aspect_ratio=increase,crop=1280:800` — recorta ~10% del
   ancho en una fuente 16:9 para llenar 16:10 sin banda. Coste: pierde los bordes. Sería un
   flag del perfil del Panel («fill» vs «fit»), no un cambio global.
2. **Perfil del Panel consciente de la pantalla:** fijar el techo de resolución del transcode
   a 1280×800 para no gastar bits en un alto que el Portal no muestra. Optimización, no
   corrección.

Ninguna de las dos es necesaria para que se vea bien: con el centrado del firmware, el
comportamiento ya es el estándar (letterbox simétrico). Son mejoras si el usuario pide
«que llene la pantalla».

## Verificación desde el firmware

Tras el arreglo de centrado, reproducido un TS y capturada pantalla: imagen centrada, bandas
repartidas arriba/abajo. El lado VA no necesita tocar nada para el caso normal.
