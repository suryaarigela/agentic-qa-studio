"""Phase 5: runs survive a backend restart."""
import asyncio

from app.core.events import EventBus, Tracer
from app.core.store import Store


def test_unfinished_runs_and_event_sequence_continue_after_restart(tmp_path):
    async def scenario():
        db = tmp_path / "qa.db"
        store = Store(db)
        await store.open()
        await store.create_run("run-a", "http://127.0.0.1:8090/", "exploratory", "")
        await store.create_run("run-b", "http://127.0.0.1:8090/", "exploratory", "")
        await store.update_run("run-a", status="running")
        await store.update_run("run-b", status="completed")
        t = Tracer(EventBus(store), "run-a")
        await t.start("request", "User Request")
        await t.run_status("running")
        await store.close()

        store = Store(db)  # "restart": a new process opens the same database
        await store.open()
        assert [r["id"] for r in await store.unfinished_runs()] == ["run-a"]   # not marked interrupted
        await store.mark_resumed("run-a")
        assert (await store.unfinished_runs())[0]["resumes"] == 1
        bus = EventBus(store)                 # fresh in-memory sequence counter
        ev = await bus.emit("run-a", "run", {"status": "running"})
        assert ev["seq"] == 3                 # continues after the 2 stored events, no key clash
        assert [e["seq"] for e in await store.get_events("run-a")] == [1, 2, 3]
        await store.close()

    asyncio.run(scenario())
