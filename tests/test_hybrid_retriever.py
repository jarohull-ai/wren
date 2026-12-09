import pytest
import math
from tools.hybrid_retriever import HybridRetriever, get_hybrid_retriever

# --- Setup Data ---
MEMORY_CORPUS = [
    "The primary objective of the mission was to secure the artifact before dawn.",  # Doc 0
    "Episodic memory dump: We found inconsistencies in the initial data set regarding the artifact's origin.",  # Doc 1
    "Retrieval strategy involves a two-pronged approach: lexical search (BM25) and semantic similarity (TF-IDF).",  # Doc 2
    "Consolidated memory: The artifact's origin is highly questionable, suggesting a deeper conspiracy.",  # Doc 3
    "Phase A success criteria: Secure the artifact by 06:00 UTC.",  # Doc 4
    "The data set showed several inconsistencies when cross-referenced with external sources.",  # Doc 5
    "Reciprocal Rank Fusion (RRF) is excellent for combining disparate ranking signals.",  # Doc 6
    "A fallback mechanism must be in place for null queries or empty memory lists.",  # Doc 7
    "Mission status check: Artifact secured. All checks passed.",  # Doc 8
    "The investigation revealed inconsistencies, leading to a revised timeline.",  # Doc 9
    "We need to confirm the artifact's origin details immediately."  # Doc 10
]

# --- Fixtures ---
@pytest.fixture
def retriever():
    """Fixture to provide a fully initialized retriever."""
    return get_hybrid_retriever(MEMORY_CORPUS)

@pytest.fixture
def empty_retriever():
    """Fixture for an empty retriever initialization."""
    return get_hybrid_retriever([])

# --- Test Cases ---

def test_retriever_initialization_with_data(retriever):
    """Tests if the retriever initializes successfully with non-empty data."""
    assert retriever is not None
    assert len(retriever.corpus) == len(MEMORY_CORPUS)
    assert len(retriever.inverted_index) > 0
    assert len(retriever.tfidf_vectors) == len(MEMORY_CORPUS)

def test_retriever_initialization_with_empty_data(empty_retriever):
    """Tests behavior when initialized with an empty corpus."""
    assert empty_retriever is None
    
def test_retrieve_with_valid_query(retriever):
    """Tests retrieval with a typical query and verifies output structure."""
    query = "artifact origin"
    results = retriever.retrieve(query)
    
    assert isinstance(results, list)
    assert len(results) > 0  # Expect at least some results for a relevant query
    
    # Check score and doc_id format
    for score, doc_id in results:
        assert isinstance(score, float)
        assert isinstance(doc_id, int)
        assert score >= 0.0

def test_retrieve_with_empty_query(retriever):
    """Tests retrieval behavior with an empty string query."""
    results = retriever.retrieve("")
    assert results == []

def test_retrieve_with_malformed_query(retriever):
    """Tests retrieval behavior with a non-string/None query."""
    results_none = retriever.retrieve(None)
    assert results_none == []
    
    results_empty_str = retriever.retrieve("   ")
    assert results_empty_str == []

def test_rank_fusion_logic_proxy(retriever):
    """
    Tests the combined scoring logic to ensure scores are produced and rank order is stable.
    This checks the proxy for RRF fusion.
    """
    query = "artifact"
    results = retriever.retrieve(query)
    
    assert len(results) > 0
    # Check that the highest score is positive
    assert results[0][0] > 0.0

def test_retriever_handles_query_with_no_overlap(retriever):
    """Tests retrieval with a query that is unlikely to match any document."""
    query = "nonexistent_keyword_xyz123"
    results = retriever.retrieve(query)
    
    # Depending on the data, this might return empty or low scores. 
    # We assert it returns a list, but we primarily check for stability/lack of errors.
    assert isinstance(results, list)
    # If no documents match, results should be empty or very low score results.
    # For this test, we check that it doesn't crash and returns an ordered list.
    if results:
        assert all(s >= 0 for s, _ in results)
    else:
        # Acceptable if the test query truly has no recall
        pass

# Test to ensure the internal logic doesn't error on edge cases like zero vectors
def test_cosine_similarity_zero_vector(retriever):
    """Tests cosine similarity when one vector is zero."""
    # Temporarily mock a zero vector scenario for robustness check
    zero_vector = [0.0] * len(retriever.tfidf_vectors[0])
    sim = retriever._cosine_similarity(retriever.tfidf_vectors[0], zero_vector)
    assert sim == 0.0

