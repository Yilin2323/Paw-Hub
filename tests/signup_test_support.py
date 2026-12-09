"""Shared isolated app loading for registration/password unit tests."""
import hashlib
import importlib.util
import sqlite3
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]


def database_snapshot():
    return {
        str(path): (hashlib.sha256(path.read_bytes()).hexdigest(),
                    path.stat().st_size, path.stat().st_mtime_ns)
        for path in ROOT.glob('PawHub.db*') if path.is_file()
    }


def load_isolated_app(case):
    before = database_snapshot()

    def verify_unchanged():
        if database_snapshot() != before:
            raise AssertionError('Real database or sidecar changed during testing')

    case.addClassCleanup(verify_unchanged)
    temp = tempfile.TemporaryDirectory()
    case.addClassCleanup(temp.cleanup)
    database = (Path(temp.name) / 'signup_unit.db').resolve()
    if database == (ROOT / 'PawHub.db').resolve() or database.parent != Path(temp.name).resolve():
        raise RuntimeError('Unsafe test database path; refusing app import')
    connect = sqlite3.connect

    def isolated_connect(*args, **kwargs):
        # Never forward the caller's database path (including during import).
        kwargs.pop('database', None)
        conn = connect(str(database), **kwargs)
        actual = Path(conn.execute('PRAGMA database_list').fetchone()[2]).resolve()
        if actual != database:
            conn.close()
            raise RuntimeError('Unexpected SQLite database path')
        return conn

    with patch('sqlite3.connect', side_effect=isolated_connect):
        # A fresh module avoids relying on an earlier cached app import.
        spec = importlib.util.spec_from_file_location('app', ROOT / 'app.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    guard = patch('sqlite3.connect', side_effect=AssertionError('Unexpected database access in unit test'))
    guard.start()
    case.addClassCleanup(guard.stop)
    module.DATABASE = str(database)
    module.app.config.update(TESTING=True, SECRET_KEY='signup-unit-test-secret')
    verify_unchanged()
    return module
