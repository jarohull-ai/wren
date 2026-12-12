import asyncio
import pytest
from tools.memory_indexer import MemoryIndexer, MemorySlot, DocumentMetadata


class MockSlotsManager:
    def __init__(self, fail_on_get=False):
        self.slots = {"slot-1": MemorySlot("slot-1")}
        self.fail_on_get = fail_on_get

    async def get_slot(self, slot_id: str):
        if self.fail_on_get:
            raise RuntimeError("Backend corrupted/disconnected")
        return self.slots.get(slot_id)


def base_metadata(doc_id="doc-edge-1"):
    return {
        "doc_id": doc_id,
        "source": "edge_test.txt",
        "ingestion_timestamp": "2026-12-12T15:30:00Z",
        "content_summary": "edge case test document",
    }


@pytest.mark.asyncio
async def test_empty_document_batches():
    """Test handling of empty document batches / empty inputs."""
    slots = MockSlotsManager()
    indexer = MemoryIndexer(slots)

    # Empty metadata fields or empty batch simulation via process_single_document
    # If similarity_scores is empty, max() raises ValueError or defaults to (None, -1.0)
    res = await indexer._process_single_document(
        doc_id="",
        document_data={},
        similarity_scores={},
        metadata=DocumentMetadata(doc_id="doc-empty", source="src", ingestion_timestamp="2026-12-12T15:30:00Z", content_summary="sum")
    )
    # With empty similarity scores, best_id is None, threshold not met / failed
    assert res["status"] in ("failed", "error")


@pytest.mark.asyncio
async def test_extremely_large_files():
    """Test indexing with extremely large document data payloads."""
    slots = MockSlotsManager()
    indexer = MemoryIndexer(slots, queue_size=5)

    # Create an extremely large document data payload (e.g., 5MB string / large dict)
    large_text = "A" * (5 * 1024 * 1024)
    large_doc_data = {"payload": large_text, "nested": {str(i): i for i in range(10000)}}

    meta = DocumentMetadata(
        doc_id="doc-large",
        source="bigfile.bin",
        ingestion_timestamp="2026-12-12T15:30:00Z",
        content_summary="extremely large file payload"
    )

    worker_task = asyncio.create_task(indexer.worker())
    try:
        res = await indexer.index_document("doc-large", large_doc_data, base_metadata("doc-large"), {"slot-1": 0.95})
        assert res["status"] == "queued"

        await asyncio.wait_for(indexer.queue.join(), timeout=10.0)
        slot = await indexer.get_slot_by_id("slot-1")
        assert len(slot.document_references) == 1
        assert slot.document_references[0]["doc_id"] == "doc-large"
        assert len(slot.document_references[0]["data"]["payload"]) == 5 * 1024 * 1024
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass


@pytest.mark.asyncio
async def test_concurrent_indexing_attempts():
    """Test concurrent ingestion and indexing attempts under heavy load."""
    slots = MockSlotsManager()
    indexer = MemoryIndexer(slots, queue_size=100)

    worker_task = asyncio.create_task(indexer.worker())
    try:
        num_docs = 50
        tasks = [
            indexer.index_document(
                f"doc-conc-{i}",
                {"index": i},
                base_metadata(f"doc-conc-{i}"),
                {"slot-1": 0.9}
            )
            for i in range(num_docs)
        ]
        results = await asyncio.gather(*tasks)
        for r in results:
            assert r["status"] == "queued"

        await asyncio.wait_for(indexer.queue.join(), timeout=10.0)
        slot = await indexer.get_slot_by_id("slot-1")
        assert len(slot.document_references) == num_docs
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass


@pytest.mark.asyncio
async def test_corruption_recovery():
    """Test recovery from backend corruption, exceptions, and malformed inputs."""
    slots = MockSlotsManager(fail_on_get=True)
    indexer = MemoryIndexer(slots, queue_size=10)

    worker_task = asyncio.create_task(indexer.worker())
    try:
        # Enqueue a document when backend is failing/corrupted
        res = await indexer.index_document(
            "doc-corrupt",
            {"data": "test"},
            base_metadata("doc-corrupt"),
            {"slot-1": 0.95}
        )
        assert res["status"] == "queued"

        # Worker should catch exception from corrupted backend without crashing worker loop
        await asyncio.wait_for(indexer.queue.join(), timeout=5.0)
        assert not worker_task.done()

        # Now fix backend (recovery) and test subsequent document processing succeeds
        slots.fail_on_get = False
        res2 = await indexer.index_document(
            "doc-recovered",
            {"data": "recovered"},
            base_metadata("doc-recovered"),
            {"slot-1": 0.95}
        )
        assert res2["status"] == "queued"

        await asyncio.wait_for(indexer.queue.join(), timeout=5.0)
        slot = await indexer.get_slot_by_id("slot-1")
        doc_ids = [ref["doc_id"] for ref in slot.document_references]
        assert "doc-recovered" in doc_ids
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass
