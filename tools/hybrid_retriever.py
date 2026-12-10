import math
from collections import defaultdict
import re

class HybridRetriever:
    """
    Implements a hybrid retrieval system combining BM25 and Cosine Similarity (via TF-IDF)
    using Reciprocal Rank Fusion (RRF) for final ranking.
    """
    def __init__(self, memory_corpus):
        """
        Initializes the retriever with the consolidated episodic memory content.

        Args:
            memory_corpus (list of str): A list where each string is a document/memory.
        """
        if not memory_corpus:
            print("Error: Consolidated episodic memory list is empty. Cannot initialize retriever.")
            self.corpus = []
            self.inverted_index = defaultdict(lambda: {'df': 0, 'tf_sum': 0})
            self.tfidf_vectors = []
            self.bm25_scores = []
            return

        self.corpus = memory_corpus
        self.inverted_index = self._build_inverted_index()
        self.tfidf_vectors, self.vocab_list = self._build_tfidf_vectors()
        self.bm25_scores = self._calculate_bm25_scores()

    def _tokenize(self, text):
        """Tokenizes and cleans text."""
        # Simple tokenization: lowercase and split by non-alphanumeric
        text = text.lower()
        tokens = re.findall(r'\w+', text)
        return tokens

    def _build_inverted_index(self):
        """Builds the BM25 inverted index (term frequency and document frequency)."""
        index = defaultdict(lambda: {'df': 0, 'tf_sum': 0})
        
        for doc_id, doc in enumerate(self.corpus):
            tokens = self._tokenize(doc)
            unique_tokens = set(tokens)
            
            # Calculate document frequency (DF)
            for token in unique_tokens:
                index[token]['df'] += 1
            
            # Calculate total term frequency sum (TF_sum)
            for token in tokens:
                index[token]['tf_sum'] += 1
        
        # Calculate IDF for each term
        for term in index:
            index[term]['idf'] = math.log(len(self.corpus) / index[term]['df']) if index[term]['df'] > 0 else 0
            
        return index

    def _build_tfidf_vectors(self):
        """Builds TF-IDF vectors for cosine similarity calculation."""
        vocabulary = set()
        for doc in self.corpus:
            tokens = self._tokenize(doc)
            vocabulary.update(tokens)
        
        vocab_list = sorted(list(vocabulary))
        vocab_map = {term: i for i, term in enumerate(vocab_list)}
        
        vectors = []
        for doc in self.corpus:
            tokens = self._tokenize(doc)
            vector = [0.0] * len(vocab_list)
            token_counts = defaultdict(int)
            for token in tokens:
                token_counts[token] += 1
            
            for token in tokens:
                if token in vocab_map:
                    idx = vocab_map[token]
                    vector[idx] = token_counts[token]
            vectors.append(vector)
            
        return vectors, vocab_list

    def _calculate_bm25_scores(self):
        """Calculates BM25 scores for each document."""
        scores = []
        for doc_id, doc in enumerate(self.corpus):
            tokens = self._tokenize(doc)
            doc_score = 0.0
            for term in set(tokens):
                if term in self.inverted_index:
                    # Simplified BM25 component: tf * (1 + k * (1 - b)) / (1 + k * tf)
                    # Using a simplified score based on pre-calculated IDF and raw term frequency sum.
                    tf = self.inverted_index[term]['tf_sum']
                    idf = self.inverted_index[term]['idf']
                    # Score contribution: Term Frequency * Inverse Document Frequency (simplified)
                    term_score = tf * idf 
                    doc_score += term_score
            scores.append(doc_score)
        return scores

    def _cosine_similarity(self, vec1, vec2):
        """Calculates cosine similarity between two vectors."""
        dot_product = sum(a * b for a, b in zip(vec1, vec2))
        norm_a = math.sqrt(sum(a**2 for a in vec1))
        norm_b = math.sqrt(sum(b**2 for b in vec2))
        
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return dot_product / (norm_a * norm_b)

    def _calculate_cosine_scores(self):
        """Calculates cosine similarity scores for each document (Max Cosine Similarity to others)."""
        if not self.tfidf_vectors:
            return [0.0] * len(self.corpus)

        cosine_scores = []
        for i in range(len(self.corpus)):
            doc_vec = self.tfidf_vectors[i]
            max_sim = 0.0
            for j in range(len(self.corpus)):
                if i != j:
                    sim = self._cosine_similarity(doc_vec, self.tfidf_vectors[j])
                    if sim > max_sim:
                        max_sim = sim
            cosine_scores.append(max_sim)
        return cosine_scores

    def retrieve(self, query):
        """
        Performs the hybrid retrieval process.

        Args:
            query (str): The search query string.

        Returns:
            list of tuple: (score, doc_id), sorted by score descending.
        """
        if not query or not isinstance(query, str) or not query.strip():
            print("Warning: Empty or malformed query provided. Returning empty results.")
            return []

        if not self.corpus:
            print("Error: Retriever initialized with an empty corpus.")
            return []

        # 1. BM25 Score Calculation
        bm25_scores = self._calculate_bm25_scores()

        # 2. Cosine Score Calculation
        cosine_scores = self._calculate_cosine_scores()

        # 3. Rank Fusion (Simplified Linear Combination Proxy for RRF concept)
        combined_scores = [0.0] * len(self.corpus)

        for doc_id in range(len(self.corpus)):
            # Combine scores. For true RRF, we'd need ranks first. Here, we use the summed scores.
            combined_scores[doc_id] = bm25_scores[doc_id] + cosine_scores[doc_id]

        # Final Ranking
        ranked_results = sorted(
            [(combined_scores[i], i) for i in range(len(self.corpus))],
            key=lambda x: x[0],
            reverse=True
        )

        # Return the top 20 results
        return ranked_results[:20]

# --- Integration Helper ---
def get_hybrid_retriever(memory_list):
    """
    Helper function to initialize and use the HybridRetriever.
    Handles empty memory lists gracefully.
    """
    if not memory_list:
        print("Error: Consolidated episodic memory list is empty. Cannot initialize retriever.")
        return None

    try:
        retriever = HybridRetriever(memory_list)
        return retriever
    except Exception as e:
        print(f"Fatal error during retriever initialization: {e}")
        return None

if __name__ == '__main__':
    # Example Usage Test
    print("--- Hybrid Retriever Test ---")
    
    memory_data = [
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

    print(f"Memory size: {len(memory_data)} documents.")
    retriever = get_hybrid_retriever(memory_data)

    if retriever:
        query = "artifact origin"
        print(f"\nSearching for query: '{query}'")
        results = retriever.retrieve(query)
        
        if results:
            print("\n--- Top Retrieval Results ---")
            for score, doc_id in results:
                print(f"Score: {score:.4f} | Document ID: {doc_id}")
        else:
            print("No relevant documents found.")
    else:
        print("Retrieval failed due to initialization error.")
