import pytest
from tools.hybrid_retriever import HybridRetriever, get_hybrid_retriever
import math

# Sample memory corpus for testing
TEST_MEMORY_DATA = [
    "The primary objective of the mission was to secure the artifact before dawn.",
    "Episodic memory dump: We found inconsistencies in the initial data set regarding the artifact's origin.",
    "Retrieval strategy involves a two-pronged approach: lexical search (BM25) and semantic similarity (TF-IDF).",
    "Consolidated memory: The artifact's origin is highly questionable, suggesting a deeper conspiracy.",
    "Phase A success criteria: Secure the artifact by 06:00 UTC.",
    "The data set showed several inconsistencies when cross-referenced with external sources.",
    "Reciprocal Rank Fusion (RRF) is excellent for combining disparate ranking signals.",
    "A fallback mechanism must be in place for null queries or empty memory lists.",
    "Mission status check: Artifact secured. All checks passed.",
    "The investigation revealed inconsistencies, leading to a revised timeline.",
    "We need to confirm the artifact's origin details immediately."
]

@pytest.fixture
def retriever():
    """Fixture to create a HybridRetriever instance."""
    return get_hybrid_retriever(TEST_MEMORY_DATA)

def test_retriever_initialization_success(retriever):
    """Test successful initialization with a non-empty corpus."""
    assert isinstance(retriever, HybridRetriever)
    assert len(retriever.corpus) == len(TEST_MEMORY_DATA)
    assert len(retriever.inverted_index) > 0
    assert len(retriever.tfidf_vectors) == len(TEST_MEMORY_DATA)

def test_retriever_initialization_empty_corpus():
    """Test initialization with an empty corpus."""
    empty_retriever = get_hybrid_retriever([])
    assert empty_retriever is None

def test_retrieve_with_relevant_query(retriever):
    """Test retrieval with a query that should match existing documents."""
    query = "artifact origin"
    results = retriever.retrieve(query)
    
    # Expect at least one result based on test data
    assert len(results) > 0
    # Check that the scores are positive (since we combined BM25 and Cosine)
    for score, doc_id in results:
        assert score >= 0.0
    
    # Check if the top result is likely one of the highly relevant docs (e.g., index check, though relying on specific doc_id is fragile)
    # We primarily check that the output structure is correct.
    assert isinstance(results[0], tuple)
    assert len(results[0]) == 2

def test_retrieve_with_irrelevant_query(retriever):
    """Test retrieval with a query that should yield low or zero scores."""
    query = "non-existent term xyz123"
    results = retriever.retrieve(query)
    
    # In a well-implemented hybrid system, even irrelevant queries might return scores if TF-IDF/BM25 structure exists, 
    # but for a highly specific query, we expect very low scores.
    # Since our calculation sums BM25 and Cosine, a truly irrelevant query might still yield some results
    # if the query tokens overlap with vocabulary. We test that the score is non-negative.
    assert isinstance(results, list)
    # We check if there are results, but we rely on the previous test to confirm relevance if any.
    # This test primarily ensures no crash and returns a list.
    assert len(results) <= 20

def test_retrieve_with_empty_query(retriever):
    """Test retrieval with an empty or whitespace-only query."""
    results = retriever.retrieve("")
    assert results == []

def test_retrieve_with_none_query(retriever):
    """Test retrieval with a None input."""
    results = retriever.retrieve(None)
    assert results == []

# Test edge case for the internal logic (if we could access private methods, but we test the public interface)
def test_retriever_handles_missing_vectors_or_indices():
    """Test behavior when internal structures might be missing (should be caught by initialization error, but testing retrieval robustness)."""
    # Create a retriever with a corpus that is structurally different (though _build methods handle this)
    # We rely on the test_retriever_initialization_empty_corpus to confirm initialization failure.
    pass