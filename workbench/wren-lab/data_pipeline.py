import logging
from typing import List, Dict, Any
import os
from pathlib import Path

# Define a simple structure for the Document object
class Document:
    def __init__(self, path: str, content: str, doc_type: str = None):
        self.path = path
        self.content = content
        self.doc_type = doc_type

    def __repr__(self):
        return f"Document(path='{self.path}', type='{self.doc_type}')"

def validate_document(doc: Document) -> bool:
    """Checks if a Document object adheres to the required schema."""
    if not isinstance(doc, Document):
        logging.error("Validation Error: Input is not a Document object.")
        return False
    if not doc.content or not doc.content.strip():
        logging.error(f"Validation Error: Document at {doc.path} has empty content.")
        return False
    if not doc.doc_type:
        logging.error(f"Validation Error: Document at {doc.path} is missing doc_type.")
        return False
    return True

# Setup logging
ERROR_LOG_FILE = Path("validation_errors.log")
# Ensure the log file is fresh for this run, or append if desired. We'll reconfigure for clarity.
logging.basicConfig(filename=ERROR_LOG_FILE, level=logging.ERROR,
                    format='%(asctime)s - %(levelname)s - %(message)s')

def load_documents(source_path: str) -> List[Document]:
    """
    Reads raw documents from a specified path (e.g., a directory of .txt or .md files),
    parses them into a standardized Document object structure, validates them,
    and returns the list of valid Document objects.

    Args:
        source_path: The path to the directory containing the documents.

    Returns:
        A list of valid Document objects.
    """
    documents: List[Document] = []
    source_dir = Path(source_path)

    if not source_dir.is_dir():
        print(f"Error: Source path '{source_path}' is not a valid directory.")
        return []

    logging.info(f"Starting document loading from: {source_path}")

    # Iterate over all files in the directory
    for file_path in source_dir.iterdir():
        if file_path.is_file() and file_path.suffix in ['.txt', '.md']:
            try:
                # Read content
                content = file_path.read_text(encoding='utf-8')
                doc_type = file_path.suffix[1:].upper() # 'txt' -> 'TXT', 'md' -> 'MD'
                
                # Parse into Document object
                doc = Document(
                    path=str(file_path.resolve()),
                    content=content,
                    doc_type=doc_type
                )
                
                # --- Schema Validation ---
                if validate_document(doc):
                    documents.append(doc)
                    logging.info(f"Successfully loaded and validated: {file_path.name}")
                else:
                    # Errors are already logged inside validate_document
                    logging.error(f"Skipping document: {file_path.name} due to validation failure.")

            except IOError as e:
                logging.error(f"I/O Error reading file {file_path.name}: {e}")
            except Exception as e:
                logging.error(f"Unexpected error parsing file {file_path.name}: {e}")

    logging.info(f"Finished loading. Total documents loaded: {len(documents)}. Errors logged to {ERROR_LOG_FILE.name}")
    return documents