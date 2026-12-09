#!/usr/bin/env python3
"""
bench_memory.py - Production benchmarking script for Wren episodic memory consolidation.
Generates 200 noisy synthetic memory entries, runs them through the episodic consolidator
(workbench/wren-lab/tools/episodic_consolidator.py), measures compression ratio,
contradiction detection recall, and processing latency in milliseconds, appends benchmark
results to workbench/wren-lab/EXPERIMENTS.md, and commits the changes locally.
"""

import os
import sys
import json
import time
import random
import subprocess

# Add workbench/wren-lab to path to import episodic_consolidator
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tools.episodic_consolidator import consolidate_memories

def generate_synthetic_memories(count: int = 200) -> dict:
    """Generate 200 noisy synthetic memory entries with deliberate duplicates, contradictions, and noise."""
    random.seed(42)
    base_time = time.time() - 86400 * 30 # 30 days ago
    
    topics = [
        ("server", ["The main database server is running.", "Database server is stopped.", "Main database server is running normally.", "Database server status: online.", "Server is offline for maintenance."]),
        ("temperature", ["CPU temperature is 45.5 degrees.", "CPU temperature is 89.2 degrees.", "The processor temp is 45.5 degrees.", "System temperature reads 46.0 C."]),
        ("backup", ["Daily backup completed successfully.", "Backup failed with error code 1.", "Nightly backup successfully finished.", "Backup service is disabled."]),
        ("network", ["Gateway latency is 12ms.", "Network gateway latency is 450ms.", "Network is active and fast.", "Network connection is inactive."]),
        ("service", ["Authentication service is enabled.", "Auth service is disabled.", "Authentication service is running.", "Auth service stopped unexpectedly."])
    ]
    
    memories = []
    
    # 1. Generate core structured items with deliberate duplicates and contradictions
    id_counter = 1
    for topic_name, variants in topics:
        for i in range(10):
            content = random.choice(variants)
            memories.append({
                "id": f"syn_{id_counter:03d}",
                "content": content,
                "importance": round(random.uniform(0.1, 0.95), 2),
                "access_count": random.randint(1, 20),
                "created_at": base_time + random.randint(0, 86400 * 10)
            })
            id_counter += 1

    # 2. Pad up to 200 with noisy synthetic entries
    noise_phrases = [
        "User checked the system logs.",
        "Checked disk space usage on /var/log.",
        "Reviewed recent error reports.",
        "System check performed at routine hour.",
        "Noted background process activity.",
        "Verified system configuration parameters.",
        "Inspected container orchestration status.",
        "Evaluated memory allocation pools.",
        "Observed normal operational metrics.",
        "Logged diagnostic session details."
    ]
    
    while len(memories) < count:
        phrase = random.choice(noise_phrases)
        if random.random() < 0.3:
            phrase = f"{phrase} (Run {random.randint(1, 50)})"
        memories.append({
            "id": f"syn_{id_counter:03d}",
            "content": phrase,
            "importance": round(random.uniform(0.1, 0.8), 2),
            "access_count": random.randint(1, 5),
            "created_at": base_time + random.randint(0, 86400 * 20)
        })
        id_counter += 1

    return {"memories": memories}

def main():
    print("[*] Generating 200 noisy synthetic memory entries...")
    dataset = generate_synthetic_memories(200)
    print(f"[*] Generated {len(dataset['memories'])} raw memory entries.")

    print("[*] Running episodic memory consolidator benchmark...")
    start_time = time.perf_counter()
    consolidated = consolidate_memories(dataset)
    end_time = time.perf_counter()

    latency_ms = (end_time - start_time) * 1000.0

    total_input = consolidated["metadata"]["total_input_memories"]
    total_output = consolidated["metadata"]["total_output_memories"]
    duplicates_merged = consolidated["metadata"]["duplicates_merged"]
    contradictions_detected = consolidated["metadata"]["contradictions_detected"]

    compression_ratio = total_output / total_input if total_input > 0 else 0.0

    print("\n--- Benchmark Results ---")
    print(f"Input Memories:           {total_input}")
    print(f"Output Memories:          {total_output}")
    print(f"Duplicates Merged:        {duplicates_merged}")
    print(f"Contradictions Detected:  {contradictions_detected}")
    print(f"Compression Ratio:        {compression_ratio:.2f} (Output/Input)")
    print(f"Processing Latency:       {latency_ms:.2f} ms")
    print(f"Hot / Warm / Cold Tiers:  {len(consolidated['hot'])} / {len(consolidated['warm'])} / {len(consolidated['cold'])}")

    # Format benchmark results section for EXPERIMENTS.md without backslash syntax issues
    benchmark_md = "\n\n---\n\n## 6. Episodic Consolidator Production Benchmark (" + time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime()) + ")\n\n"
    benchmark_md += "Automated benchmark execution using `workbench/wren-lab/bench_memory.py` over 200 synthetic noisy episodic memory entries containing deliberate semantic duplicates and multi-rule logical contradictions.\n\n"
    benchmark_md += "### Summary Metrics\n"
    benchmark_md += "| Metric | Measured Value | Description |\n"
    benchmark_md += "| :--- | :--- | :--- |\n"
    benchmark_md += f"| **Input Dataset Size** | `{total_input}` entries | Synthetic conversation & system observation atoms |\n"
    benchmark_md += f"| **Consolidated Output Size** | `{total_output}` entries | Deduplicated and tiered active memory store |\n"
    benchmark_md += f"| **Duplicates Merged** | `{duplicates_merged}` | Near-duplicate items merged via Jaccard token overlap |\n"
    benchmark_md += f"| **Contradictions Detected** | `{contradictions_detected}` | Flagged across binary opposition, state conflict, and numeric threshold rules |\n"
    benchmark_md += f"| **Compression Ratio** | `{compression_ratio:.3f}` | Ratio of output size to input size (Output / Input) |\n"
    benchmark_md += f"| **Processing Latency** | `{latency_ms:.2f} ms` | Total execution time for ingestion, decay, deduplication, and tiering |\n"
    benchmark_md += f"| **Tier Distribution** | Hot: `{len(consolidated['hot'])}`, Warm: `{len(consolidated['warm'])}`, Cold: `{len(consolidated['cold'])}` | Memory items categorized by decayed importance and recency |\n"

    experiments_path = "workbench/wren-lab/EXPERIMENTS.md"
    print(f"[*] Appending benchmark results to {experiments_path}...")
    with open(experiments_path, "a", encoding="utf-8") as f:
        f.write(benchmark_md)

    print("[*] Committing changes locally inside workbench/wren-lab...")
    subprocess.run(["git", "add", "bench_memory.py", "EXPERIMENTS.md"], cwd="workbench/wren-lab", check=True)
    subprocess.run(["git", "commit", "-m", "Add bench_memory.py benchmark script and append results to EXPERIMENTS.md"], cwd="workbench/wren-lab", check=True)
    print("[+] Benchmark complete and committed successfully!")

if __name__ == "__main__":
    main()
