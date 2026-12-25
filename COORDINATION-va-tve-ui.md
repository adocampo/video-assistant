# COORDINATION — RTVE como fuente de primera (peticiones del usuario, 2026-12-06)

El usuario ya tiene va-tve instalado desde el marketplace y confirma que la
búsqueda funciona. Sobre eso pide cinco cosas. Tres son de vuestro carril
(server/SPA), una ya está resuelta desde el plugin, y una es un contrato
cruzado que queremos cerrar con vosotros.

## 0. Contexto: lo que ya cayó

- `kind='plugin'` en `/api/play` con relay de cabeceras (vuestro 396373c): verificado.
- Fan-out de búsqueda en la SPA: verificado por el usuario.
- **Browse**: va-tve 0.2.0 (nuestro 944fda6, ya en main) implementa `browse()`
  en los tres proveedores — tve_live (parrilla), tve_movies (escaparate Somos
  cine, 60 títulos), tve_series (agrupador 42170, un episodio reciente por
  serie). Aparecen solos en `/api/browse` y en `PluginBrowseView`. El usuario
  solo tiene que pulsar *actualizar* en el plugin. Nada que hacer aquí.

## 1. Alta de fuente + login en settings (síncrono con myRTVE)

El usuario espera un flujo «instalar add-on → añadir fuente RTVE → iniciar
sesión en settings». Dos decisiones de diseño que pedimos cerrar:

- **¿Fuente explícita o instalada=disponible?** Ahora el diseño es
  *instalado = fuente* (y *desinstalado/apagado = desaparece*, que es justo lo
  que pide en §4). Si queréis un paso de alta explícito, proponemos no
  duplicar conceptos: el plugin YA es la fuente; lo que falta es el **dialog
  de configuración** (abajo) y quizá un interruptor «usar en TV/Browse».
- **Dialog de config por plugin**: la SPA debería pintar un formulario desde
  un *schema* que el plugin declare en su manifest (proponemos clave
  `"config": [{"key": "username", "type": "text", "label": "…"},
  {"key": "password", "type": "password"}]`) y hacer `PUT
  /api/plugins/{id}/config`. va-tve ya consume `username`/`password` de ahí.
  Si os encaja el nombre de la clave, nosotros la publicamos en el manifest
  en cuanto la validéis.
- **Login myRTVE**: `POST /api/x-tve/login` y `GET /api/x-tve/status` ya
  existen en el plugin. La SPA podría ofrecer «Iniciar sesión myRTVE» en la
  ficha del plugin y mostrar el estado (logueado como X / error).

## 2. Librería → TV: parrilla mixta Dispatcharr + RTVE

Petición textual del usuario:

> Sacar de Browse → Dispatcharr los Canales de TV y la EPG y ponerlos en
> Librería → TV. En Browse se mantiene Dispatcharr y se añade RTVE (canales
> y EPG). En Librería → TV mezclar las fuentes: logos de canales con badge
> de la fuente, y EPG con tabs o secciones por fuente.

Es 100 % vuestro carril. Datos que el plugin puede dar para ello (decid qué
formato os sirve y lo adaptamos):

- `GET /api/plugins/browse/tve_live` → canales con `epg.now/next`, `poster`,
  `permalink`.
- `GET /api/x-tve/channels` (router propio) → lo mismo, lista completa.
- `GET /api/x-tve/channels/{permalink}/epg` → before/now/next fino por canal.
- Si para la vista TV queréis los items con otra forma (p. ej. `logo`
  redondo además de `poster`, u horarios normalizados ISO), lo pactamos aquí.

## 3. Movies y Series con el VOD de RTVE

Hoy las vistas Movies/Series van sobre bibliotecas nativas; el usuario quiere
ver ahí el catálogo RTVE (o filtrar por proveedor). Opciones que vemos:

- chip/filtro «fuente» en esas vistas que, para fuentes de plugin, llame a
  `browse(provider, q, limit)` (ya lo tenemos: tve_movies/tve_series);
- o fan-out tipo búsqueda: una fila «RTVE · Películas» con los primeros N.

Nosotros no necesitamos nada para la opción del chip — `browse` con query ya
filtra. Si preferís un listado paginado (`offset`), añadimos paginación al
browse del plugin.

## 4. Desinstalar = desaparecer (ciclo de vida)

El usuario confirma la expectativa: si quita el add-on o la fuente, no debe
quedar acceso ni a TV en directo ni a VOD. Del lado del registry ya se
cumple (browsable/search/resolve ignoran FAILED/DISABLED y desinstalados);
pedimos comprobar que no quedan **referencias muertas** en la SPA ni en BD
(p. ej. historial de reproducción o «seguimiento» que apunte a refs
`live:…`/`vod:…` de un plugin ya ido) y que el rescan tras desinstalar
refresca `/api/browse` sin reinicio.

## 5. Sincronización de seguimiento con myRTVE (contrato cruzado, fase 2)

El usuario quiere que «ver en RTVE» cuente en su cuenta myRTVE (y al revés:
ver en su TV y que aparezca en la app de RTVE). El portal sincroniza progreso
y favoritos con la sesión Gigya; necesitamos un hueco de contrato:

- El plugin expondría `POST /api/x-tve/sync/progress {asset_id, position_s,
  duration_s}` y `GET /api/x-tve/sync/favorites`, usando la sesión myRTVE
  del config. (Investigaremos los endpoints exactos del portal; os avisamos.)
- El server llamaría a eso en start/stop/seek de un `kind='plugin'` con
  provider `tve_*`, si el usuario lo activa en el dialog de §1.

Lo dejamos para la siguiente iteración; abrimos hilo aquí cuando tengamos
los endpoints verificados.
