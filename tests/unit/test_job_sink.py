from app.infrastructure.jobs.store import InMemoryJobStore
from app.services.job_sink import JobStoreSink


async def test_sink_writes_progress_phase_stream_and_result():
    store = InMemoryJobStore(ttl_seconds=60)
    sink = JobStoreSink(store, "job-1", flush_seconds=0)
    await sink.start()
    assert (await store.load("job-1")).phase == "thinking"
    await sink.progress("Looking at visits")
    await sink.progress("Looking at visits")  # repeats are not stored twice
    await sink.set_phase("streaming")
    await sink.stream("Two visits")
    await sink.finish({"analysis": "Two visits were completed."})
    state = await store.load("job-1")
    assert state.progress == ["Looking at visits"]
    assert state.status == "done" and state.phase == "done" and state.analysis_so_far == "Two visits"
    assert state.result == {"analysis": "Two visits were completed."}


async def test_sink_throttles_stream_writes():
    store = InMemoryJobStore(ttl_seconds=60)
    sink = JobStoreSink(store, "job-2", flush_seconds=60)
    await sink.start()
    await sink.stream("partial")
    assert (await store.load("job-2")).analysis_so_far == ""  # held back until the next flush
    await sink.fail("Something went wrong.")
    state = await store.load("job-2")
    assert state.status == "error" and state.analysis_so_far == "partial"


async def test_sink_turns_the_streamed_answer_into_blocks():
    store = InMemoryJobStore(ttl_seconds=60)
    sink = JobStoreSink(store, "job-3", flush_seconds=0)
    await sink.start()
    await sink.stream_source("<text>Two visits.</text>\n<list>\n- one")
    await sink.stream("Two visits. one")
    state = await store.load("job-3")
    assert [b["type"] for b in state.blocks_so_far] == ["text", "list"]
    assert state.blocks_so_far[1]["items"] == ["one"]
