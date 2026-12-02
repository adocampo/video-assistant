"""Plugin de ejemplo para Video Assistant: drop-in en <VASS_DATA_DIR>/plugins/.

Demuestra el contrato mínimo: un proveedor buscable + un router propio.
Ver docs/plugins.md para el contrato completo.
"""
from fastapi import APIRouter


class HolaProvider:
    id = "hola"
    title = "Saludos"

    async def search(self, query, limit):
        return [{"ref": f"hola:{query}", "title": f"Hola, {query}!"}]

    async def resolve(self, ref):
        return {"url": f"say:{ref.split(':', 1)[1]}"}


router = APIRouter(prefix="/api/x-hola", tags=["hola"])


@router.get("/ping")
def ping():
    return {"pong": True, "config": _api.config()}


_api = None


def register(api):
    global _api
    _api = api
    api.add_provider(HolaProvider())
    api.add_router(router)
    api.on_startup(_arranque)


async def _arranque():
    # si esto revienta, el plugin queda "degraded" y VASS arranca igual
    print("vass_hola: plugin de ejemplo en marcha")
