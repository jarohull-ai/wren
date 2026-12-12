import time
import concurrent.futures
import random
import os

# --- Mocking the MemoryIndexer for demonstration purposes ---
# In a real scenario, this class would be imported from another module.
class MemoryIndexer:
    """Mock class simulating the ingestion service."""
    def ingest(self, document_size_kb: int) -> float:
        """Simulates the time taken to ingest a document."""
        # Simulate processing time proportional to document size
        # Small: 0.01s, Medium: 0.05s, Large: 0.1s
        if document_size_kb < 100:
            processing_time = 0.01
        elif document_size_kb < 500:
            processing_time = 0.05
        else:
            processing_time = 0.1
        
        time.sleep(processing_time)
        return document_size_kb

# --- Benchmark Configuration ---
NUM_CONCURRENT_TASKS = 10
DOCUMENT_SIZES = {
    "small": 50,     # KB
    "medium": 300,   # KB
    "large": 1000    # KB
}
DOCUMENT_TYPE_MAP = {
    "small": 3,
    "medium": 3,
    "large": 3
}

def run_benchmark(indexer: MemoryIndexer):
    """Runs the performance benchmark."""
    print("--- Starting Ingestion Benchmark ---")
    
    # 1. Prepare the tasks list
    tasks = []
    for doc_type, size in DOCUMENT_SIZES.items():
        for _ in range(DOCUMENT_TYPE_MAP[doc_type]):
            tasks.append(size)
    
    if not tasks:
        print("No tasks to run.")
        return

    print(f"Prepared {len(tasks)} ingestion tasks.")
    print(f"Simulating {NUM_CONCURRENT_TASKS} concurrent ingestion tasks.")
    
    start_time = time.time()
    
    # 2. Execute concurrent tasks
    processed_count = 0
    with concurrent.futures.ThreadPoolExecutor(max_workers=NUM_CONCURRENT_TASKS) as executor:
        # Submit tasks to the executor
        future_to_size = {executor.submit(indexer.ingest, size): size for size in tasks}
        
        # Wait for all tasks to complete and count results
        for future in concurrent.futures.as_completed(future_to_size):
            try:
                size = future_to_size[future]
                # In a real scenario, you might process the return value here
                _ = future.result() 
                processed_count += 1
            except Exception as exc:
                print(f"Task generated an exception: {exc}")

    end_time = time.time()
    total_time = end_time - start_time
    
    # 3. Calculate Metrics
    print("\n--- Benchmark Results ---")
    print(f"Total tasks submitted: {len(tasks)}")
    print(f"Total tasks processed successfully: {processed_count}")
    print(f"Total time taken: {total_time:.4f} seconds")
    
    if total_time > 0:
        throughput = processed_count / total_time
        print(f"Average Throughput: {throughput:.2f} documents/second")
    else:
        print("Total time was zero, throughput calculation skipped.")

if __name__ == "__main__":
    # Initialize the indexer (this should be done once per benchmark run)
    indexer = MemoryIndexer()
    run_benchmark(indexer)