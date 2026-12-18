"""«Dejar de seguir» un canal: el endpoint es la declaración. Un plugin que
monta POST <router>/unsubscribe obtiene la bandera en /api/plugins; uno que
no, sencillamente no. La SPA no puede sondearlo por su cuenta (un GET sin
ruta cae en el catch-all de la SPA y responde HTML 200), así que el core
lee su propia tabla de rutas."""
from fastapi import APIRouter, FastAPI

from vass import plugins as P


def reg_with(routes: list[str]):
    """Un registro con un plugin cuyo router monta las rutas dadas
    («post:/unsubscribe», «get:/unsubscribe», …)."""
    reg = P.Registry()
    app = FastAPI()
    reg._app = app
    info = P.PluginInfo(id="yt")
    reg.plugins["yt"] = info
    r = APIRouter(prefix="/api/x-yt")
    for spec in routes:
        method, path = spec.split(":", 1)
        getattr(r, method)(path)(lambda: {"ok": True})
    info.reg.routers.append(r)
    app.include_router(r)
    return reg


def test_flag_on_when_the_plugin_mounts_the_route():
    assert reg_with(["post:/unsubscribe"]).status()[0]["unsubscribe"] is True


def test_flag_off_without_the_route():
    assert reg_with([]).status()[0]["unsubscribe"] is False
    assert reg_with(["post:/otracosa"]).status()[0]["unsubscribe"] is False


def test_get_only_is_not_an_unsubscribe():
    # the route must be POSTable: a GET that happens to answer is not the
    # mutation endpoint (and the SPA catch-all makes any GET lie anyway)
    assert reg_with(["get:/unsubscribe"]).status()[0]["unsubscribe"] is False


def test_flag_off_without_app():
    # a plugin that never mounted a router has nothing to declare
    reg = P.Registry()
    reg.plugins["yt"] = P.PluginInfo(id="yt")
    assert reg.status()[0]["unsubscribe"] is False
