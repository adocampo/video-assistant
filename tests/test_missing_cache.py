"""Missing logos and guides are cacheable for a short while."""
import pytest
from fastapi import HTTPException
from sqlmodel import Session

from vass.db import Source, engine
from vass.routers.sources import darr_epg_schedule


async def test_no_guide_404_is_briefly_cacheable():
    with Session(engine) as db:
        s = Source(name="epg404", kind="dispatcharr", config_json="{}")
        db.add(s)
        db.commit()
        db.refresh(s)
        try:
            with pytest.raises(HTTPException) as err:
                await darr_epg_schedule(s.id, 424242, None, db)
        finally:
            db.delete(s)
            db.commit()
    assert err.value.status_code == 404
    assert err.value.headers["Cache-Control"] == "private, max-age=300"
