# Espec de estilo clonada de Music Assistant (2026-11-17)

Extraída del CSS real de nuestra MA (`samael:8095`): `index-ByumMlUl.css`,
`Default-CIYdjHhh.css` y los chunks JS (`Default-*.js`, shadcn-vue sidebar).
VA replica estos valores en `ShellView.vue`, `vuetify.js` y `SettingsCard.vue`.

## Paleta dark (tokens shadcn de MA)

| Token | Valor |
|---|---|
| `--background` | `#181818` |
| `--card` / `--popover` / `--sidebar` | `#232323` |
| `--secondary` / `--muted` / `--accent` | `#2d2d2d` |
| `--primary` / `--ring` | `#03a9f4` |
| `--muted-foreground` | `#a0a0a0` |
| `--border` / `--input` | `#3d3d3d` |
| `--sidebar-accent` (hover/activo) | `#ffffff1f` (blanco 12%) |
| `--sidebar-foreground` | `#fff` |

## Sidebar (ancho 16rem = 256px; rail 3rem = 48px)

- **Cabecera** (`.sidebar-header`): flex, gap 6px, margen `2px 15px 8px 7px`,
  logo **30×30**, título **1.2rem / 700** con margen-izq 10px. Clic → home.
- **Label de sección** (SidebarGroupLabel): `h-8` (32px), `px-2`, **12px**,
  `font-medium`, color `sidebar-foreground/70`.
- **Item** (SidebarMenuButton default): `p-2` → **36px** de alto, `text-sm`
  (**14px**), `gap-2` (8px), icono `size-4` (**16px**), `rounded-md` (6px),
  `gap-1` (4px) entre items.
- **Activo/hover**: `bg-sidebar-accent` (`#ffffff1f`), texto blanco (nunca azul).
- **Footer usuario**: avatar 32px, nombre 14px, sub 12px `#a0a0a0`, menú ⋮;
  encima, a la derecha, toggle con `mdi-page-layout-sidebar-left`.

## Toolbar de contenido

- Altura **55px**, `px-4`, icono 20px + título **1rem/500** (gap 10px),
  borde inferior `#3d3d3d`.

## Iconos: MA usa LUCIDE en la sidebar (no MDI)

Config real (`Default-*.js`): discover=`compass`, search=`search`,
browse=`folder`, albums=`disc`, tracks=`music`, playlists=`list-music`,
audiobooks=`book-audio`, radios=`radio`, genres=`layers`, party=`party-popper`,
visualizer=`droplet`, settings=`settings`. VA replica los comunes con
`lucide-vue-next` (16px en items, 20px en toolbar) y usa equivalentes para lo
propio: movies=`clapperboard`, shows=`tv-minimal`, libraries=`database`,
transcoding=`cpu`, homeassistant=`house`. El toggle del drawer sí es MDI
(`mdi-page-layout-sidebar-left`).

## Notas

- MA migró el frontend a shadcn-vue (Tailwind + reka-ui); sus clases utilitarias
  viven en los chunks JS, los tokens de color en el index.css.
- El badge "Ctrl K" es texto plano (`text-caption`, `#a0a0a0`).
- Cards de settings: fondo `#232323` sobre `#181818`, hover `#2d2d2d`.
