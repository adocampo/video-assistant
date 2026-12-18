"""La vista de secciones como pestañas: el orden de las pestañas es la
posición en `sections()` y una puede declararse `main` (la página de
aterrizaje) — el core pasa el flag tal cual, nunca reordena. Y las mutaciones
por sección siguen el patrón de la baja: el endpoint es la declaración. Un
plugin que monta POST <router>/section/mutate publica `section_mutations`
en /api/plugins; una sección que declare `mutations` sin la ruta montada
miente, y el core retira la promesa al responder `sections()` (sin endpoint
no hay botones muertos)."""
import asyncio

from fastapi import APIRouter

from vass import plugins as P


class TabProvider:
    id = "tube"
    title = "Tube"

    def __init__(self, sections=None):
        self._sections = sections if sections is not None else [
            {"id": "suscripciones", "title": "Suscripciones"},
            {"id": "sugeridos", "title": "Sugeridos", "main": True},
            {"id": "ver-mas-tarde", "title": "Ver más tarde",
             "mutations": [{"action": "remove", "label": "Quitar",
                            "icon": "mdi-close"}]},
        ]

    async def search(self, query, limit):
        return []

    async def resolve(self, ref):
        return {"url": f"mpv:{ref}"}

    async def sections(self):
        return self._sections

    async def section(self, section_id, limit, offset=0):
        return [{"ref": f"{section_id}-{i}", "title": f"Ítem {i}"}
                for i in range(min(limit, 2))]


def make_reg(provider, routes=()):
    """Registro con un plugin (un proveedor) y, si se piden, rutas montadas
    en su propio router («post:/section/mutate», «get:/section/mutate», …)."""
    reg = P.Registry()
    info = P.PluginInfo(id="tabs")
    reg.plugins["tabs"] = info
    reg.add_provider("tabs", provider, 1.0)
    if routes:
        from fastapi import FastAPI
        app = FastAPI()
        reg._app = app
        r = APIRouter(prefix="/api/x-tabs")
        for spec in routes:
            method, path = spec.split(":", 1)
            getattr(r, method)(path)(lambda: {"ok": True})
        info.reg.routers.append(r)
        app.include_router(r)
    return reg, info


# ---- principal + orden: el core pasa la declaración tal cual ----------------

def test_main_flag_and_order_pass_through_untouched():
    reg, _ = make_reg(TabProvider())
    out = asyncio.run(reg.sections("tube"))
    # el orden de la lista es el orden de las pestañas: el core no reordena
    assert [s["id"] for s in out] == ["suscripciones", "sugeridos",
                                      "ver-mas-tarde"]
    assert out[1]["main"] is True
    assert "main" not in out[0] and "main" not in out[2]


def test_no_main_is_legal_the_first_tab_lands():
    # nadie declara main: la SPA aterriza en la primera; el core no inventa
    reg, _ = make_reg(TabProvider([{"id": "a"}, {"id": "b"}]))
    out = asyncio.run(reg.sections("tube"))
    assert [s["id"] for s in out] == ["a", "b"]
    assert all("main" not in s for s in out)


# ---- section_mutations: el endpoint es la declaración -----------------------

def test_mutations_flag_on_with_the_route():
    reg, info = make_reg(TabProvider(), routes=["post:/section/mutate"])
    assert reg._serves_section_mutations(info) is True
    assert reg.status()[0]["section_mutations"] is True


def test_mutations_flag_off_without_the_route():
    reg, info = make_reg(TabProvider())
    assert reg._serves_section_mutations(info) is False
    assert reg.status()[0]["section_mutations"] is False
    reg, info = make_reg(TabProvider(), routes=["post:/otra"])
    assert reg._serves_section_mutations(info) is False


def test_get_only_is_not_a_mutation_endpoint():
    # la ruta debe poder POSTearse: un GET que responda no es la mutación
    # (y el catch-all de la SPA miente sobre cualquier GET de todos modos)
    reg, info = make_reg(TabProvider(), routes=["get:/section/mutate"])
    assert reg._serves_section_mutations(info) is False


# ---- la guarda: sin endpoint, la declaración de mutations no viaja ---------

def test_mutations_stripped_without_the_endpoint():
    # una sección que promete mutaciones sin montar la ruta miente: el core
    # retira la promesa — sin endpoint no hay botones muertos
    reg, _ = make_reg(TabProvider())
    out = asyncio.run(reg.sections("tube"))
    assert "mutations" not in out[2]


def test_mutations_kept_with_the_endpoint():
    reg, _ = make_reg(TabProvider(), routes=["post:/section/mutate"])
    out = asyncio.run(reg.sections("tube"))
    assert out[2]["mutations"] == [{"action": "remove", "label": "Quitar",
                                    "icon": "mdi-close"}]


def test_mutation_entries_shape_guarded():
    # una acción sin id no es nada que enviar; una lista vacía no es una
    # declaración: la clave se retira entera
    reg, _ = make_reg(TabProvider([
        {"id": "a", "mutations": [{"action": "x"}, "basura", {"sin": "action"}]},
        {"id": "b", "mutations": ["basura"]},
        {"id": "c", "mutations": "no es lista"},
        {"id": "d"},
    ]), routes=["post:/section/mutate"])
    out = asyncio.run(reg.sections("tube"))
    by = {s["id"]: s for s in out}
    assert by["a"]["mutations"] == [{"action": "x"}]
    assert "mutations" not in by["b"]
    assert "mutations" not in by["c"]
    assert "mutations" not in by["d"]
