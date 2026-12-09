"""El horno NVENC/NVDEC: el tope de superficies del decodificador por hardware.

«NVDEC requires 35 decode surfaces, exceeding the hardware limit of 32;
capping to 32. Decoding may fail» — el stream pide más superficies de las que
NVDEC da (tope del driver; extra_hw_frames es el pool del downstream, aquí no
pinta). ffmpeg recorta y reza; si además el proceso muere, el source queda
marcado sin hwaccel: la siguiente sesión decodifica por CPU (los filtros y
NVENC ya trabajan en memoria de todos modos).
"""
import io

from vass.transcode import core as tc


def _fake_proc(lines, rc):
    class Fake:
        def __init__(self):
            self.stderr = io.BytesIO(b"".join(lines))
        def wait(self):
            return rc
    return Fake()


_WARN = [b"[hevc @ 0] NVDEC requires 35 decode surfaces, exceeding the "
         b"hardware limit of 32; capping to 32. Decoding may fail.\n"]


def test_drain_stderr_marca_muertos_no_toreros():
    tc._no_hwaccel.clear()
    tc.drain_stderr(_fake_proc(_WARN, 1), "sid1", key="src-malo")
    assert "src-malo" in tc._no_hwaccel          # avisó Y murió: sin GPU la próxima
    tc.drain_stderr(_fake_proc(_WARN, 0), "sid2", key="src-torero")
    assert "src-torero" not in tc._no_hwaccel    # avisó pero sacó el stream: intacto
    tc.drain_stderr(_fake_proc([b"otra cosa\n"], 1), "sid3", key="src-inocente")
    assert "src-inocente" not in tc._no_hwaccel  # murió sin el aviso: no es esto
    tc._no_hwaccel.clear()


def test_build_cmd_respeta_hwaccel_flag(monkeypatch):
    monkeypatch.setitem(tc.GPU, "nvenc", True)
    args = ("http://x/f.mkv", [], {"index": 0, "height": 2160}, {"index": 1},
            None, 1080, "mp4")
    assert "-hwaccel" in tc.build_cmd(*args)
    assert "-hwaccel" not in tc.build_cmd(*args, hwaccel=False)
