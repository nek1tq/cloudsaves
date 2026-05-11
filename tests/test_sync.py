"""Тесты движка синхронизации SyncEngine"""

import os
import zipfile
import pytest
from unittest.mock import MagicMock, patch, call
from pathlib import Path


# ---------------------------------------------------------------------------
# Фикстуры
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_dav():
    dav = MagicMock()
    dav.upload.return_value = True
    dav.download.return_value = True
    dav.upload_json.return_value = True
    dav.download_json.return_value = []
    dav.delete.return_value = True
    return dav


@pytest.fixture
def profile(tmp_path):
    saves_dir = tmp_path / "saves"
    saves_dir.mkdir()
    (saves_dir / "save1.sav").write_text("data1")
    (saves_dir / "save2.sav").write_text("data2")

    return {
        "id": "test_game_abc",
        "title": "Test Game",
        "local_dir": str(saves_dir),
        "exe_path": str(tmp_path / "game.exe"),
        "torrent_local": "",
        "playtime": 0,
        "is_archive": False,
    }


@pytest.fixture
def engine(mock_dav, profile, tmp_path, monkeypatch):
    import core.sync as sync_module
    monkeypatch.setattr(sync_module, "STORAGE_DIR", tmp_path)

    # SyncEngine — QObject, нужно приложение Qt
    from PySide6.QtWidgets import QApplication
    import sys
    app = QApplication.instance() or QApplication(sys.argv)

    from core.sync import SyncEngine
    save_cb = MagicMock()
    eng = SyncEngine(mock_dav, profile, save_cb)
    return eng


# ---------------------------------------------------------------------------
# _version_filename
# ---------------------------------------------------------------------------

class TestVersionFilename:
    def test_format(self, engine):
        name = engine._version_filename(1700000000)
        assert name == "save_v1700000000.zip"

    def test_is_staticmethod_callable_from_class(self):
        from core.sync import SyncEngine
        name = SyncEngine._version_filename(42)
        assert name == "save_v42.zip"


# ---------------------------------------------------------------------------
# _backup_local
# ---------------------------------------------------------------------------

class TestBackupLocal:
    @staticmethod
    def _backup_dir(local_dir):
        p = Path(local_dir)
        return p.parent / f"{p.name}__backup"

    def test_creates_backup_dir(self, engine, profile):
        engine._backup_local()
        assert self._backup_dir(profile["local_dir"]).exists()

    def test_no_error_if_dir_missing(self, engine, profile):
        import shutil
        shutil.rmtree(profile["local_dir"])
        engine._backup_local()  # не должно бросать исключение

    def test_overwrites_old_backup(self, engine, profile):
        engine._backup_local()
        # После первого бэкапа local_dir пуст (rename), пересоздадим контент
        Path(profile["local_dir"]).mkdir(exist_ok=True)
        (Path(profile["local_dir"]) / "x.sav").write_text("v2")
        engine._backup_local()
        assert self._backup_dir(profile["local_dir"]).exists()


# ---------------------------------------------------------------------------
# _update_versions_list — удаление старых версий
# ---------------------------------------------------------------------------

class TestUpdateVersionsList:
    def test_old_versions_are_deleted(self, engine, mock_dav):
        """Когда версий больше лимита — старые должны быть удалены"""
        existing = [
            {"timestamp": 1000 - i, "datetime": "x", "size": 100, "files_count": 1}
            for i in range(4)
        ]
        mock_dav.download_json.return_value = existing

        new_ver = {"timestamp": 2000, "datetime": "x", "size": 100, "files_count": 1}
        engine._update_versions_list(new_ver, keep_versions=3)

        # Должен вызвать delete для 2 старых версий (4 + 1 новая = 5, лимит 3)
        assert mock_dav.delete.call_count == 2

    def test_no_delete_when_within_limit(self, engine, mock_dav):
        mock_dav.download_json.return_value = []
        new_ver = {"timestamp": 2000, "datetime": "x", "size": 100, "files_count": 1}
        engine._update_versions_list(new_ver, keep_versions=5)
        mock_dav.delete.assert_not_called()

    def test_versions_list_trimmed_to_limit(self, engine, mock_dav):
        existing = [
            {"timestamp": 1000 - i, "datetime": "x", "size": 100, "files_count": 1}
            for i in range(9)
        ]
        mock_dav.download_json.return_value = existing
        new_ver = {"timestamp": 9999, "datetime": "x", "size": 100, "files_count": 1}
        engine._update_versions_list(new_ver, keep_versions=5)

        # upload_json вызывается с обрезанным списком
        uploaded_data = mock_dav.upload_json.call_args[0][0]
        assert len(uploaded_data) == 5


# ---------------------------------------------------------------------------
# get_versions_history
# ---------------------------------------------------------------------------

class TestGetVersionsHistory:
    def test_returns_list_from_cloud(self, engine, mock_dav):
        versions = [{"timestamp": 1, "datetime": "x", "size": 1, "files_count": 1}]
        mock_dav.download_json.return_value = versions
        result = engine.get_versions_history()
        assert result == versions

    def test_returns_empty_list_on_error(self, engine, mock_dav):
        mock_dav.download_json.side_effect = Exception("Network error")
        result = engine.get_versions_history()
        assert result == []


# ---------------------------------------------------------------------------
# archive_and_upload
# ---------------------------------------------------------------------------

class TestArchiveAndUpload:
    def test_creates_zip_and_calls_upload(self, engine, mock_dav, profile, tmp_path):
        engine.archive_and_upload(keep_versions=3)

        # upload должен быть вызван минимум 2 раза: текущая версия + история
        assert mock_dav.upload.call_count >= 2

    def test_temp_zip_cleaned_up(self, engine, profile, tmp_path):
        engine.archive_and_upload()

        zip_path = tmp_path / f"{profile['id']}_up.zip"
        assert not zip_path.exists(), "Временный ZIP не удалён после загрузки"

    def test_emits_error_on_upload_failure(self, engine, mock_dav):
        mock_dav.upload.side_effect = Exception("Network down")

        errors = []
        engine.error_occurred.connect(errors.append)
        engine.archive_and_upload()

        assert len(errors) == 1
        assert "Ошибка" in errors[0]


# ---------------------------------------------------------------------------
# download_and_extract
# ---------------------------------------------------------------------------

class TestDownloadAndExtract:
    def test_extracts_files_to_local_dir(self, engine, mock_dav, profile, tmp_path):
        zip_path = tmp_path / f"{profile['id']}_down.zip"

        def fake_download(remote, local, **kw):
            with zipfile.ZipFile(local, 'w') as z:
                z.writestr("restored.sav", "restored data")
            return True

        mock_dav.download.side_effect = fake_download
        engine.download_and_extract()

        restored = Path(profile["local_dir"]) / "restored.sav"
        assert restored.exists()

    def test_emits_error_when_not_found(self, engine, mock_dav):
        mock_dav.download.return_value = False

        errors = []
        engine.error_occurred.connect(errors.append)
        engine.download_and_extract()

        assert len(errors) == 1

    def test_temp_zip_cleaned_up_on_success(self, engine, mock_dav, profile, tmp_path):
        def fake_download(remote, local, **kw):
            with zipfile.ZipFile(local, 'w') as z:
                z.writestr("f.sav", "x")
            return True

        mock_dav.download.side_effect = fake_download
        engine.download_and_extract()

        zip_path = tmp_path / f"{profile['id']}_down.zip"
        assert not zip_path.exists()

    def test_temp_zip_cleaned_up_on_bad_zip(self, engine, mock_dav, profile, tmp_path):
        def fake_download(remote, local, **kw):
            Path(local).write_bytes(b"not a zip")
            return True

        mock_dav.download.side_effect = fake_download
        engine.download_and_extract()

        zip_path = tmp_path / f"{profile['id']}_down.zip"
        assert not zip_path.exists()
