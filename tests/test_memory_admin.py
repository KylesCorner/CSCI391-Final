"""User-scoped deletion, rollback, recall, and CLI wiring; no live network."""
from contextlib import closing, contextmanager
import importlib.util
import io
import json
from pathlib import Path
import sqlite3
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src/code"))
from cli import build_parser
from memory_admin import (MemoryAdminError, MemoryReport, configured_user,
                          forget_memory, inspect_memory, run_admin)


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "memory.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript("""
            CREATE TABLE entries(id INTEGER PRIMARY KEY, user_id TEXT, kind TEXT, source TEXT, text TEXT);
            CREATE TABLE preferences(user_id TEXT, key TEXT, value TEXT, PRIMARY KEY(user_id,key));
            CREATE TABLE creations(user_id TEXT, title TEXT, mbid TEXT, PRIMARY KEY(user_id,title));
            CREATE TABLE episodes_v1(id TEXT PRIMARY KEY, user_id TEXT NOT NULL, goal TEXT NOT NULL,
                summary TEXT NOT NULL, outcome TEXT NOT NULL, quality TEXT NOT NULL,
                quality_flag TEXT NOT NULL, embedding_model TEXT NOT NULL, vector TEXT NOT NULL,
                created REAL NOT NULL, updated REAL NOT NULL, seen_count INTEGER NOT NULL, trace_ids TEXT NOT NULL);
            CREATE TABLE shared_knowledge(id INTEGER PRIMARY KEY, text TEXT);
            INSERT INTO shared_knowledge VALUES(1,'public documentation');
        """)
        for user in ("alice", "bob", "Alice"):
            db.execute("INSERT INTO preferences VALUES(?,?,?)", (user,"genre","swing"))
            db.executemany("INSERT INTO entries(user_id,kind,source,text) VALUES(?,?,?,?)",
                           [(user, "session", "old", "private goal"), (user,"knowledge","old","private note")])
            db.executemany("INSERT INTO creations VALUES(?,?,?)", [(user,"completed","abc"),(user,"uncertain",None)])
            for flag in ("good", "verify_before_using"):
                db.execute("INSERT INTO episodes_v1 VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (user+flag,user,"private goal","{}","answered","{}",flag,"fixture","[1,0]",1,1,1,"[]"))
    return path


def dump(path):
    with closing(sqlite3.connect(path)) as db:
        return list(db.iterdump())


def test_atomic_scoped_deletion(database):
    before = inspect_memory(database, "alice")
    assert before == MemoryReport(1,2,2,2)
    assert forget_memory(database, "alice", expected=before) == before
    assert inspect_memory(database,"alice") == MemoryReport(creations=2)
    assert inspect_memory(database,"bob") == before
    assert inspect_memory(database,"Alice") == before
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT text FROM shared_knowledge").fetchone() == ("public documentation",)
        assert db.execute("SELECT title,mbid FROM creations WHERE user_id='alice' ORDER BY title").fetchall() == [("completed","abc"),("uncertain",None)]
        assert db.execute("SELECT count(*) FROM episodes_v1 WHERE user_id='alice'").fetchone()[0] == 0


def test_idempotent(database):
    for _ in range(2):
        before = inspect_memory(database,"alice")
        forget_memory(database,"alice",expected=before)
    assert inspect_memory(database,"alice").total == 0


def test_no_creation_on_missing_path(tmp_path):
    path = tmp_path / "missing" / "db.sqlite3"
    assert inspect_memory(path,"alice") == MemoryReport()
    assert forget_memory(path,"alice",expected=MemoryReport()) == MemoryReport()
    assert not path.parent.exists()


def test_legacy_database_without_episodes(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE preferences(user_id TEXT,key TEXT,value TEXT)")
        db.execute("INSERT INTO preferences VALUES('alice','genre','jazz')")
    assert forget_memory(path,"alice",expected=inspect_memory(path,"alice")).total == 1
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT name FROM sqlite_schema WHERE type='table'").fetchall() == [("preferences",)]


@pytest.mark.parametrize("answer",["", "no", "y", "yes please"])
def test_cancel_no_mutation_or_session_reset(database, answer):
    before = dump(database)
    resets = []
    assert not run_admin(database,"alice",forget=True,confirm=lambda _:answer,
                         output=io.StringIO(),clear_session=lambda:resets.append(True))
    assert dump(database) == before and not resets


@pytest.mark.parametrize("exc",[EOFError,KeyboardInterrupt])
def test_interrupt_cancels(database,exc):
    def confirm(_): raise exc()
    before = dump(database)
    assert not run_admin(database,"alice",forget=True,confirm=confirm,output=io.StringIO())
    assert dump(database) == before


def test_counts_only_trace_and_post_commit_clear(database):
    events = []
    def reset(): assert inspect_memory(database,"alice").total == 0
    out = io.StringIO()
    assert run_admin(database,"alice",forget=True,confirm=lambda _:"yes",output=out,
                     json_output=True,clear_session=reset,
                     trace=SimpleNamespace(emit=lambda name,**kw:events.append((name,kw))))
    assert json.loads(out.getvalue()) == {"status":"deleted","operation":"forget","preferences":1,"entries":2,"episodes_v1":2,"creations":2,"memory_total":5}
    assert events == [("memory_forget",{"deleted_preferences":1,"deleted_entries":2,"deleted_episodes":2,"preserved_creations":2,"session_cleared":True})]


def test_inspection_does_not_confirm(database):
    before = dump(database)
    def unexpected(_): pytest.fail("inspection requested confirmation")
    assert run_admin(database,"alice",confirm=unexpected,output=io.StringIO())
    assert dump(database) == before


def test_identity_precedence_and_exact_scope(database):
    assert configured_user({"ENCORE_USER_ID":"alice","LISTENBRAINZ_USER":"bob"}) == "alice"
    assert configured_user({"LISTENBRAINZ_USER":"bob"}) == "bob"
    assert inspect_memory(database,"alice' OR 1=1 --").total == 0
    forget_memory(database,"alice' OR 1=1 --",expected=MemoryReport())
    assert inspect_memory(database,"alice").total == 5


@pytest.mark.parametrize("identity",[None,""," ","bad\x00id"])
def test_invalid_identity(database,identity):
    with pytest.raises(MemoryAdminError): inspect_memory(database,identity)


def test_changed_preview_aborts(database):
    before = inspect_memory(database,"alice")
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("INSERT INTO preferences VALUES('alice','new','new')")
    snapshot = dump(database)
    with pytest.raises(MemoryAdminError,match="changed after preview"):
        forget_memory(database,"alice",expected=before)
    assert dump(database) == snapshot


def test_unknown_user_store_fails_closed(database):
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TABLE checkpoints_v1(user_id TEXT, body TEXT)")
    with pytest.raises(MemoryAdminError,match="Unrecognized user-scoped"):
        inspect_memory(database,"alice")


def test_reject_trigger_before_delete(database):
    before = inspect_memory(database,"alice")
    with closing(sqlite3.connect(database)) as db, db:
        db.execute("CREATE TRIGGER dangerous AFTER DELETE ON entries BEGIN DELETE FROM preferences; END")
    snapshot = dump(database)
    with pytest.raises(MemoryAdminError,match="trigger"):
        forget_memory(database,"alice",expected=before)
    assert dump(database) == snapshot


def test_sqlite_error_rolls_back_all_tables(database,monkeypatch):
    import memory_admin as module
    before = inspect_memory(database,"alice")
    snapshot = dump(database)
    connect = module._connect
    def deny(path,mode):
        db = connect(path,mode)
        if mode == "rw":
            db.set_authorizer(lambda action, table, *rest: sqlite3.SQLITE_DENY
                              if action == sqlite3.SQLITE_DELETE and table == "episodes_v1" else sqlite3.SQLITE_OK)
        return db
    monkeypatch.setattr(module,"_connect",deny)
    with pytest.raises(MemoryAdminError): forget_memory(database,"alice",expected=before)
    assert dump(database) == snapshot


def test_partial_session_reset_is_fatal(database):
    def broken(): raise RuntimeError("reset failed")
    out = io.StringIO()
    with pytest.raises(SystemExit):
        run_admin(database,"alice",forget=True,confirm=lambda _:"yes",output=out,clear_session=broken)
    assert inspect_memory(database,"alice").total == 0
    assert "committed" in out.getvalue()


def test_cli_admin_flags():
    assert build_parser().parse_args(["--forget"]).forget
    assert build_parser().parse_args(["--memory"]).memory
    with pytest.raises(SystemExit): build_parser().parse_args(["--memory","--forget"])


def test_real_episodic_retrieval_after_delete(tmp_path):
    episodic = pytest.importorskip("episodic")
    class Embed:
        model = "fixture"
        def embed(self,text): return [1.,0.]
    path = tmp_path / "memory.sqlite3"
    good = {"consistent":True,"score":.95,"issues":[]}
    bad = {"consistent":False,"score":.1,"issues":["test"]}
    summary = {k:[] for k in episodic.SUMMARY_FIELDS}
    summary["preferences"] = ["I prefer swing"]
    a,b = (episodic.EpisodicStore(path,u,Embed()) for u in ("alice","bob"))
    a.add("I prefer swing",summary,"answered",good)
    a.add("I prefer swing",summary,"answered",bad)
    b.add("I prefer swing",summary,"answered",good)
    assert len(a.search("swing")) == 2
    forget_memory(path,"alice",expected=inspect_memory(path,"alice"))
    assert a.search("swing") == []
    assert len(b.search("swing")) == 1


@pytest.mark.skipif(importlib.util.find_spec("brainz") is None, reason="requires full checkout")
def test_standalone_cli_never_constructs_agent(database, monkeypatch,capsys):
    import agent
    import memory_admin
    monkeypatch.setattr(memory_admin,"DEFAULT_PATH",database)
    monkeypatch.setenv("ENCORE_USER_ID","alice")
    monkeypatch.setattr(agent,"EncoreAgent",lambda **kw:pytest.fail("agent constructed"))
    monkeypatch.setattr(agent,"Trace",lambda:SimpleNamespace(emit=lambda *a,**kw:None))
    monkeypatch.setattr(sys,"argv",["encore","--forget"])
    monkeypatch.setattr("builtins.input",lambda _:"yes")
    agent.main()
    assert inspect_memory(database,"alice").total == 0
    assert "Deleted 5" in capsys.readouterr().out


@pytest.mark.skipif(importlib.util.find_spec("brainz") is None, reason="requires full checkout")
def test_interactive_forget_clears_real_session(database,monkeypatch):
    import agent
    import runtime_modes
    from session_context import SessionContext
    instance = agent.EncoreAgent.__new__(agent.EncoreAgent)
    instance._history = [{"role":"user","content":"private goal"}]
    instance.session_context = SessionContext()
    old_context = instance.session_context
    instance.last_episodic_status = "good"
    instance.music = SimpleNamespace(memory_path=database,user_id="alice",verified_recordings={"old"})
    instance.trace = SimpleNamespace(emit=lambda *a,**kw:None)
    instance.ask = lambda *a,**kw: pytest.fail("admin command routed to model")
    @contextmanager
    def runtime(*a,**kw): yield instance
    monkeypatch.setattr(runtime_modes,"runtime_agent",runtime)
    monkeypatch.setenv("ENCORE_USER_ID","alice")
    monkeypatch.setattr(sys,"argv",["encore","--interactive","--local-only"])
    answers = iter(["/memory","/forget","yes","/exit"])
    monkeypatch.setattr("builtins.input",lambda _:next(answers))
    agent.main()
    assert instance._history == [] and instance.session_context is not old_context
    assert instance.last_episodic_status is None and not instance.music.verified_recordings
    assert inspect_memory(database,"alice").total == 0
