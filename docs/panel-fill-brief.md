# Brief: opción «llenar pantalla» (fill) por título en el Panel

Propuesta del usuario (26/11): un ajuste **en la ficha de cada peli/serie** para quien quiera
verla a pantalla completa en el Panel, en vez del letterbox con bandas. El usuario titular está
a gusto con el letterbox; es para otros usuarios. Va al agente de VA porque la decisión de
«llenar» se toma al elegir/elaborar el stream.

## Contexto geométrico (medido)

- Pantalla del Portal: **1280×800 = 16:10 (1.600)**. El Show 5 es ~16:9, más panorámico.
- Casi todo el cine/TV es 16:9 (1.777) o más ancho. 16:9 **no llena** 16:10: quedan bandas
  arriba/abajo (~53px ya centrado). Es letterbox correcto, no un bug (el centrado ya se
  arregló en el firmware: ver `panel-aspect-notes.md`).
- Llenar 16:10 con una fuente más ancha **siempre** implica recorte o deformación. No hay
  tercera opción. Cuanto más ancha la fuente, más se recorta:
  - 16:9 → se pierden ~10% de los bordes laterales (apenas se nota). Buen candidato.
  - 2.39:1 (cine panorámico) → se perdería ~33% del ancho. Feo; fill no suele merecer la pena.
  - Estirar (achatar) llena sin recorte pero deforma; normalmente indeseable.

## Los dos caminos de implementación

### Camino A — recorte en el transcode (solo VA, sin tocar firmware)

VA añade un toggle «llenar pantalla» por título. Cuando esté activo y el contenido pase por
`/transcode`, cambiar el filtro de escala de `scale=-2:{h}` a cubrir y recortar a 16:10:

```
-vf "scale=1280:800:force_original_aspect_ratio=increase,crop=1280:800"
```

(o `scale=-2:{h}` primero y luego cubrir; la idea es que la salida sea 1280×800 exactos). La
salida ya es 16:10, el Panel la reproduce a pelo y llena la pantalla.

- **Ventaja:** 100% del lado VA, el firmware no se entera. Para TV/IPTV/VOD que ya transcodifican
  es casi gratis (solo cambia el filtro).
- **Coste:** para contenido que hoy va en *direct play* (pelis Plex que el Panel reproduce
  directas), aplicar recorte **obliga a transcodificar** (se pierde el directo y cuesta CPU).
  VA debería avisar de eso en la ficha, o limitar el toggle a contenido que ya transcodifica.
- **Nota:** el techo de resolución del perfil del Panel conviene fijarlo a 1280×800 para no
  gastar bits en un alto que el Portal no muestra.

### Camino B — recorte en el reproductor (firmware + una pista de VA)

El Panel recorta/estira en pantalla, sin tocar el stream. Necesita un cambio pequeño de
firmware en tres puntos:

1. La acción `play_video` gana un campo `fill` (hoy solo tiene `url` y `title`).
2. La línea de control lleva la pista: `video play <id> <url> <title> fill`.
3. `VideoActivity` aplica un *center-crop* (matriz de transformación sobre la surface) o un
   estirado cuando `fill` esté presente.

- **Ventaja:** funciona para **todas** las fuentes, incluido direct play, **sin coste de
  transcode** (el Panel solo recorta lo que ya está decodificando). Es la forma «barata y
  universal» de llenar.
- **Coste:** trabajo de firmware (lo puedo hacer yo si se elige este camino). VA solo
  recordaría la preferencia por título y mandaría `fill=true` al llamar `play_video`.

## Recomendación

- Si se quiere **cero trabajo de firmware**: Camino A, pero limitándolo a contenido que ya
  transcodifica (o avisando del coste en directo).
- Si se quiere **la mejor experiencia universal** (incluye Plex directo, sin CPU extra): Camino
  B. El lado de VA es trivial (un flag por título que se pasa como `fill` a `play_video`); el
  grueso lo asumo yo en el firmware. **Sugiero B** y que yo prepare el `fill` en el firmware
  para que VA solo cablee la UI.

## Contrato actual (para referencia)

`esphome.panel_play_video` acepta hoy `{url, title}`. Estado/posición/fin/error viajan por
sensores (`sensor.panel_video_*`). Un `fill` sería un argumento nuevo de esa acción (Camino B)
o nada visible para el firmware (Camino A).
