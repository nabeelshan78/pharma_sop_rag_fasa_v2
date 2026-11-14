from llama_index.llms.ollama import Ollama
from llama_index.core import Settings
from src.config import CFG
from src.auth.database import get_config

class LLMGenerator:
    """
    Configures the Large Language Model (Brain) using Local Ollama
    """
    @staticmethod
    def configure_llm():
        db_model = get_config("active_model")
        model_name = db_model if db_model else CFG.DEFAULT_LLM_MODEL
        
        temp_str = get_config("llm_temperature")
        temperature = float(temp_str) if temp_str is not None else float(CFG.LLM_TEMPERATURE)
        
        ctx_str = get_config("llm_context_window")
        context_window = int(ctx_str) if ctx_str is not None else int(CFG.LLM_CONTEXT_WINDOW)
        
        url = CFG.OLLAMA_URL
        try:
            print(f"Connecting to Ollama ({model_name}) at {url}...")
            llm = Ollama(
                model=model_name,
                base_url=url,
                temperature=temperature,
                request_timeout=CFG.LLM_REQUEST_TIMEOUT,
                context_window=context_window,
                additional_kwargs={"num_ctx": context_window}
            )
            Settings.llm = llm
            print(f">>>>>>>>>>>>>>>>>>>>>>>>>     Global LLM Configured: Ollama ({model_name})")
            return llm
        except Exception as e:
            print(f"LLM Setup failed: {e}")
            raise e