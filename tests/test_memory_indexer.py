import asyncio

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
