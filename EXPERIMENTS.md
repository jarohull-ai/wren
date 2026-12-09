# Wren Architectural Design & Memory Consolidation Engine

## 1. Data Flow Pipeline
The Wren episodic memory engine implements an asynchronous, event-driven data flow pipeline that ingests conversation turns, distills raw dialogue into structured memory atoms, validates consistency, manages tiers, and persists state with zero data loss.

```
[ Conversation Turn / Input Stream ]
               │
               ▼
[ 1. Ingestion & Extraction ] ──► Extracts semantic facts, opinions, projects, open loops
               │
               ▼
[ 2. Deduplication Engine ] ──► Two-stage check: Jaccard token overlap / Cosine embedding similarity
               │                 (Merges near-duplicates, preserves highest importance/provenance)
               │
               ▼
[ 3. Logical Contradiction Scan ] ──► Detects conflicting identity attributes, relationships,
               │                       polarity (like/dislike), and plain attribute triples
               │
               ▼
[ 4. Tiering & Importance Decay ] ──► Time-based exponential/logarithmic decay, promoting/demoting
               │                       between Hot, Warm, and Cold tiers based on access frequency
               │
               ▼
[ 5. Atomic Storage & Persistence ] ──► Safe tempfile creation + file replacement with `os.fsync`
```

---

## 2. Jaccard & Embedding-based Deduplication Heuristic
To prevent memory bloat and redundancy without losing nuanced historical context, Wren employs a robust two-stage deduplication heuristic (`_pair_similarity`):

- **Stage 1 (Token Jaccard / Baseline):** Computes normalized token intersection over union for text fragments:
  $$\text{Jaccard}(A, B) = \frac{|A \cap B|}{|A \cup B|}$$
- **Stage 2 (Vector Embedding Cosine Similarity):** When an embedder is available (e.g., local GGUF MiniLM via llama-server), vectors $\vec{v}_a$ and $\vec{v}_b$ are compared via cosine similarity:
  $$\text{Similarity}(\vec{v}_a, \vec{v}_b) = \frac{\vec{v}_a \cdot \vec{v}_b}{\|\vec{v}_a\| \|\vec{v}_b\|}$$
- **Safe Merging (`merge_rows`):** When similarity exceeds the duplication threshold and polarity checks pass (ensuring likes and dislikes never merge), the lower-importance or older node is marked as `merged` and demoted to the `cold` tier (`tier: "cold"`, `status: "merged"`), while linking its ID into the winning node (`merged_from`) and incrementing confirmations (`confirmations += 1`). No memories are ever deleted.

---

## 3. Logical Contradiction Detection Rules
Wren's deterministic contradiction scan (`contradiction_scan`) operates without user intervention or chat prompts, ensuring temporal consistency across four distinct logical domains:

1. **Identity Singletons:** Enforces single live records for invariant identity fields (`gender`, `sexuality`, `name`), superseding older contradictory records in favor of the newest entry.
2. **Relationship Cardinality:** Restricts relationships to valid cardinality rules, superseding obsolete relational facts.
3. **Polarity Conflicts:** Detects opposing `like` vs. `dislike` sentiments regarding the same topic, allowing the most recent owner assertion to supersede older opposites.
4. **Plain Attribute Triples (`_plain_fact_triple`):** Parses subject-attribute-value triples. If two live facts assert conflicting values for the same subject and attribute (e.g., "The shed is red" vs. "The shed is blue"), the newer fact supersedes the older one, *unless* values are semantically compatible (e.g., substring inclusion like a house located on a specific street versus a broader neighborhood). Superseded rows retain full audit trails via `valid_to` and `superseded_by`.

---

## 4. Importance Decay Formula & Tiering (Hot / Warm / Cold)
Memory tiering optimizes prompt token budgets and retrieval relevance by categorizing rows into three dynamic tiers:

- **Hot Tier:** Frequently accessed, highly important, recently reinforced memory items actively prioritized in retrieval shortlists.
- **Warm Tier:** Standard active memory entries eligible for standard BM25 / vector retrieval legs (`retrieve`).
- **Cold Tier:** Archived, superseded, merged, rolled-up, or decayed records excluded from per-reply vector/keyword search legs unless explicitly queried via `search_cold()`.

### Decay & Scoring Formula (`query_time_score`)
Retrieval ranking combines relevance, static importance, access frequency, and confidence:
$$\text{Score} = 0.45 \cdot R_{\text{rel}} + 0.30 \cdot \left(\frac{I_{\text{imp}}}{100}\right) + 0.15 \cdot \min\left(1.0, \frac{\ln(1 + F_{\text{freq}})}{\ln(1 + 30)}\right) + 0.10 \cdot \left(\frac{C_{\text{conf}}}{100}\right)$$

*Note on Age:* Wren deliberately excludes a raw age penalty term from core retrieval scoring. High-importance architectural insights or enduring personal facts from years prior outrank transient minute-old trivia whenever relevance and importance align.

---

## 5. Atomic JSON Replacement Strategy (`_atomic_save`)
To prevent store corruption from power loss, abrupt process termination, or concurrent writes, persistence follows a strict atomic write pattern:

1. **Tempfile Generation:** Data is serialized to JSON and written to a temporary file residing on the exact same filesystem directory as the target store.
2. **Filesystem Sync (`fsync`):** `os.fsync()` is invoked explicitly on the temporary file descriptor to flush OS buffers and guarantee physical disk persistence.
3. **Atomic Replacement:** `os.replace()` performs an atomic POSIX file rename over the destination path.
4. **Fault Tolerance:** If any `OSError` occurs during serialization or writing, the previous valid store remains completely untouched, and the exception is cleanly logged and re-raised for caller handling.


---

## 6. Episodic Consolidator Production Benchmark (2026-12-09 12:25:10 UTC)

Automated benchmark execution using `workbench/wren-lab/bench_memory.py` over 200 synthetic noisy episodic memory entries containing deliberate semantic duplicates and multi-rule logical contradictions.

### Summary Metrics
| Metric | Measured Value | Description |
| :--- | :--- | :--- |
| **Input Dataset Size** | `200` entries | Synthetic conversation & system observation atoms |
| **Consolidated Output Size** | `57` entries | Deduplicated and tiered active memory store |
| **Duplicates Merged** | `143` | Near-duplicate items merged via Jaccard token overlap |
| **Contradictions Detected** | `62` | Flagged across binary opposition, state conflict, and numeric threshold rules |
| **Compression Ratio** | `0.285` | Ratio of output size to input size (Output / Input) |
| **Processing Latency** | `39.12 ms` | Total execution time for ingestion, decay, deduplication, and tiering |
| **Tier Distribution** | Hot: `18`, Warm: `24`, Cold: `15` | Memory items categorized by decayed importance and recency |


---

## 6. Episodic Consolidator Production Benchmark (2026-12-09 12:28:30 UTC)

Automated benchmark execution using `workbench/wren-lab/bench_memory.py` over 200 synthetic noisy episodic memory entries containing deliberate semantic duplicates and multi-rule logical contradictions.

### Summary Metrics
| Metric | Measured Value | Description |
| :--- | :--- | :--- |
| **Input Dataset Size** | `200` entries | Synthetic conversation & system observation atoms |
| **Consolidated Output Size** | `57` entries | Deduplicated and tiered active memory store |
| **Duplicates Merged** | `143` | Near-duplicate items merged via Jaccard token overlap |
| **Contradictions Detected** | `62` | Flagged across binary opposition, state conflict, and numeric threshold rules |
| **Compression Ratio** | `0.285` | Ratio of output size to input size (Output / Input) |
| **Processing Latency** | `38.62 ms` | Total execution time for ingestion, decay, deduplication, and tiering |
| **Tier Distribution** | Hot: `18`, Warm: `24`, Cold: `15` | Memory items categorized by decayed importance and recency |


---

## 7. Next Milestone: Advanced Long-Term Memory Integration & Distributed Scaling (2026-12-09)

As Wren’s cumulative episodic memory scales beyond local single-file JSON limits, Milestone 2 establishes advanced architectural foundations outlined in [`NEXT_MILESTONE.md`](NEXT_MILESTONE.md):

- **Hybrid BM25 + Dense Semantic Retrieval:** Combining exact keyword matching with local vector embeddings (`all-MiniLM-L6-v2`) and Reciprocal Rank Fusion (RRF) for optimal context recall.
- **Asynchronous Episodic Pruning & Summarization Daemon:** Autonomous background consolidation routines performing entropic importance decay and cold-tier cluster summarization without blocking active conversational threads.
- **Distributed Vector Index Scaling:** Sharded HNSW / FAISS indexing with memory-mapped persistence (`mmap`), primary-replica Raft state synchronization, and sub-15ms ANN query latency across $10^6$ vectors.
