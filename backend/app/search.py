from .config import settings

_model = None


def embed(texts: list[str]) -> list[list[float]]:
    """Local 384-dim embeddings (BAAI/bge-small-en-v1.5): no API key, model downloaded once into MODEL_CACHE."""
    global _model
    if _model is None:
        from fastembed import TextEmbedding

        _model = TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=settings.model_cache)
    return [v.tolist() for v in _model.embed(texts)]
