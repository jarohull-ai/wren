import asyncio
import contextlib
import logging

from tools.memory_indexer import MemoryIndexer, MemorySlot


class Slots:
    def __init__(self):
        self.slots = {"slot-a": MemorySlot("slot-a")}

    async def get_slot(self, slot_id):
        return self.slots.get(slot_id)


def metadata(doc_id="doc-1"):
    return {
        "doc_id": doc_id,
        "source": "test.txt",
        "ingestion_timestamp": "2026-12-10T00:00:00Z",
        "content_summary": "test document",
    }


def test_async_indexing_queues_and_worker_processes_document():
    async def scenario():
        slots = Slots()
        indexer = MemoryIndexer(slots)
        worker = asyncio.create_task(indexer.worker())
        queued = await indexer.index_document("doc-1", {"text": "hello"}, metadata(), {"slot-a": 0.9})
        await indexer.queue.join()
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass
        assert queued["status"] == "queued"
        assert slots.slots["slot-a"].document_references[0]["doc_id"] == "doc-1"

    asyncio.run(scenario())


def test_invalid_metadata_is_rejected_without_queueing():
    async def scenario():
        indexer = MemoryIndexer(Slots())
        result = await indexer.index_document("bad", {}, {"doc_id": "bad"}, {"slot-a": 0.9})
        assert result["status"] == "validation_failed"
        assert indexer.queue.empty()

    asyncio.run(scenario())


def test_worker_continues_after_indexing_exception():
    class BrokenSlots:
        async def get_slot(self, _slot_id):
            raise RuntimeError("broken slot backend")

    async def scenario():
        indexer = MemoryIndexer(BrokenSlots())
        result = await indexer._process_single_document("doc-1", {}, {"slot-a": 0.9}, metadata())
        assert result["status"] == "error"

    asyncio.run(scenario())


def test_threshold_below_threshold_is_rejected():
    async def scenario():
        slots = Slots()
        indexer = MemoryIndexer(slots)
        result = await indexer._process_single_document(
            "doc-1",
            {"text": "hello"},
            {"slot-a": 0.5},
            metadata(),
        )
        assert result["status"] == "failed"
        assert result["reason"] == "threshold_not_met"
        assert slots.slots["slot-a"].document_references == []

    asyncio.run(scenario())



def test_malformed_document_data_returns_failure_and_logs_doc_id(caplog):
    slots = Slots()
    indexer = MemoryIndexer(slots)

    async def scenario():
        return await indexer._process_single_document(
            "doc-bad",
            "not-a-dict",
            metadata("doc-bad"),
            {"slot-a": 0.9},
        )

    with caplog.at_level(logging.WARNING, logger="tools.memory_indexer"):
        result = asyncio.run(scenario())

    assert result["status"] == "validation_failed"
    assert result["doc_id"] == "doc-bad"
    assert "dict" in result["reason"] and "str" in result["reason"]
    assert "doc-bad" in caplog.text
    assert slots.slots["slot-a"].document_references == []


def test_worker_processes_valid_document_after_malformed_one():
    async def scenario():
        slots = Slots()
        indexer = MemoryIndexer(slots)
        worker = asyncio.create_task(indexer.worker())
        try:
            bad = await indexer.index_document(
                "doc-bad",
                ["not", "a", "dict"],
                metadata("doc-bad"),
                {"slot-a": 0.9},
            )
            good = await indexer.index_document(
                "doc-good",
                {"text": "hello"},
                metadata("doc-good"),
                {"slot-a": 0.9},
            )
            assert bad["status"] == "queued"
            assert good["status"] == "queued"
            await asyncio.wait_for(indexer.queue.join(), timeout=5)
            assert [ref["doc_id"] for ref in slots.slots["slot-a"].document_references] == ["doc-good"]
        finally:
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker

    asyncio.run(scenario())


def test_worker_remains_alive_after_malformed_item():
    async def scenario():
        slots = Slots()
        indexer = MemoryIndexer(slots)
        worker = asyncio.create_task(indexer.worker())
        try:
            await indexer.index_document(
                "doc-bad",
                "not-a-dict",
                metadata("doc-bad"),
                {"slot-a": 0.9},
            )
            await asyncio.wait_for(indexer.queue.join(), timeout=5)
            assert not worker.done()
            assert indexer.queue.empty()
            assert slots.slots["slot-a"].document_references == []

            await indexer.index_document(
                "doc-good",
                {"text": "hello"},
                metadata("doc-good"),
                {"slot-a": 0.9},
            )
            await asyncio.wait_for(indexer.queue.join(), timeout=5)
            assert [ref["doc_id"] for ref in slots.slots["slot-a"].document_references] == ["doc-good"]
        finally:
            worker.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await worker

    asyncio.run(scenario())
