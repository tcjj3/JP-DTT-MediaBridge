from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, TYPE_CHECKING

import httpx
import numpy as np

if TYPE_CHECKING:
    from app.config import Settings


class SemanticSearchUnavailable(RuntimeError):
    pass


class SemanticEmbeddingProvider(Protocol):
    provider_id: str
    model_id: str

    async def embed(self, texts: list[str]) -> np.ndarray:
        """Return L2-normalized float32 vectors shaped [n, d]."""
        ...

    def status(self) -> dict:
        ...


def _normalize_rows(values: np.ndarray) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float32)
    if arr.ndim != 2:
        raise ValueError(f"semantic embeddings must be rank-2, got shape={arr.shape}")
    norms = np.linalg.norm(arr, axis=1, keepdims=True)
    norms = np.maximum(norms, 1e-12)
    return (arr / norms).astype(np.float32, copy=False)


@dataclass
class OpenAICompatibleEmbeddingProvider:
    base_url: str
    model_id: str
    api_key: str | None = None
    timeout_seconds: float = 30.0
    provider_id: str = "openai-compatible-embeddings"

    async def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload = {"model": self.model_id, "input": texts}
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                response = await client.post(f"{self.base_url.rstrip('/')}/embeddings", headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
            rows = sorted(data.get("data") or [], key=lambda item: int(item.get("index", 0)))
            vectors = [item.get("embedding") for item in rows]
            if len(vectors) != len(texts) or any(not isinstance(v, list) for v in vectors):
                raise ValueError("embedding response did not contain one vector per input")
            return _normalize_rows(np.asarray(vectors, dtype=np.float32))
        except Exception as exc:
            raise SemanticSearchUnavailable(
                f"{self.provider_id} failed: {type(exc).__name__}: {exc}"
            ) from exc

    def status(self) -> dict:
        return {
            "available": True,
            "provider": self.provider_id,
            "model": self.model_id,
            "remote": True,
            "multilingual": "model-dependent",
        }


class TransformersMeanPoolingEmbeddingProvider:
    provider_id = "transformers-mean-pooling"

    def __init__(self, model_id: str, *, device: str = "auto", batch_size: int = 32) -> None:
        self.model_id = model_id
        self.device_request = device
        self.batch_size = max(1, int(batch_size))
        self._tokenizer = None
        self._model = None
        self._torch = None
        self._device = None
        self._load_lock = asyncio.Lock()
        self._load_error: str | None = None

    async def _ensure_loaded(self) -> None:
        if self._model is not None and self._tokenizer is not None:
            return
        if self._load_error:
            raise SemanticSearchUnavailable(self._load_error)
        async with self._load_lock:
            if self._model is not None and self._tokenizer is not None:
                return
            try:
                import torch
                from transformers import AutoModel, AutoTokenizer

                model_path = Path(self.model_id)
                local_only = model_path.exists()
                tokenizer = await asyncio.to_thread(
                    AutoTokenizer.from_pretrained,
                    self.model_id,
                    local_files_only=local_only,
                )
                model = await asyncio.to_thread(
                    AutoModel.from_pretrained,
                    self.model_id,
                    local_files_only=local_only,
                )
                if self.device_request == "auto":
                    device = "cuda" if torch.cuda.is_available() else "cpu"
                else:
                    device = self.device_request
                model.eval()
                model.to(device)
                self._torch = torch
                self._tokenizer = tokenizer
                self._model = model
                self._device = device
            except Exception as exc:
                self._load_error = f"{self.provider_id} load failed: {type(exc).__name__}: {exc}"
                raise SemanticSearchUnavailable(self._load_error) from exc

    def _embed_sync(self, texts: list[str]) -> np.ndarray:
        torch = self._torch
        tokenizer = self._tokenizer
        model = self._model
        if torch is None or tokenizer is None or model is None:
            raise RuntimeError("semantic model not loaded")
        batches: list[np.ndarray] = []
        with torch.no_grad():
            for start in range(0, len(texts), self.batch_size):
                batch = texts[start:start + self.batch_size]
                encoded = tokenizer(
                    batch,
                    padding=True,
                    truncation=True,
                    max_length=512,
                    return_tensors="pt",
                )
                encoded = {key: value.to(self._device) for key, value in encoded.items()}
                output = model(**encoded)
                hidden = output.last_hidden_state
                mask = encoded["attention_mask"].unsqueeze(-1).to(hidden.dtype)
                pooled = (hidden * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1e-6)
                pooled = torch.nn.functional.normalize(pooled, p=2, dim=1)
                batches.append(pooled.detach().float().cpu().numpy())
        return np.concatenate(batches, axis=0).astype(np.float32, copy=False)

    async def embed(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, 0), dtype=np.float32)
        await self._ensure_loaded()
        try:
            return _normalize_rows(await asyncio.to_thread(self._embed_sync, texts))
        except SemanticSearchUnavailable:
            raise
        except Exception as exc:
            raise SemanticSearchUnavailable(
                f"{self.provider_id} inference failed: {type(exc).__name__}: {exc}"
            ) from exc

    def status(self) -> dict:
        configured = bool(self.model_id)
        return {
            "available": configured and self._load_error is None,
            "provider": self.provider_id,
            "model": self.model_id,
            "remote": False,
            "device": self._device or self.device_request,
            "loaded": self._model is not None,
            "load_error": self._load_error,
            "multilingual": "model-dependent",
        }


def build_semantic_provider(settings: "Settings") -> SemanticEmbeddingProvider | None:
    if not settings.corpus_semantic_enabled:
        return None
    requested = str(settings.corpus_semantic_provider or "auto").strip().lower()

    remote_ready = bool(settings.corpus_semantic_remote_base_url and settings.corpus_semantic_remote_model)
    local_model = settings.corpus_semantic_local_model
    local_ready = bool(local_model)

    if requested in {"auto", "remote", "openai", "openai-compatible"} and remote_ready:
        return OpenAICompatibleEmbeddingProvider(
            base_url=str(settings.corpus_semantic_remote_base_url),
            model_id=str(settings.corpus_semantic_remote_model),
            api_key=settings.corpus_semantic_remote_api_key,
            timeout_seconds=max(5.0, float(settings.translation_timeout_seconds) * 4.0),
        )
    if requested in {"auto", "local", "transformers"} and local_ready:
        return TransformersMeanPoolingEmbeddingProvider(
            str(local_model),
            device=settings.corpus_semantic_device,
            batch_size=settings.corpus_semantic_batch_size,
        )
    if requested not in {"auto", "none", "off", "disabled", "remote", "openai", "openai-compatible", "local", "transformers"}:
        raise ValueError(f"Unknown JP_DTT_CORPUS_SEMANTIC_PROVIDER={requested!r}")
    return None


def semantic_configuration_status(settings: "Settings", provider: SemanticEmbeddingProvider | None) -> dict:
    if provider is not None:
        return provider.status()
    return {
        "available": False,
        "provider": None,
        "model": None,
        "enabled": bool(settings.corpus_semantic_enabled),
        "reason": (
            "semantic search is enabled but no embedding provider is configured"
            if settings.corpus_semantic_enabled
            else "semantic search is disabled"
        ),
        "configuration": {
            "remote": "JP_DTT_CORPUS_SEMANTIC_REMOTE_BASE_URL + JP_DTT_CORPUS_SEMANTIC_REMOTE_MODEL",
            "local": "JP_DTT_CORPUS_SEMANTIC_LOCAL_MODEL",
        },
    }
