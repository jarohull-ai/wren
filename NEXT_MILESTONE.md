# Milestone 2: Advanced Long-Term Memory Integration, Continuous Episodic Pruning, & Distributed Vector Index Scaling

## 1. Executive Summary
Milestone 2 advances Wren’s memory architecture from local single-file JSON persistence and batch-based deduplication into a distributed, self-optimizing episodic cognition engine. As Wren’s cumulative interaction history scales past hundreds of thousands of turns, traditional in-memory scanning and static Jaccard token matching reach strict latency and expressiveness ceilings. 

This milestone establishes three core pillars:
1. **Advanced Long-Term Memory Integration**: Hybrid neural-symbolic retrieval combining sparse BM25 keyword matching, dense vector semantic search, and persistent knowledge graph relational traversal.
2. **Continuous Episodic Pruning Algorithms**: Autonomous background consolidation routines that perform semantic summarization, entropic importance pruning, and dynamic tier migration without blocking active agent threads.
3. **Distributed Vector Index Scaling**: Sharded approximate nearest neighbor (ANN) vector indexing via FAISS / Qdrant backends with distributed node replication and asynchronous raft-backed state synchronization.

---

## 2. Pillar I: Advanced Long-Term Memory Integration

### 2.1 Hybrid BM25 + Dense Semantic Retrieval
To eliminate the trade-off between exact keyword matching (e.g., precise function names, error codes, specific version numbers) and conceptual similarity (e.g., architectural intent, user preferences), Wren introduces a hybrid scoring pipeline (`HybridMemoryRetriever`):
$$\text{Score}_{\text{hybrid}} = \alpha \cdot \text{Score}_{\text{BM25}} + (1 - \alpha) \cdot \text{Score}_{\text{Cosine}} + \gamma \cdot \text{Score}_{\text{GraphPath}}$$
- **Sparse Indexing**: BM25 inverted index constructed over tokenized memory atoms with stopword filtering and Porter stemming.
- **Dense Embeddings**: Local GGUF embedding generation (`all-MiniLM-L6-v2` or `bge-small-en-v1.5`) mapped into normalized floating-point vector spaces.
- **Reciprocal Rank Fusion (RRF)**: When score scales differ, hybrid ranking utilizes RRF:
  $$\text{RRF}(d) = \sum_{m \in M} \frac{1}{k + r_m(d)}$$
  where $M$ represents retrieval methods (BM25, vector ANN, graph traversal) and $k = 60$.

### 2.2 Knowledge Graph Relational Augmentation
Memory items are linked through typed edges (`SUPPORTS`, `CONTRADICTS`, `DERIVED_FROM`, `PREREQUISITE_OF`). During retrieval expansion (`graph_expand`), top-k seed nodes trigger a 2-hop breadth-first search to pull contextual adjacent nodes into the working memory context window, ensuring multi-fact reasoning chains remain intact.

---

## 3. Pillar II: Continuous Episodic Pruning Algorithms

### 3.1 Asynchronous Background Consolidation
Rather than executing heavy batch deduplication and contradiction scans during active user dialogue turns, the `EpisodicConsolidationDaemon` runs as an asynchronous background worker triggered by event queues or idle timer ticks (`idle_interval = 300s`).

### 3.2 Entropic Importance Pruning & Semantic Summarization
1. **Redundancy Decay**: Memories with high access counts and low recency undergo entropic decay to prevent stale episodic noise from dominating vector search spaces.
2. **Cluster Summarization**: When low-importance memories within the `cold` tier exceed cluster density thresholds ($>15$ items sharing $>0.82$ cosine similarity), an offline local LLM generates a compressed episodic summary node (`type: "summary_cluster"`), archiving raw child nodes while preserving aggregate provenance and timestamps.
3. **Zero-Loss Safety Guarantee**: No original fact is permanently purged unless explicitly flagged by user directive or zero-importance retention expiration policies ($>365$ days unaccessed in cold tier with zero confirmations).

---

## 4. Pillar III: Distributed Vector Index Scaling

### 4.1 Sharded ANN Architecture
As memory stores scale beyond $10^6$ vectors, single-node flat indices become memory-inefficient. Milestone 2 introduces sharded HNSW (Hierarchical Navigable Small World) indices managed via embedded Qdrant or FAISS IndexIVFPQ structures partitioned by semantic topic clusters.

### 4.2 Replication & State Synchronization
- **Primary-Replica Raft Consensus**: Memory state mutations (insertions, merges, tier promotions) are replicated across local fallback nodes.
- **Memory-Mapped Persistence**: Vector indices utilize memory-mapped (`mmap`) storage files (`store.faiss`, `store.hnsw`) to ensure near-instantaneous process startup without reloading gigabytes of raw vectors into RAM.
- **Shard Rebalancing**: Automatic background rebalancing redistributes vectors when individual shard capacity variances exceed $25\%$.

---

## 5. Implementation Roadmap & Milestones

| Phase | Component | Target Timeline | Verification Criteria |
| :--- | :--- | :--- | :--- |
| **Phase A** | Hybrid BM25 + Dense Retrieval Engine | Weeks 1–2 | MRR@10 $\ge 0.92$ on golden evaluation test set |
| **Phase B** | Asynchronous Episodic Consolidation Daemon | Weeks 3–4 | Zero request latency regression; $< 2\%$ CPU idle overhead |
| **Phase C** | Distributed FAISS/HNSW Sharding & mmap | Weeks 5–6 | Sub-15ms ANN query latency across $10^6$ synthetic vectors |
| **Phase D** | End-to-end Integration & Stress Benchmarking | Week 7 | 48-hour continuous chaos test with simulated concurrent mutations |
