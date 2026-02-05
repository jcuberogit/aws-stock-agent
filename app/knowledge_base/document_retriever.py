"""
Knowledge Base with Document Retrieval for Amazon Financial Documents.
Uses vector store for semantic search over financial reports.
"""

import os
from typing import List, Optional
from pathlib import Path

from langchain_community.document_loaders import PyPDFLoader
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_community.vectorstores import FAISS
from langchain_aws import BedrockEmbeddings
from langchain_core.tools import tool
from langchain_core.documents import Document


AMAZON_DOCUMENTS = [
    {
        "name": "Amazon 2024 Annual Report",
        "url": "https://s2.q4cdn.com/299287126/files/doc_financials/2025/ar/Amazon-2024-Annual-Report.pdf",
        "local_path": "docs/Amazon-2024-Annual-Report.pdf",
    },
    {
        "name": "Amazon Q3 2025 Earnings Release",
        "url": "https://s2.q4cdn.com/299287126/files/doc_financials/2025/q3/AMZN-Q3-2025-Earnings-Release.pdf",
        "local_path": "docs/AMZN-Q3-2025-Earnings-Release.pdf",
    },
    {
        "name": "Amazon Q2 2025 Earnings Release",
        "url": "https://s2.q4cdn.com/299287126/files/doc_financials/2025/q2/AMZN-Q2-2025-Earnings-Release.pdf",
        "local_path": "docs/AMZN-Q2-2025-Earnings-Release.pdf",
    },
]


class AmazonKnowledgeBase:
    """Knowledge base for Amazon financial documents with vector search capabilities."""
    
    def __init__(
        self,
        docs_dir: str = "docs",
        vector_store_path: str = "vector_store",
        chunk_size: int = 1000,
        chunk_overlap: int = 200,
    ):
        self.docs_dir = Path(docs_dir)
        self.vector_store_path = Path(vector_store_path)
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        # AWS Bedrock Titan embeddings - no external API keys needed
        self.embeddings = BedrockEmbeddings(
            model_id=os.getenv("BEDROCK_EMBEDDING_MODEL", "amazon.titan-embed-text-v2:0"),
            region_name=os.getenv("AWS_REGION", "us-east-1"),
        )
        self.vector_store: Optional[FAISS] = None
        self.text_splitter = RecursiveCharacterTextSplitter(
            chunk_size=chunk_size,
            chunk_overlap=chunk_overlap,
            length_function=len,
            separators=["\n\n", "\n", ". ", " ", ""],
        )
    
    def download_documents(self) -> List[str]:
        """Download Amazon financial documents if not present locally."""
        import requests
        
        self.docs_dir.mkdir(parents=True, exist_ok=True)
        downloaded = []
        
        for doc in AMAZON_DOCUMENTS:
            local_path = self.docs_dir / Path(doc["local_path"]).name
            if not local_path.exists():
                print(f"Downloading {doc['name']}...")
                try:
                    response = requests.get(doc["url"], timeout=60)
                    response.raise_for_status()
                    local_path.write_bytes(response.content)
                    downloaded.append(str(local_path))
                    print(f"  Saved to {local_path}")
                except Exception as e:
                    print(f"  Error downloading {doc['name']}: {e}")
            else:
                print(f"Document already exists: {local_path}")
                downloaded.append(str(local_path))
        
        return downloaded
    
    def load_and_process_documents(self) -> List[Document]:
        """Load PDF documents and split into chunks."""
        all_documents = []
        
        for pdf_file in self.docs_dir.glob("*.pdf"):
            print(f"Processing {pdf_file.name}...")
            try:
                loader = PyPDFLoader(str(pdf_file))
                documents = loader.load()
                
                for doc in documents:
                    doc.metadata["source"] = pdf_file.name
                    doc.metadata["document_type"] = "financial_report"
                    if "Annual-Report" in pdf_file.name:
                        doc.metadata["report_type"] = "annual_report"
                        doc.metadata["year"] = "2024"
                    elif "Q3" in pdf_file.name:
                        doc.metadata["report_type"] = "quarterly_earnings"
                        doc.metadata["quarter"] = "Q3 2025"
                    elif "Q2" in pdf_file.name:
                        doc.metadata["report_type"] = "quarterly_earnings"
                        doc.metadata["quarter"] = "Q2 2025"
                
                chunks = self.text_splitter.split_documents(documents)
                all_documents.extend(chunks)
                print(f"  Created {len(chunks)} chunks from {pdf_file.name}")
                
            except Exception as e:
                print(f"  Error processing {pdf_file.name}: {e}")
        
        return all_documents
    
    def build_vector_store(self, documents: List[Document]) -> FAISS:
        """Build FAISS vector store from documents."""
        print("Building vector store...")
        self.vector_store = FAISS.from_documents(documents, self.embeddings)
        return self.vector_store
    
    def save_vector_store(self):
        """Save vector store to disk."""
        if self.vector_store:
            self.vector_store_path.mkdir(parents=True, exist_ok=True)
            self.vector_store.save_local(str(self.vector_store_path))
            print(f"Vector store saved to {self.vector_store_path}")
    
    def load_vector_store(self) -> Optional[FAISS]:
        """Load vector store from disk."""
        if self.vector_store_path.exists():
            self.vector_store = FAISS.load_local(
                str(self.vector_store_path),
                self.embeddings,
                allow_dangerous_deserialization=True,
            )
            print(f"Vector store loaded from {self.vector_store_path}")
            return self.vector_store
        return None
    
    def initialize(self, force_rebuild: bool = False) -> FAISS:
        """Initialize the knowledge base: download docs, process, and build vector store."""
        if not force_rebuild and self.vector_store_path.exists():
            self.load_vector_store()
            if self.vector_store:
                return self.vector_store
        
        self.download_documents()
        documents = self.load_and_process_documents()
        
        if documents:
            self.build_vector_store(documents)
            self.save_vector_store()
        else:
            raise ValueError("No documents were processed. Cannot build knowledge base.")
        
        return self.vector_store
    
    def search(self, query: str, k: int = 5) -> List[Document]:
        """Search the knowledge base for relevant documents."""
        if not self.vector_store:
            self.initialize()
        
        return self.vector_store.similarity_search(query, k=k)
    
    def search_with_scores(self, query: str, k: int = 5) -> List[tuple]:
        """Search with relevance scores."""
        if not self.vector_store:
            self.initialize()
        
        return self.vector_store.similarity_search_with_score(query, k=k)


_knowledge_base: Optional[AmazonKnowledgeBase] = None


def get_knowledge_base() -> AmazonKnowledgeBase:
    """Get or create the singleton knowledge base instance."""
    global _knowledge_base
    if _knowledge_base is None:
        _knowledge_base = AmazonKnowledgeBase()
        _knowledge_base.initialize()
    return _knowledge_base


@tool
def search_amazon_documents(query: str, num_results: int = 5) -> dict:
    """
    Search Amazon's financial documents (Annual Report 2024, Q2/Q3 2025 Earnings) for relevant information.
    
    Use this tool to find information about Amazon's business, financials, AI initiatives, 
    office space, analyst predictions, revenue, and other company-specific data.
    
    Args:
        query: The search query describing what information you're looking for
        num_results: Number of relevant document chunks to return (default: 5)
    
    Returns:
        Dictionary containing:
        - query: The original search query
        - num_results: Number of results returned
        - results: List of relevant document excerpts with metadata
    """
    try:
        kb = get_knowledge_base()
        results = kb.search_with_scores(query, k=num_results)
        
        formatted_results = []
        for doc, score in results:
            formatted_results.append({
                "content": doc.page_content,
                "source": doc.metadata.get("source", "unknown"),
                "page": doc.metadata.get("page", "unknown"),
                "report_type": doc.metadata.get("report_type", "unknown"),
                "relevance_score": round(float(score), 4),
            })
        
        return {
            "query": query,
            "num_results": len(formatted_results),
            "results": formatted_results,
        }
        
    except Exception as e:
        return {
            "query": query,
            "error": str(e),
            "results": [],
        }
