"""Тесты клиента YandexDAV"""

import json
import os
import pytest
from unittest.mock import patch, MagicMock, mock_open, call


# ---------------------------------------------------------------------------
# Фикстуры
# ---------------------------------------------------------------------------

@pytest.fixture
def dav():
    from core.cloud import YandexDAV
    return YandexDAV("test_token")


@pytest.fixture
def mock_response():
    resp = MagicMock()
    resp.status_code = 200
    resp.headers = {"content-length": "100"}
    resp.iter_content = MagicMock(return_value=[b"data"])
    return resp


# ---------------------------------------------------------------------------
# validate_token
# ---------------------------------------------------------------------------

class TestValidateToken:
    def test_empty_token_returns_false(self):
        from core.cloud import YandexDAV
        d = YandexDAV("")
        assert d.validate_token() is False
        assert d.is_valid is False

    def test_valid_207_response(self, dav):
        resp = MagicMock(status_code=207)
        with patch("requests.request", return_value=resp):
            assert dav.validate_token() is True
            assert dav.is_valid is True

    def test_invalid_401_response(self, dav):
        resp = MagicMock(status_code=401)
        with patch("requests.request", return_value=resp):
            assert dav.validate_token() is False
            assert dav.is_valid is False

    def test_unexpected_status_returns_false(self, dav):
        resp = MagicMock(status_code=500)
        with patch("requests.request", return_value=resp):
            assert dav.validate_token() is False

    def test_network_error_returns_false(self, dav):
        import requests
        with patch("requests.request", side_effect=requests.exceptions.ConnectionError()):
            assert dav.validate_token() is False


# ---------------------------------------------------------------------------
# delete
# ---------------------------------------------------------------------------

class TestDelete:
    def test_delete_success_204(self, dav):
        resp = MagicMock(status_code=204)
        with patch("requests.request", return_value=resp):
            assert dav.delete("/Apps/CloudSaves/abc/file.zip") is True

    def test_delete_already_gone_404(self, dav):
        resp = MagicMock(status_code=404)
        with patch("requests.request", return_value=resp):
            assert dav.delete("/Apps/CloudSaves/abc/file.zip") is True

    def test_delete_server_error_returns_false(self, dav):
        resp = MagicMock(status_code=500)
        with patch("requests.request", return_value=resp):
            assert dav.delete("/path") is False

    def test_delete_network_error_returns_false(self, dav):
        import requests
        with patch("requests.request", side_effect=requests.exceptions.Timeout()):
            assert dav.delete("/path") is False


# ---------------------------------------------------------------------------
# upload
# ---------------------------------------------------------------------------

class TestUpload:
    def test_upload_success(self, dav, tmp_path):
        test_file = tmp_path / "save.zip"
        test_file.write_bytes(b"fake zip content")

        resp_mkcol = MagicMock(status_code=201)
        resp_put = MagicMock(status_code=201)

        with patch("requests.request", return_value=resp_mkcol), \
             patch("requests.put", return_value=resp_put):
            result = dav.upload(str(test_file), "/Apps/CloudSaves/abc/saves.zip")

        assert result is True

    def test_upload_progress_callback_called(self, dav, tmp_path):
        test_file = tmp_path / "save.zip"
        test_file.write_bytes(b"x" * 1000)

        resp_mkcol = MagicMock(status_code=201)
        resp_put = MagicMock(status_code=201)
        progress_values = []

        with patch("requests.request", return_value=resp_mkcol), \
             patch("requests.put", return_value=resp_put):
            dav.upload(str(test_file), "/remote/path.zip",
                       progress_callback=progress_values.append)

        assert len(progress_values) > 0
        assert progress_values[-1] == 100

    def test_upload_raises_on_http_error(self, dav, tmp_path):
        test_file = tmp_path / "save.zip"
        test_file.write_bytes(b"data")

        resp_mkcol = MagicMock(status_code=201)
        resp_put = MagicMock(status_code=507)  # Insufficient Storage

        with patch("requests.request", return_value=resp_mkcol), \
             patch("requests.put", return_value=resp_put):
            with pytest.raises(Exception, match="HTTP 507"):
                dav.upload(str(test_file), "/remote/path.zip")


# ---------------------------------------------------------------------------
# download
# ---------------------------------------------------------------------------

def _make_streaming_response(status_code, chunks=None, content_length=None):
    """Создаёт мок ответа requests.get() с поддержкой context manager."""
    resp = MagicMock()
    resp.status_code = status_code
    resp.headers = {}
    if content_length is not None:
        resp.headers["content-length"] = str(content_length)
    resp.iter_content = MagicMock(return_value=chunks or [])
    resp.__enter__ = MagicMock(return_value=resp)
    resp.__exit__ = MagicMock(return_value=False)
    return resp


class TestDownload:
    def test_download_success(self, dav, tmp_path):
        out_file = tmp_path / "out.zip"
        resp = _make_streaming_response(200, chunks=[b"data"], content_length=4)

        with patch("requests.get", return_value=resp):
            result = dav.download("/remote/path.zip", str(out_file))

        assert result is True
        assert out_file.read_bytes() == b"data"

    def test_download_returns_false_on_404(self, dav, tmp_path):
        out_file = tmp_path / "out.zip"
        resp = _make_streaming_response(404)

        with patch("requests.get", return_value=resp):
            assert dav.download("/missing.zip", str(out_file)) is False

    def test_download_progress_callback(self, dav, tmp_path):
        out_file = tmp_path / "out.zip"
        chunk = b"x" * 100
        resp = _make_streaming_response(200, chunks=[chunk], content_length=100)

        progress_values = []
        with patch("requests.get", return_value=resp):
            dav.download("/remote/path.zip", str(out_file),
                         progress_callback=progress_values.append)

        assert 100 in progress_values


# ---------------------------------------------------------------------------
# upload_json / download_json
# ---------------------------------------------------------------------------

class TestJsonRoundtrip:
    def test_upload_json_calls_upload(self, dav):
        data = {"key": "value", "list": [1, 2, 3]}
        with patch.object(dav, "upload", return_value=True) as mock_upload:
            result = dav.upload_json(data, "/path/data.json")

        assert result is True
        mock_upload.assert_called_once()

    def test_upload_json_cleans_temp_file(self, dav):
        created_files = []

        original_upload = dav.upload

        def capturing_upload(local, remote, **kw):
            created_files.append(local)
            return True

        with patch.object(dav, "upload", side_effect=capturing_upload):
            dav.upload_json({"x": 1}, "/path/data.json")

        for f in created_files:
            assert not os.path.exists(f), f"Временный файл не удалён: {f}"

    def test_download_json_returns_parsed_data(self, dav):
        expected = {"profiles": [], "version": "1.0"}
        resp = MagicMock(status_code=200)
        resp.json.return_value = expected

        with patch("requests.get", return_value=resp):
            result = dav.download_json("/path/data.json")

        assert result == expected

    def test_download_json_returns_none_when_not_found(self, dav):
        resp = MagicMock(status_code=404)
        with patch("requests.get", return_value=resp):
            assert dav.download_json("/missing.json") is None
