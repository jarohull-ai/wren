import pytest
import asyncio
from typing import Any
from tools.memory_indexer import MemoryIndexer, MemorySlot, DocumentMetadata

@pytest.mark.asyncio
async def test_memory_indexer_async_threshold_behavior():
    """
    Tests the async behavior of MemoryIndexer around the similarity threshold under load,
    verifying that documents below the threshold are rejected/ignored by the processor,
    while those above or equal to the threshold successfully target their respective slots.
    """
    TEST_SIMILARITY_THRESHOLD = 0.75
    
    class MockSlotsManager:
        def __init__(self):
            self.slots = {
                "slot_below": MemorySlot(slot_id="slot_below"),
                "slot_above": MemorySlot(slot_id="slot_above"),
                "slot_exact": MemorySlot(slot_id="slot_exact"),
            }
        
        async def get_slot(self, slot_id: str) -> MemorySlot | None:
            return self.slots.get(slot_id)

    slots_manager = MockSlotsManager()
    indexer = MemoryIndexer(slots_manager=slots_manager, similarity_threshold=TEST_SIMILARITY_THRESHOLD)

    # --- Scenario 1: Score below threshold (0.70 < 0.75) ---
    meta_below = DocumentMetadata(
        doc_id="doc_below",
        source="test",
        ingestion_timestamp="2026-12-10T00:00:00Z",
        content_summary="small_text"
    )
    
    res_below = await indexer._process_single_document(
        doc_id="doc_below",
        document_data={"text": "small data below threshold"},
        similarity_scores={"slot_below": 0.70},
        metadata=meta_below
    )
    assert res_below["status"] == "failed"
    assert res_below["reason"] == "threshold_not_met"
    assert len(slots_manager.slots["slot_below"].document_references) == 0

    # --- Scenario 2: Score above threshold (0.95 >= 0.75) ---
    meta_above = DocumentMetadata(
        doc_id="doc_above",
        source="test",
        ingestion_timestamp="2026-12-10T00:01:00Z",
        content_summary="large_text"
    )
    res_above = await indexer._process_single_document(
        doc_id="doc_above",
        document_data={"text": "large data above threshold"},
        similarity_scores={"slot_above": 0.95},
        metadata=meta_above
    )
    assert res_above["status"] == "success"
    assert res_above["slot_id"] == "slot_above"
    assert len(slots_manager.slots["slot_above"].document_references) == 1
    assert slots_manager.slots["slot_above"].document_references[0]["doc_id"] == "doc_above"

    # --- Scenario 3: Score exactly on threshold (0.75 >= 0.75) ---
    meta_exact = DocumentMetadata(
        doc_id="doc_exact",
        source="test",
        ingestion_timestamp="2026-12-10T00:02:00Z",
        content_summary="exact_text"
    )
    res_exact = await indexer._process_single_document(
        doc_id="doc_exact",
        document_data={"text": "exact threshold data"},
        similarity_scores={"slot_exact": 0.75},
        metadata=meta_exact
    )
    assert res_exact["status"] == "success"
    assert res_exact["slot_id"] == "slot_exact"
    assert len(slots_manager.slots["slot_exact"].document_references) == 1

    # --- Scenario 4: Edge case (Invalid Metadata validation failure via index_document) ---
    invalid_metadata = {"doc_id": "doc_bad", "source": "", "ingestion_timestamp": "now", "content_summary": ""}
    result = await indexer.index_document(
        doc_id="doc_bad",
        document_data={"text": "junk"},
        metadata=invalid_metadata,
        similarity_scores={"slot_above": 0.9}
    )
    assert result["status"] == "validation_failed"

    # --- Scenario 5: End-to-end Queue and Worker test ---
    meta_queue = DocumentMetadata(
        doc_id="doc_queue",
        source="test",
        ingestion_timestamp="2026-12-10T00:03:00Z",
        content_summary="queue_text"
    )
    
    # Put item directly in queue
    await indexer.queue.put(("doc_queue", {"text": "queued content"}, {"slot_above": 0.88}, meta_queue))
    
    # Process the item using worker logic for one iteration
    queue_item = await indexer.queue.get()
    worker_res = await indexer._process_single_document(*queue_item)
    indexer.queue.task_done()
    
    assert worker_res["status"] == "success"
    assert worker_res["slot_id"] == "slot_above"
    assert len(slots_manager.slots["slot_above"].document_references) == 2
