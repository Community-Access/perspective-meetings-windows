import hashlib
import io
from pathlib import Path
from runpy import run_path
from zipfile import ZipFile

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = run_path(str(ROOT / "packaging" / "lgpl_sources.py"))


def _opener(payloads):
    def opener(request, timeout):
        return io.BytesIO(payloads[request.full_url])
    return opener


def _fake_sources(monkeypatch):
    """Replace the pinned downloads with small payloads pinned the same way."""
    sources = []
    payloads = {}
    for source in MODULE["SOURCES"]:
        data = f"source of {source.name}".encode()
        payloads[source.url] = data
        sources.append(MODULE["Source"](source.name, source.url,
                                        hashlib.sha256(data).hexdigest(), len(data)))
    monkeypatch.setitem(MODULE["sources_zip"].__globals__, "SOURCES", tuple(sources))
    monkeypatch.setitem(MODULE["sources_zip"].__globals__, "check_bundled_versions",
                        lambda _application: None)
    return payloads


def test_sources_zip_holds_every_pinned_source_and_a_readme(tmp_path, monkeypatch):
    payloads = _fake_sources(monkeypatch)
    archive = MODULE["sources_zip"](tmp_path, "2.1.0", tmp_path / "app", tmp_path / "cache",
                                    opener=_opener(payloads))
    assert archive.name == "Perspective-Meetings-2.1.0-lgpl-sources.zip"
    with ZipFile(archive) as zf:
        names = zf.namelist()
        readme = zf.read("README.txt").decode()
    assert names[0] == "README.txt"
    for source in MODULE["SOURCES"]:
        assert source.name in names
        assert source.name in readme
    for library in ("nvdaControllerClient64.dll", "libheif", "libde265",
                    "support@community-access.org", "2.1.0"):
        assert library in readme
    # The cache is reused: a second zip needs no network.
    (tmp_path / "again").mkdir()
    MODULE["sources_zip"](tmp_path / "again", "2.1.0", tmp_path / "app", tmp_path / "cache",
                          opener=lambda *_a, **_k: pytest.fail("downloaded again"))


def test_a_download_that_does_not_match_its_pin_is_refused(tmp_path):
    source = MODULE["SOURCES"][1]
    with pytest.raises(RuntimeError, match="pinned SHA-256"):
        MODULE["fetch"](source, tmp_path, opener=_opener({source.url: b"substituted"}))
    assert list(tmp_path.iterdir()) == []


def test_pins_match_the_pi_heif_the_release_is_built_with():
    constraints = (ROOT / "packaging" / "constraints.txt").read_text(encoding="utf-8")
    assert f"pi_heif=={MODULE['PI_HEIF_VERSION']}" in constraints
    assert all(source.url.startswith("https://") for source in MODULE["SOURCES"])


def test_bundled_versions_are_the_ones_the_zip_describes(tmp_path):
    pi_heif = pytest.importorskip("pi_heif")
    import importlib.metadata
    if importlib.metadata.version("pi_heif") != MODULE["PI_HEIF_VERSION"]:
        pytest.skip("another pi-heif is installed")
    app = tmp_path / "app"
    (app / "licenses" / f"pi_heif-{MODULE['PI_HEIF_VERSION']}").mkdir(parents=True)
    for name in ("nvdaControllerClient64.dll", "libheif-x.dll", "libde265-x.dll"):
        (app / name).touch()
    MODULE["check_bundled_versions"](app)
    assert pi_heif.libheif_info()["libheif"] == MODULE["LIBHEIF_VERSION"]
    (app / "libde265-x.dll").unlink()
    with pytest.raises(RuntimeError, match="libde265"):
        MODULE["check_bundled_versions"](app)
