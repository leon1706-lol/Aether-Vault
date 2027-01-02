"""`av_sdk.driver_repo`: which repository a Driver command names."""
import pytest

from av_sdk import driver_repo, storage


@pytest.mark.parametrize("opener", [driver_repo.remote_spec, driver_repo.open_spec])
def test_a_remote_address_outside_a_repository_is_refused(opener, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("av_engine.repo.find_repo_root", lambda: None)
    with pytest.raises(storage.StorageError) as refused:
        opener("remote://project")
    assert refused.value.reason == "no_repository"
