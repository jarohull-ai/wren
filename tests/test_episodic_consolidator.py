import os
import json
import tempfile
import time
import pytest

from tools.episodic_consolidator import (
    tokenize,
    jaccard_similarity,
    detect_contradictions,
    compute_importance_decay,
    consolidate_memories,
    atomic_write_json
)

def test_tokenize():
    text = "Wren loves drinking hot coffee in the morning!"
    tokens = tokenize(text)
    assert "wren" in tokens
    assert "loves" in tokens
    assert "drinking" in tokens
    assert "hot" in tokens
    assert "coffee" in tokens
    assert "morning" in tokens
    assert "the" not in tokens  # stop word filtered

def test_jaccard_similarity():
    s1 = {"wren", "loves", "coffee"}
    s2 = {"wren", "likes", "coffee"}
    sim = jaccard_similarity(s1, s2)
    # intersection {"wren", "coffee"} (2), union {"wren", "loves", "likes", "coffee"} (4) -> 0.5
    assert sim == 0.5

    assert jaccard_similarity(set(), {"a"}) == 0.0

def test_detect_contradictions():
    mem1 = {"id": "1", "content": "The system is running smoothly."}
    mem2 = {"id": "2", "content": "The system is stopped and inactive."}
    
    contradictions = detect_contradictions([mem1, mem2])
    assert len(contradictions) > 0
    _, _, rule = contradictions[0]
    assert "Rule 2" in rule or "Rule 1/4" in rule

def test_compute_importance_decay():
    current_time = 1000000.0
    mem = {
        "importance": 0.8,
        "access_count": 5,
        "created_at": current_time - 86400  # 1 day ago
    }
    decayed = compute_importance_decay(mem, current_time)
    assert 0.0 <= decayed <= 1.0

def test_consolidate_memories():
    current_time = 1000000.0
    memories = [
        {"id": "m1", "content": "Wren is active on the server.", "importance": 0.9, "access_count": 10, "created_at": current_time - 3600},
        {"id": "m2", "content": "Wren is active on the server.", "importance": 0.6, "access_count": 2, "created_at": current_time - 7200}, # duplicate
        {"id": "m3", "content": "Wren is inactive and stopped.", "importance": 0.8, "access_count": 5, "created_at": current_time - 3600}, # contradiction with m1
        {"id": "m4", "content": "Old memory about nothing special.", "importance": 0.1, "access_count": 0, "created_at": current_time - 86400 * 100}, # cold
    ]
    
    result = consolidate_memories(memories, current_time=current_time)
    
    assert result["metadata"]["total_input_memories"] == 4
    assert result["metadata"]["duplicates_merged"] == 1
    assert result["metadata"]["contradictions_detected"] >= 1
    assert len(result["hot"]) + len(result["warm"]) + len(result["cold"]) == 3  # deduped count
    assert len(result["cold"]) >= 1

def test_atomic_write_json(tmp_path):
    d = tmp_path / "sub"
    f = d / "test_store.json"
    data = {"test": "data", "values": [1, 2, 3]}
    
    atomic_write_json(str(f), data)
    assert f.exists()
    
    with open(str(f), "r", encoding="utf-8") as file:
        loaded = json.load(file)
    assert loaded == data
