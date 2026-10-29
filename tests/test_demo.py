import pytest

from app.database import Database
from app.services import Store
from examples.seed import seed


def test_demo_is_separate_and_never_overwritten(tmp_path):
    path = tmp_path / "demo.sqlite3"
    seed(path)
    store = Store(Database(path))
    assert len(store.experiences()) == 3
    assert len(store.workspaces()) == 3
    assert sum(w["stale_count"] > 0 for w in store.workspaces()) == 2
    assert sum(w["status"] == "submitted" for w in store.workspaces()) == 1
    before = path.read_bytes()
    with pytest.raises(FileExistsError):
        seed(path)
    assert path.read_bytes() == before
