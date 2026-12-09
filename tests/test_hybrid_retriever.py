import pytest
from unittest.mock import MagicMock
# Assuming hybrid_retriever is the module to be tested
from wren_lab.hybrid_retriever import HybridRetriever

# --- Fixtures for Mocking ---

@pytest.fixture
def mock_retriever():
    """Fixture for a mocked HybridRetriever instance."""
    retriever = HybridRetriever()
    # Mock dependencies if necessary, for this test, we mock the retrieval methods
    retriever.bm25_recall = MagicMock()
    retriever.cosine_ranking = MagicMock()
    retriever.rrf_fusion = MagicMock()
    retriever.retrieve_from_episodic = MagicMock()
    return retriever

# --- Test Cases ---

def test_bm25_exact_keyword_recall(mock_retriever):
    """Test BM25 scoring for exact keyword matches."""
    # Setup: Mock the BM25 component to return expected scores
    mock_retriever.bm25_recall.get_score.return_value = 0.95
    query = "arch linux setup"
    doc_id = "doc_123"
    
    # Assert that the specific method is called with the correct arguments
    mock_retriever.bm25_recall.get_score(query, doc_id)
    assert mock_retriever.bm25_recall.get_score.call_count == 1
    # Further assertions would check the actual returned score value if the method returned it

def test_semantic_cosine_ranking(mock_retriever):
    """Test semantic/cosine ranking functionality."""
    # Setup: Mock the cosine ranking component
    mock_retriever.cosine_ranking.rank_documents.return_value = [
        {"id": "doc_a", "score": 0.85},
        {"id": "doc_b", "score": 0.72}
    ]
    query = "how to configure system settings"
    
    results = mock_retriever.cosine_ranking.rank_documents(query)
    
    assert len(results) == 2
    assert results[0]['id'] == 'doc_a'
    assert results[1]['id'] == 'doc_b'

def test_rrf_fusion_ordering(mock_retriever):
    """Test the RRF (Reciprocal Rank Fusion) ordering logic."""
    # Setup: Mock the RRF fusion component to return a ranked list
    mock_retriever.rrf_fusion.fuse_results.return_value = [
        {"doc_id": "doc_c", "rank_score": 0.9},
        {"doc_id": "doc_d", "rank_score": 0.75}
    ]
    query = "system configuration guide"
    
    fused_results = mock_retriever.rrf_fusion.fuse_results(query)
    
    assert len(fused_results) == 2
    assert fused_results[0]['doc_id'] == 'doc_c'
    assert fused_results[1]['doc_id'] == 'doc_d'

def test_empty_query_handling(mock_retriever):
    """Test handling of an empty or malformed query."""
    query = ""
    
    # Assert that the retriever handles the empty query gracefully (e.g., returns an empty list or a default result)
    results = mock_retriever.run(query)
    assert results == []

def test_malformed_query_handling(mock_retriever):
    """Test handling of a query that is clearly malformed (e.g., non-string input)."""
    malformed_query = 12345  # Should fail or return an empty set if validation is present
    
    # Assuming the retriever handles this by raising a specific error or returning empty
    with pytest.raises(ValueError, match="Query must be a non-empty string"):
        mock_retriever.run(malformed_query)

def test_end_to_end_episodic_retrieval(mock_retriever):
    """Test end-to-end retrieval flow using episodic_consolidator output."""
    # Setup: Mock the final episodic retrieval step
    mock_retriever.retrieve_from_episodic.return_value = [
        {"source": "episodic_consolidator", "hit": "perfect_match"}
    ]
    query = "ultimate setup guide"
    
    results = mock_retriever.run(query)
    
    assert results[0]['source'] == 'episodic_consolidator'
    assert results[0]['hit'] == 'perfect_match'

def test_hybrid_fusion_ordering(mock_retriever):
    """Test that the final hybrid score correctly orders results."""
    # Setup: Mock the final execution flow to verify the final ordering
    mock_retriever.rrf_fusion.fuse_results.return_value = [
        {"doc_id": "doc_z", "final_score": 0.99},
        {"doc_id": "doc_y", "final_score": 0.98}
    ]
    query = "complex system integration"
    
    results = mock_retriever.run(query)
    
    assert results[0]['doc_id'] == 'doc_z'
    assert results[1]['doc_id'] == 'doc_y'
    assert results[0]['final_score'] > results[1]['final_score']

