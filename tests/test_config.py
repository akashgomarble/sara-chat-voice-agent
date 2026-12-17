import os
import ssl
from types import SimpleNamespace

from sara import config


def _paths(cafile, capath=None):
    return SimpleNamespace(cafile=cafile, capath=capath)


def test_missing_system_ca_bundle_falls_back_to_certifi(monkeypatch, tmp_path):
    """python.org Python on macOS has no CA bundle: websockets to Sarvam fail CERTIFICATE_VERIFY_FAILED unless we point at certifi."""
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: _paths(str(tmp_path / "nope.pem")))
    assert config.ensure_ca_bundle() == "certifi"
    assert os.path.exists(os.environ["SSL_CERT_FILE"])


def test_a_working_system_bundle_is_left_alone(monkeypatch, tmp_path):
    good = tmp_path / "cert.pem"
    good.write_text("x")
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    monkeypatch.setattr(ssl, "get_default_verify_paths", lambda: _paths(str(good)))
    assert config.ensure_ca_bundle() == "system"
    assert "SSL_CERT_FILE" not in os.environ


def test_an_explicit_ssl_cert_file_wins(monkeypatch):
    monkeypatch.setenv("SSL_CERT_FILE", "/somewhere/else.pem")
    assert config.ensure_ca_bundle() == "SSL_CERT_FILE"
    assert os.environ["SSL_CERT_FILE"] == "/somewhere/else.pem"
