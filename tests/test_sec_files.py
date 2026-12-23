"""Audit 2026-12-23: the address of the site's webhooks is checked public at the very send (a name of the internet may lead inside), and
every upload of a table is refused by the sizes inside the zip before openpyxl unpacks it."""
from __future__ import annotations

import io
import socket
import zipfile

import openpyxl
import pytest

from tires_sync import finance_file, finance_split, km_files, site_hooks, supplier_sale


def _names(monkeypatch, ip):
    monkeypatch.setattr(socket, "getaddrinfo", lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port))])


@pytest.mark.parametrize("ip", ["127.0.0.1", "169.254.169.254", "10.0.0.5", "192.168.1.1"])
def test_a_webhook_name_that_leads_inside_is_never_posted_to(monkeypatch, ip):
    _names(monkeypatch, ip)
    opened = []
    monkeypatch.setattr(socket, "create_connection", lambda *a, **k: opened.append(a) or (_ for _ in ()).throw(AssertionError("connected")))
    assert site_hooks.clean_url("https://site.example.com/hook")                        # the check of the form sees no IP: as before
    with pytest.raises(site_hooks.InnerAddress):
        site_hooks.pinned_transport("POST", "https://site.example.com/hook", {}, b"{}")
    assert opened == []


def test_a_public_name_is_posted_to_the_address_it_was_checked_at(monkeypatch):
    _names(monkeypatch, "93.184.216.34")
    seen = []

    def connect(address, timeout=None, *a, **k):
        seen.append(address)
        raise OSError("no network in the test")
    monkeypatch.setattr(socket, "create_connection", connect)
    with pytest.raises(OSError):
        site_hooks.pinned_transport("POST", "https://site.example.com:8443/hook?x=1", {"X-TS-Event-Id": "e"}, b"{}")
    assert seen == [("93.184.216.34", 8443)]


def test_the_failure_of_an_inner_address_is_a_retry_of_the_event_not_a_send():
    assert issubclass(site_hooks.InnerAddress, OSError)                                 # flush: «not HTTP» — the run stops, tried again later


def _bomb() -> bytes:
    book = openpyxl.Workbook()
    book.active.append(("Этап", "Кол-во"))
    plain = io.BytesIO()
    book.save(plain)
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(plain.getvalue())) as src, zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst:
        for info in src.infolist():
            dst.writestr(info, src.read(info))
        dst.writestr("xl/media/big.bin", b"\0" * (km_files.UNZIP_MAX + 1))
    assert len(out.getvalue()) < 2 * 1024 * 1024                                        # passes the size limit of an upload
    return out.getvalue()


def test_a_zip_bomb_is_refused_by_every_reader_of_a_table_before_it_is_unpacked(monkeypatch):
    bomb = _bomb()
    monkeypatch.setattr(openpyxl, "load_workbook", lambda *a, **k: (_ for _ in ()).throw(AssertionError("unpacked")))
    with pytest.raises(finance_file.FileError, match="распаковывается"):
        finance_file.read_xlsx(bomb)
    with pytest.raises(finance_split.SplitError, match="распаковывается"):
        finance_split.read_checked(bomb)
    with pytest.raises(ValueError, match="распаковывается"):
        supplier_sale.file_text(bomb, "sale.xlsx")


def test_an_ordinary_table_and_a_non_zip_are_not_taken_for_a_bomb():
    book = openpyxl.Workbook()
    book.active.append(("a", "b"))
    plain = io.BytesIO()
    book.save(plain)
    assert not km_files.unzip_too_big(plain.getvalue()) and not km_files.unzip_too_big(b"not a zip")
