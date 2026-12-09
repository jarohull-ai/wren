import pytest
from tools.hybrid_retriever import HybridRetriever, get_hybrid_retriever
import math
from unittest.mock import MagicMock

# --- Fixtures for Test Data ---

@pytest.fixture
def sample_memory_corpus():
    """Provides a controlled corpus for testing."""
    return [
        "The primary objective of the mission was to secure the artifact before dawn.",  # Doc 0 (Objective, artifact)
        "Episodic memory dump: We found inconsistencies in the initial data set regarding the artifact's origin.",  # Doc 1 (Inconsistencies, origin, artifact)
        "Retrieval strategy involves a two-pronged approach: lexical search (BM25) and semantic similarity (TF-IDF).",  # Doc 2 (Strategy, BM25, TF-IDF)
        "Consolidated memory: The artifact's origin is highly questionable, suggesting a deeper conspiracy.",  # Doc 3 (Origin, artifact, conspiracy)
        "Phase A success criteria: Secure the artifact by 06:00 UTC.",  # Doc 4 (Success, artifact)
        "The data set showed several inconsistencies when cross-referenced with external sources.",  # Doc 5 (Inconsistencies)
        "Reciprocal Rank Fusion (RRF) is excellent for combining disparate ranking signals.",  # Doc 6 (RRF)
        "A fallback mechanism must be in place for null queries or empty memory lists.",  # Doc 7 (Fallback, null queries)
        "Mission status check: Artifact secured. All checks passed.",  # Doc 8 (Status, artifact)
        "The investigation revealed inconsistencies, leading to a revised timeline.",  # Doc 9 (Inconsistencies)
        "We need to confirm the artifact's origin details immediately."  # Doc 10 (Origin, artifact)
    ]

@pytest.fixture
def retriever(sample_memory_corpus):
    """Fixture to initialize the retriever."""
    return get_hybrid_retriever(sample_memory_corpus)

# --- Test Cases ---

def test_retriever_initialization_empty_corpus():
    """Tests initialization when an empty corpus is provided."""
    empty_corpus = []
    retriever = get_hybrid_retriever(empty_corpus)
    assert retriever is None
    
    # Also test direct instantiation fails gracefully (though get_hybrid_retriever handles this)
    retriever_direct = HybridRetriever(empty_corpus)
    assert retriever_direct.corpus == []

def test_retrieve_empty_or_malformed_query(retriever):
    """Tests handling of empty, None, or whitespace-only queries."""
    assert retriever is not None
    
    # Test empty string
    results_empty = retriever.retrieve("")
    assert results_empty == []
    
    # Test None
    results_none = retriever.retrieve(None)
    assert results_none == []
    
    # Test whitespace only
    results_whitespace = retriever.retrieve("   \t\n")
    assert results_whitespace == []

def test_retrieve_basic_recall(retriever):
    """Tests if relevant documents are returned for a basic query."""
    query = "artifact origin"
    results = retriever.retrieve(query)
    
    # Expect documents related to 'artifact' and 'origin' to rank highly
    assert len(results) > 0
    
    # Check if Doc 3 or Doc 10 (strong origin/artifact mentions) are in the top results
    doc_ids_in_top_results = {doc_id for score, doc_id in results[:5]}
    
    assert 3 in doc_ids_in_top_results or 10 in doc_ids_in_top_results or 0 in doc_ids_in_top_results
    print(f"Query '{query}' returned {len(results)} results.")


def test_bm25_influence(retriever):
    """Tests retrieval where BM25 term matching is critical."""
    # Query highly specific to a term present in Doc 2 (Strategy) but maybe not topically strong elsewhere
    query = "strategy"
    results = retriever.retrieve(query)
    
    assert len(results) > 0
    # Check if Doc 2 (which explicitly mentions 'strategy') ranks well
    doc_ids_in_top_results = {doc_id for score, doc_id in results[:5]}
    assert 2 in doc_ids_in_top_results


def test_cosine_influence(retriever):
    """Tests retrieval based on semantic similarity (e.g., concept matching)."""
    # Query about inconsistencies, which is a semantic concept across several docs
    query = "inconsistencies"
    results = retriever.retrieve(query)
    
    assert len(results) > 0
    # Check if multiple documents mentioning 'inconsistencies' are present
    doc_ids_in_top_results = {doc_id for score, doc_id in results[:5]}
    
    # Check if Docs 1, 5, or 9 are in the top results
    assert any(1 in doc_ids_in_top_results or 5 in doc_ids_in_top_results or 9 in doc_ids_in_top_results for doc_id in doc_ids_in_top_results)


def test_rrf_fusion_check(retriever):
    """Tests the combined scoring mechanism by ensuring the final rank is plausible."""
    # A query that might hit both BM25 and semantic overlap
    query = "conspiracy"
    results = retriever.retrieve(query)
    
    assert len(results) > 0
    # Ensure a strong result is present, validating the combination logic
    assert results[0][0] > 0.0 

def test_retriever_with_empty_memory_list():
    """Tests behavior when passed an empty list explicitly."""
    retriever_empty = get_hybrid_retriever([])
    assert retriever_empty is None

# --- Integration Check Simulation ---
@pytest.mark.parametrize("query, expected_count", [
    ("artifact", 4),  # Expected based on direct mentions
    ("conspiracy", 1), # Expected based on strong semantic link
    ("strategy", 1)    # Expected based on specific term
])
def test_integration_check_counts(retriever, query, expected_count):
    """Simulates integration check by verifying expected result count for specific queries."""
    if retriever is None:
        pytest.skip("Retriever could not be initialized.")
        
    results = retriever.retrieve(query)
    
    # We check if the number of top results is at least the expected count for robust checks
    assert len(results) >= expected_count, f"Expected at least {expected_count} results for query '{query}', but got {len(results)}."

# --- Bug Check: Ensure all paths are covered ---
def test_retriever_internal_logic_stability(retriever):
    """A generic stability test to ensure all internal math/vector operations don't crash."""
    try:
        query = "mission status"
        results = retriever.retrieve(query)
        assert results is not None
    except Exception as e:
        pytest.fail(f"Internal logic stability test failed with exception: {e}")

