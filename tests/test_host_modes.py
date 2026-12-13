import sys
from pathlib import Path
import pytest
from gateway import ToolGateway


def test_tilde_expands_with_host_access(tmp_path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("LIBRARY_OPEN_ACCESS", "1")
    assert ToolGateway().resolve_path("~/file") == (str(tmp_path / "file"), None)


def test_wait_for_selected_unsloth(monkeypatch):
    from io import BytesIO
    from library_runtime import unsloth
    monkeypatch.setenv("LIBRARY_OPENAI_COMPATIBLE_BASE_URL","http://localhost:8888/v1")
    monkeypatch.setenv("LIBRARY_UNSLOTH", "1")
    monkeypatch.setenv("LIBRARY_LIBRARIAN_MODEL","q")
    monkeypatch.setenv("LIBRARY_QUANT","Q8_0")
    monkeypatch.setattr(unsloth,"urlopen",lambda *a,**k:BytesIO(b'{"loaded":["other"]}'))
    assert not unsloth.ready()[0]
    monkeypatch.setattr(unsloth,"urlopen",lambda *a,**k:BytesIO(b'{"loaded":["q"],"gguf_variant":"Q8_0"}'))
    assert unsloth.ready()[0]


@pytest.mark.skipif(sys.platform!="linux",reason="Linux optional trial")
def test_trial_is_child_only():
    import ctypes.util
    if not ctypes.util.find_library("seccomp"):
        pytest.skip("libseccomp unavailable")
    from library_runtime.isolation import trial
    assert trial("print(6*7)")["stdout"].strip()=="42"
    assert trial("open('/etc/hostname').read()")["exit_code"]!=0
    assert Path("/etc/hostname").is_file()
