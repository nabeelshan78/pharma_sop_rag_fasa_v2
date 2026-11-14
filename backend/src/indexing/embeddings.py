import os
from llama_index.embeddings.ollama import OllamaEmbedding
from llama_index.core import Settings
from src.config import CFG

class EmbeddingManager:
    """
    Manages the Local Ollama Embedding Model.
    """
    
    @staticmethod #ollama pull nomic-embed-text-v2-moe / nomic-embed-text
    def get_embedding_model(model_name: str = "nomic-embed-text-v2-moe") -> OllamaEmbedding:
        """
        Instantiates the Ollama Embedding model.
        Default is 'nomic-embed-text' (768 dimensions).
        """
        try:
            print(f"Connecting to Ollama ({CFG.EMBED_MODEL_NAME}) at {CFG.OLLAMA_URL}...")
            embed_model = OllamaEmbedding(
                model_name=CFG.EMBED_MODEL_NAME,
                base_url=CFG.OLLAMA_URL,
                ollama_additional_kwargs={"mirostat": 0},
            )
            return embed_model
        except Exception as e:
            print(f"Failed to instantiate Ollama Embeddings: {e}")
            raise e

    @classmethod
    def configure_global_settings(cls):
        """
        Sets the Global LlamaIndex Settings. Call this ONCE at app startup.
        """
        try:
            model = cls.get_embedding_model()
            Settings.embed_model = model
            print(f">>>>>>>>>>>>>>>>>>>>>>>>>     Global Embeddings Configured: Ollama ({model.model_name})")
        except Exception as e:
            print("Failed to configure global embedding settings.")
            raise e




# # --- SELF TEST ---
# if __name__ == "__main__":
#     print("--- Testing Ollama Connection ---")
#     try:
#         # 1. Configure
#         EmbeddingManager.configure_global_settings()
        
#         # 2. Test Generation
#         test_text = "Standard Operating Procedure for Quality Assurance."
#         embedding = Settings.embed_model.get_text_embedding(test_text)
        
#         print(f"✅ Success! Generated embedding vector.")
#         print(f"Dimensions: {len(embedding)} (Should be 768 for nomic-embed-text)")
#         print(f"Sample: {embedding[:5]}...")
        
#     except Exception as e:
#         print(f"❌ Test Failed: {e}")
#         print("Tip: Is Ollama running? Run 'ollama serve' in a separate terminal.")