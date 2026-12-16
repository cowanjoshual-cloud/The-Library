import sys
from pathlib import Path
import pytest
from gateway import ToolGateway


def test_tilde_expands_with_host_access(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "1")
    assert ToolGateway().resolve_path("~/file") == (str(tmp_path / "file"), None)


def test_unsloth_ready_regardless_of_loaded_model(monkeypatch):
    # Follow-loaded (Josh, 2026-12-15): the Librarian points at Unsloth
    # regardless of which model is loaded — a pinned env model/quant that
    # differs from Studio's loaded model must NOT block readiness; only
    # "nothing loaded" (or no base URL) waits.
    from io import BytesIO
    from library_runtime import unsloth
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL","http://localhost:8888/v1")
    monkeypatch.setenv("LIBRARY_UNSLOTH", "1")
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL","some-pinned-model")
    monkeypatch.setenv("LIBRARY_QUANT","Q8_0")
    monkeypatch.setattr(unsloth,"urlopen",lambda *a,**k:BytesIO(b'{"loaded":["other"],"gguf_variant":"UD-Q4_K_XL"}'))
    ready, why = unsloth.ready()
    assert ready and "other" in why
    monkeypatch.setattr(unsloth,"urlopen",lambda *a,**k:BytesIO(b'{"loaded":[],"gguf_variant":"UD-Q4_K_XL"}'))
    assert not unsloth.ready()[0]
    # A generation (diffusion) model loaded in Studio must NOT be served
    # to the Librarian: readiness waits (paused, not failed) because
    # Studio ignores the requested model name and serves the loaded one.
    monkeypatch.setattr(unsloth,"urlopen",lambda *a,**k:BytesIO(
        b'{"loaded":["flux-image"],"is_diffusion":true}'))
    ready, why = unsloth.ready()
    assert not ready and "flux-image" in why


@pytest.mark.skipif(sys.platform!="linux",reason="Linux optional trial")
def test_trial_is_child_only():
    import ctypes.util
    if not ctypes.util.find_library("seccomp"):
        pytest.skip("libseccomp unavailable")
    from library_runtime.isolation import trial
    assert trial("print(6*7)")["stdout"].strip()=="42"
    assert trial("open('/etc/hostname').read()")["exit_code"]!=0
    assert Path("/etc/hostname").is_file()
