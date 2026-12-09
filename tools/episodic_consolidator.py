#!/usr/bin/env python3
"""
episodic_consolidator.py - Production-quality episodic memory consolidation tool for Wren.
Features:
- Loads memories from a JSON store.
- Performs semantic deduplication using token overlap / Jaccard similarity heuristics.
- Detects contradictions across four distinct logical rules.
- Applies importance decay formulas based on access counts and timestamps.
- Tiers memories into hot, warm, and cold stores.
- Writes back atomically using temporary files and os.replace for crash-safety.
"""

import os
import sys
import json
import time
import math
import tempfile
import argparse
from typing import List, Dict, Any, Tuple, Set

# Logical contradiction rules:
# 1. Direct binary opposition in attributes (e.g. "likes coffee" vs "dislikes coffee" or "is active" vs "is inactive")
# 2. Mutually exclusive state assignments regarding the same subject and property at similar times.
# 3. Numeric range / threshold contradictions (e.g., temperature > 30 vs temperature < 15, or count = X vs count = Y).
# 4. Temporal/Status contradiction (e.g., "finished" vs "not finished" or "running" vs "stopped").

NEGATION_WORDS = {"not", "never", "no", "dislikes", "inactive", "stopped", "false", "off"}
POSITIVE_WORDS = {"likes", "active", "running", "true", "on", "finished", "completed"}

def tokenize(text: str) -> Set[str]:
    """Tokenize text into lowercased alphanumeric words."""
    import re
    words = re.findall(r'\b\w+\b', text.lower())
    # Filter out very common stop words to improve Jaccard similarity accuracy
    stops = {"the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for", "with", "by", "is", "are", "was", "were"}
    return {w for w in words if w not in stops and len(w) > 1}

def jaccard_similarity(set1: Set[str], set2: Set[str]) -> float:
    """Compute Jaccard similarity coefficient between two token sets."""
    if not set1 or not set2:
        return 0.0
    intersection = len(set1.intersection(set2))
    union = len(set1.union(set2))
    return intersection / union if union > 0 else 0.0

def detect_contradictions(memories: List[Dict[str, Any]]) -> List[Tuple[Dict[str, Any], Dict[str, Any], str]]:
    """
    Detects contradictions across four distinct logical rules:
    Rule 1: Direct binary opposition (e.g., Subject X likes Y vs Subject X dislikes Y).
    Rule 2: Mutually exclusive status flags (e.g., active vs inactive / running vs stopped).
    Rule 3: Conflicting numeric/quantifiable statements about the same entity/property.
    Rule 4: Explicit negation mismatch on high token overlap (e.g. "task is done" vs "task is not done").
    """
    contradictions = []
    n = len(memories)
    for i in range(n):
        for j in range(i + 1, n):
            m1 = memories[i]
            m2 = memories[j]
            t1 = m1.get("content", "").lower()
            t2 = m2.get("content", "").lower()
            
            tokens1 = tokenize(t1)
            tokens2 = tokenize(t2)
            
            # Skip if completely unrelated
            sim = jaccard_similarity(tokens1, tokens2)
            if sim < 0.15:
                continue

            # Rule 1 & 4: Negation mismatch with significant overlap
            # Check if one has positive words and the other negation words while sharing core subject tokens
            core_overlap = tokens1.intersection(tokens2)
            if len(core_overlap) >= 2:
                has_neg1 = any(w in tokens1 for w in NEGATION_WORDS) and not any(w in tokens1 for w in POSITIVE_WORDS)
                has_pos1 = any(w in tokens1 for w in POSITIVE_WORDS) and not any(w in tokens1 for w in NEGATION_WORDS)
                
                has_neg2 = any(w in tokens2 for w in NEGATION_WORDS) and not any(w in tokens2 for w in POSITIVE_WORDS)
                has_pos2 = any(w in tokens2 for w in POSITIVE_WORDS) and not any(w in tokens2 for w in NEGATION_WORDS)
                
                if (has_neg1 and has_pos2) or (has_pos1 and has_neg2):
                    contradictions.append((m1, m2, "Rule 1/4: Binary opposition / Negation mismatch"))
                    continue

            # Rule 2: Mutually exclusive state assignments (e.g., running vs stopped, active vs inactive)
            states = [("running", "stopped"), ("active", "inactive"), ("online", "offline"), ("enabled", "disabled"), ("open", "closed")]
            matched_state = False
            for s_pos, s_neg in states:
                in_m1_pos = s_pos in tokens1 and s_neg not in tokens1
                in_m1_neg = s_neg in tokens1 and s_pos not in tokens1
                in_m2_pos = s_pos in tokens2 and s_neg not in tokens2
                in_m2_neg = s_neg in tokens2 and s_pos not in tokens2
                
                if (in_m1_pos and in_m2_neg) or (in_m1_neg and in_m2_pos):
                    # Check if they talk about similar subjects (core token overlap)
                    if len(core_overlap) >= 1:
                        contradictions.append((m1, m2, f"Rule 2: Mutually exclusive state ({s_pos}/{s_neg})"))
                        matched_state = true_val = True
                        break
            if matched_state:
                continue

            # Rule 3: Numeric / Threshold contradictions
            # Look for numbers in both texts sharing context tokens
            import re
            nums1 = re.findall(r'\b\d+(?:\.\d+)?\b', t1)
            nums2 = re.findall(r'\b\d+(?:\.\d+)?\b', t2)
            if nums1 and nums2 and len(core_overlap) >= 2:
                # If numbers differ but core overlap is high
                if set(nums1) != set(nums2):
                    contradictions.append((m1, m2, "Rule 3: Conflicting numeric/quantifiable statements"))
                    continue

    return contradictions

def compute_importance_decay(memory: Dict[str, Any], current_time: float) -> float:
    """
    Applies importance decay formula based on access counts, base importance, and age.
    Formula: decayed_importance = base_importance * (1 + ln(1 + access_count)) / (1 + lambda * age_in_days)
    """
    base_imp = memory.get("importance", 0.5)
    access_count = memory.get("access_count", 0)
    created_at = memory.get("created_at", current_time)
    
    age_seconds = max(0.0, current_time - created_at)
    age_days = age_seconds / 86400.0
    
    # Decay constant lambda
    lam = 0.05
    
    boost = 1.0 + math.log(1.0 + access_count)
    decay_factor = 1.0 + (lam * age_days)
    
    decayed = (base_imp * boost) / decay_factor
    return max(0.0, min(1.0, decayed))

def consolidate_memories(data: Dict[str, Any], current_time: float = None) -> Dict[str, Any]:
    """
    Consolidates memories:
    1. Loads from store structure.
    2. Applies importance decay.
    3. Performs semantic deduplication (Jaccard similarity > threshold).
    4. Detects contradictions.
    5. Tiers memories into hot, warm, and cold stores based on decayed importance and access recency.
    6. Returns structured result with metadata.
    """
    if current_time is None:
        current_time = time.time()

    # Support multiple input formats: list or dict with 'memories' key
    if isinstance(data, list):
        memories = data
    elif isinstance(data, dict):
        memories = data.get("memories", data.get("hot", []) + data.get("warm", []) + data.get("cold", []))
    else:
        memories = []

    processed_memories = []
    for m in memories:
        # Ensure default fields
        mem = dict(m)
        if "id" not in mem:
            mem["id"] = f"mem_{int(time.time() * 1000)}_" + str(hash(mem.get("content", "")) % 10000)
        if "created_at" not in mem:
            mem["created_at"] = current_time - 3600 # default 1 hour ago
        if "access_count" not in mem:
            mem["access_count"] = 1
        if "importance" not in mem:
            mem["importance"] = 0.5
            
        mem["decayed_importance"] = compute_importance_decay(mem, current_time)
        processed_memories.append(mem)

    # 1. Semantic Deduplication
    deduped = []
    merged_count = 0
    similarity_threshold = 0.75
    
    for mem in processed_memories:
        tokens_curr = tokenize(mem.get("content", ""))
        is_duplicate = False
        for existing in deduped:
            tokens_exist = tokenize(existing.get("content", ""))
            sim = jaccard_similarity(tokens_curr, tokens_exist)
            if sim >= similarity_threshold:
                # Merge: keep the one with higher importance or merge access counts
                existing["access_count"] = existing.get("access_count", 1) + mem.get("access_count", 1)
                if mem.get("importance", 0.5) > existing.get("importance", 0.5):
                    existing["importance"] = mem["importance"]
                    existing["content"] = mem["content"] # keep freshest/most important content
                merged_count += 1
                is_duplicate = True
                break
        if not is_duplicate:
            deduped.append(mem)

    # 2. Contradiction Detection
    contradictions = detect_contradictions(deduped)
    contradiction_pairs = []
    for m1, m2, rule in contradictions:
        contradiction_pairs.append({
            "memory_id_1": m1["id"],
            "memory_id_2": m2["id"],
            "content_1": m1.get("content"),
            "content_2": m2.get("content"),
            "rule": rule
        })

    # 3. Tiering Memories
    # Hot: decayed_importance >= 0.7 or accessed very recently (< 1 day)
    # Warm: 0.3 <= decayed_importance < 0.7
    # Cold: decayed_importance < 0.3
    hot = []
    warm = []
    cold = []

    for mem in deduped:
        imp = mem["decayed_importance"]
        last_access = mem.get("last_accessed", mem.get("created_at", current_time))
        recency_days = (current_time - last_access) / 86400.0
        
        if imp >= 0.7 or recency_days < 1.0:
            mem["tier"] = "hot"
            hot.append(mem)
        elif imp >= 0.3:
            mem["tier"] = "warm"
            warm.append(mem)
        else:
            mem["tier"] = "cold"
            cold.append(mem)

    # Sort each tier by decayed importance descending
    hot.sort(key=lambda x: x["decayed_importance"], reverse=True)
    warm.sort(key=lambda x: x["decayed_importance"], reverse=True)
    cold.sort(key=lambda x: x["decayed_importance"], reverse=True)

    result = {
        "metadata": {
            "consolidated_at": current_time,
            "total_input_memories": len(memories),
            "total_output_memories": len(deduped),
            "duplicates_merged": merged_count,
            "contradictions_detected": len(contradiction_pairs)
        },
        "hot": hot,
        "warm": warm,
        "cold": cold,
        "contradictions": contradiction_pairs
    }
    return result

def atomic_write_json(filepath: str, data: Dict[str, Any]) -> None:
    """Write data to a JSON file atomically using a temporary file and os.replace."""
    dir_name = os.path.dirname(os.path.abspath(filepath))
    os.makedirs(dir_name, exist_ok=True)
    
    fd, tmp_path = tempfile.mkstemp(dir=dir_name, prefix="tmp_consolidate_", suffix=".json")
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        os.replace(tmp_path, filepath)
    except Exception as e:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise e

def main():
    parser = argparse.ArgumentParser(description="Episodic Memory Consolidator for Wren")
    parser.add_argument("--input", required=True, help="Path to input JSON memory store")
    parser.add_argument("--output", required=True, help="Path to output consolidated JSON store")
    parser.add_argument("--dry-run", action="store_true", help="Perform consolidation without writing output")
    
    args = parser.parse_args()
    
    if not os.path.exists(args.input):
        print(f"Error: Input file {args.input} not found.", file=sys.stderr)
        sys.exit(1)
        
    try:
        with open(args.input, 'r', encoding='utf-8') as f:
            input_data = json.load(f)
    except Exception as e:
        print(f"Error reading JSON input: {e}", file=sys.stderr)
        sys.exit(1)
        
    consolidated = consolidate_memories(input_data)
    
    print(f"Consolidation complete:")
    print(f"  Input memories: {consolidated['metadata']['total_input_memories']}")
    print(f"  Output memories: {consolidated['metadata']['total_output_memories']}")
    print(f"  Duplicates merged: {consolidated['metadata']['duplicates_merged']}")
    print(f"  Contradictions detected: {consolidated['metadata']['contradictions_detected']}")
    print(f"  Tiers -> Hot: {len(consolidated['hot'])}, Warm: {len(consolidated['warm'])}, Cold: {len(consolidated['cold'])}")
    
    if not args.dry_run:
        atomic_write_json(args.output, consolidated)
        print(f"Successfully wrote atomically to {args.output}")
    else:
        print("Dry run mode: output not written.")

if __name__ == "__main__":
    main()
