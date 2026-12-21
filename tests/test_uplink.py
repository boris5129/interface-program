from src.models import ParsedMessage, Result
from src.store.store import Store
from src.uplink import Dispatcher, NullUplink


class Fake:
    def __init__(self, ok=True): self.ok, self.calls = ok, []
    def send(self, rs): self.calls += rs; return self.ok


def make(tmp_path):
    s = Store(tmp_path, tmp_path / "t.db")
    mid = s.save_raw("d", b"x")
    s.save_parsed(mid, "d", ParsedMessage(results=[Result("S1", "GLU", "1", result_at="t"), Result("S1", "HGB", "2", result_at="t")]))
    return s


def test_auto_sends_all(tmp_path):
    s, f = make(tmp_path), Fake()
    assert Dispatcher(s, f).run_once() == {"sent": 2, "failed": 0}
    assert Dispatcher(s, f).run_once() == {"sent": 0, "failed": 0}


def test_manual_only_selected(tmp_path):
    s, f = make(tmp_path), Fake()
    d = Dispatcher(s, f, mode="manual")
    assert d.run_once() == {"sent": 0, "failed": 0}
    first = s.pending_results()[0][0]
    assert d.run_once([first])["sent"] == 1 and len(f.calls) == 1


def test_failure_retries_then_stops(tmp_path):
    s = make(tmp_path)
    d = Dispatcher(s, NullUplink(), max_attempts=2)
    d.run_once(); d.run_once()
    assert d.run_once() == {"sent": 0, "failed": 0}
    assert s.db.execute("SELECT COUNT(*) FROM result WHERE upload_status='failed'").fetchone()[0] == 2
