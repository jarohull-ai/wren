"""Small, testable asynchronous memory indexing pipeline."""

from __future__ import annotations

import asyncio
import inspect
import logging
from dataclasses import dataclass, field
from typing import Any

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class DocumentMetadata:
    doc_id: str
    source: str
    ingestion_timestamp: str
    content_summary: str

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "DocumentMetadata":
        required = ("doc_id", "source", "ingestion_timestamp", "content_summary")
        missing = [key for key in required if not isinstance(raw.get(key), str) or not raw[key].strip()]
        if missing:
            raise ValueError("missing or empty metadata fields: " + ", ".join(missing))
        return cls(**{key: raw[key] for key in required})


@dataclass
class MemorySlot:
    slot_id: str
    metadata: Any = field(default_factory=dict)
    similarity_score: float = 0.0
    document_references: list[dict[str, Any]] = field(default_factory=list)

    def add_document(self, doc_id: str, document_data: dict[str, Any]) -> None:
        self.document_references.append({"doc_id": doc_id, "data": document_data})


async def _maybe_await(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def _document_data_reason(document_data: Any) -> str | None:
    """Return a parse/validation reason for malformed document_data, else None."""
    if not isinstance(document_data, dict):
        return "document_data must be a dict, got %s" % type(document_data).__name__
    return None


class MemoryIndexer:
    """Validate, queue, and asynchronously index documents into memory slots."""

    def __init__(self, slots_manager: Any, similarity_threshold: float = 0.75, queue_size: int = 10):
        self.slots_manager = slots_manager
        self.similarity_threshold = similarity_threshold
        self.queue: asyncio.Queue[tuple[str, dict[str, Any], dict[str, float], DocumentMetadata]] = asyncio.Queue(
            maxsize=queue_size
        )

    async def index_document(
        self,
        doc_id: str,
        document_data: dict[str, Any],
        metadata: dict[str, Any],
        similarity_scores: dict[str, float],
    ) -> dict[str, Any]:
        """Validate metadata and enqueue one document without swallowing queue errors."""
        try:
            validated = DocumentMetadata.from_dict(metadata)
        except (TypeError, ValueError) as exc:
            log.warning("Document %s metadata validation failed: %s", doc_id, exc)
            return {"status": "validation_failed", "doc_id": doc_id, "error": str(exc)}
        try:
            await self.queue.put((doc_id, document_data, similarity_scores, validated))
            return {"status": "queued", "doc_id": doc_id}
        except Exception:
            log.exception("Unable to queue document %s", doc_id)
            return {"status": "error", "doc_id": doc_id, "error": "queue_failed"}

    async def _process_single_document(
        self,
        doc_id: str,
        document_data: dict[str, Any],
        similarity_scores: dict[str, float],
        metadata: DocumentMetadata,
    ) -> dict[str, Any]:
        del metadata
        reason = _document_data_reason(document_data)
        if reason is not None:
            log.warning("Document %s document_data validation failed: %s", doc_id, reason)
            return {"status": "validation_failed", "doc_id": doc_id, "reason": reason, "error": reason}
        try:
            best_id, best_score = max(similarity_scores.items(), key=lambda item: item[1], default=(None, -1.0))
            if best_id is None or best_score < self.similarity_threshold:
                return {"status": "failed", "doc_id": doc_id, "reason": "threshold_not_met"}
            slot = await _maybe_await(self.slots_manager.get_slot(best_id))
            if slot is None:
                return {"status": "failed", "doc_id": doc_id, "reason": "slot_not_found"}
            slot.add_document(doc_id, document_data)
            return {"status": "success", "doc_id": doc_id, "slot_id": best_id}
        except Exception as exc:
            log.exception("Indexing failed for document %s", doc_id)
            return {"status": "error", "doc_id": doc_id, "error": str(exc)}

    async def worker(self) -> None:
        """Process queued documents until cancelled; one bad item never kills the worker."""
        while True:
            item = await self.queue.get()
            try:
                await self._process_single_document(*item)
            except asyncio.CancelledError:
                raise
            except Exception:
                log.exception("Unexpected worker failure")
            finally:
                self.queue.task_done()

    async def get_slot_by_id(self, slot_id: str) -> Any:
        try:
            return await _maybe_await(self.slots_manager.get_slot(slot_id))
        except Exception:
            log.exception("Slot lookup failed for %s", slot_id)
            return None
