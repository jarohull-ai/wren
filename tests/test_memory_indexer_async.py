import asyncio
import unittest
from unittest.mock import MagicMock

from tools.memory_indexer import MemoryIndexer, MemorySlot


class DummySlotsManager:
    def __init__(self):
        self.slots = {"slot-a": MemorySlot("slot-a")}

    async def get_slot(self, slot_id):
        return self.slots.get(slot_id)


class TestMemoryIndexerAsync(unittest.IsolatedAsyncioTestCase):
    """Unit tests for the asynchronous indexing path in MemoryIndexer using the real implementation."""

    async def asyncSetUp(self):
        """Set up a fresh MemoryIndexer instance before each test with a dummy slots manager."""
        self.slots_manager = DummySlotsManager()
        self.indexer = MemoryIndexer(self.slots_manager)

    def _get_metadata(self, doc_id="doc-1"):
        return {
            "doc_id": doc_id,
            "source": "test.txt",
            "ingestion_timestamp": "2026-12-10T00:00:00Z",
            "content_summary": "test document",
        }

    async def test_async_indexing_success(self):
        """Verify that index_document successfully queues a valid document and worker processes it."""
        worker = asyncio.create_task(self.indexer.worker())
        try:
            result = await self.indexer.index_document(
                "doc-1",
                {"text": "hello"},
                self._get_metadata("doc-1"),
                {"slot-a": 0.9}
            )
            self.assertEqual(result["status"], "queued")
            self.assertEqual(result["doc_id"], "doc-1")

            await asyncio.wait_for(self.indexer.queue.join(), timeout=5)
            self.assertEqual(len(self.slots_manager.slots["slot-a"].document_references), 1)
            self.assertEqual(self.slots_manager.slots["slot-a"].document_references[0]["doc_id"], "doc-1")
        finally:
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

    async def test_async_indexing_validation_failure(self):
        """Verify graceful handling of metadata validation failures without queueing."""
        result = await self.indexer.index_document(
            "doc-bad",
            {"text": "hello"},
            {"doc_id": "doc-bad"},  # missing required fields
            {"slot-a": 0.9}
        )
        self.assertEqual(result["status"], "validation_failed")
        self.assertTrue(self.indexer.queue.empty())


if __name__ == '__main__':
    unittest.main()
