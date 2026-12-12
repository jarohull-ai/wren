"""Benchmark ingestii na PRAWDZIwym MemoryIndexer (tools.memory_indexer).

Poprzednia wersja definiowała lokalną atrapę klasy MemoryIndexer i mierzyła
jej kolejkę — liczby były bez znaczenia. Ta wersja używa prawdziwej
implementacji (walidacja metadanych, kolejka, worker, sloty); jedynym
podwójnikiem jest manager slotów przechowujący MemorySlot w pamięci.

Uruchomienie: .venv/bin/python tools/ingestion_benchmark.py [liczba_dokumentow]
Mierzy wyłącznie narzut kolejki+walidacji+zapisu do slotów w procesie
(bez dysku, embeddingów i sieci), więc wyniki nie są miarą ingestii E2E.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools.memory_indexer import MemoryIndexer, MemorySlot  # noqa: E402


class Slots:
    """Podwójnik managera slotów: przechowuje prawdziwe MemorySlot."""

    def __init__(self):
        self.slots = {"slot-a": MemorySlot("slot-a")}

    async def get_slot(self, slot_id):
        return self.slots.get(slot_id)


def _metadata(doc_id: str) -> dict:
    return {"doc_id": doc_id, "source": "benchmark",
            "ingestion_timestamp": "2026-12-12T00:00:00Z",
            "content_summary": "benchmark document"}


async def benchmark_ingestion(indexer: MemoryIndexer, slots: Slots, num_items: int) -> float:
    """Enqueue num_items documents into the real indexer (worker must run)."""
    start = time.perf_counter()
    for i in range(num_items):
        res = await indexer.index_document(
            f"item-{i}", {"text": f"document {i}"}, _metadata(f"item-{i}"), {"slot-a": 0.9})
        assert res["status"] == "queued", res
    await indexer.queue.join()
    elapsed = time.perf_counter() - start
    stored = len(slots.slots["slot-a"].document_references)
    assert stored == num_items, f"stored {stored} != enqueued {num_items}"
    throughput = num_items / elapsed if elapsed else 0.0
    print(f"Items: {num_items}\nElapsed: {elapsed:.3f}s\n"
          f"Throughput: {throughput:.2f} documents/s\nStored references: {stored}")
    return throughput


async def targeted_check(indexer: MemoryIndexer, slots: Slots) -> bool:
    res = await indexer.index_document(
        "target-1", {"text": "hello"}, _metadata("target-1"), {"slot-a": 0.9})
    assert res["status"] == "queued", res
    await indexer.queue.join()
    ok = any(ref["doc_id"] == "target-1" for ref in slots.slots["slot-a"].document_references)
    print(f"Targeted check: {'PASSED' if ok else 'FAILED'}")
    return ok


async def main(num_items: int = 200) -> int:
    slots = Slots()
    indexer = MemoryIndexer(slots)
    worker = asyncio.create_task(indexer.worker())
    try:
        throughput = await benchmark_ingestion(indexer, slots, num_items)
        ok = await targeted_check(indexer, slots)
        print(f"Summary: throughput={throughput:.2f} docs/s (in-memory queue only), "
              f"targeted={'SUCCESS' if ok else 'FAILURE'}")
        return 0 if ok else 1
    finally:
        worker.cancel()
        try:
            await worker
        except asyncio.CancelledError:
            pass


if __name__ == "__main__":
    _n = int(sys.argv[1]) if len(sys.argv) > 1 else 200
    raise SystemExit(asyncio.run(main(_n)))
