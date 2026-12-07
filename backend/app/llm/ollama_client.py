from time import monotonic

import httpx

from app.core.config import settings
from app.llm.diagnostics import log_generation_failure


class OllamaError(Exception):
    """Raised when Ollama requests fail."""


class OllamaClient:

    def __init__(
        self,
        base_url: str | None = None,
        model: str | None = None,
        timeout: float = 120.0,
    ):
        self.base_url = (
            base_url or settings.ollama_base_url
        ).rstrip("/")

        self.model = model or settings.ollama_model
        self.timeout = timeout

    def generate(
        self,
        prompt: str,
        system_prompt: str | None = None,
        temperature: float = 0.2,
    ) -> str:

        if not prompt or not prompt.strip():
            raise ValueError("Prompt cannot be empty.")

        if not 0 <= temperature <= 2:
            raise ValueError("Temperature must be between 0 and 2.")

        payload = {
            "model": self.model,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": temperature,
            },
        }

        if system_prompt:
            payload["system"] = system_prompt

        started = monotonic()
        try:
            with httpx.Client(timeout=self.timeout) as client:
                response = client.post(
                    f"{self.base_url}/api/generate",
                    json=payload,
                )

                response.raise_for_status()

        except httpx.TimeoutException as exc:
            log_generation_failure("timeout", model=self.model, started=started, exc=exc)
            raise OllamaError("Ollama request timed out.") from exc

        except httpx.HTTPStatusError as exc:
            status = exc.response.status_code
            log_generation_failure(
                "upstream_http", model=self.model, started=started, exc=exc, status=status
            )
            raise OllamaError(f"Ollama returned HTTP {status}.") from exc

        except httpx.DecodingError as exc:
            log_generation_failure(
                "response_decoding", model=self.model, started=started, exc=exc
            )
            raise OllamaError("Ollama returned an invalid response.") from exc

        except httpx.RequestError as exc:
            category = "connection" if isinstance(exc, httpx.ConnectError) else "transport"
            log_generation_failure(category, model=self.model, started=started, exc=exc)
            raise OllamaError("Could not connect to Ollama.") from exc

        except Exception as exc:
            log_generation_failure(
                "internal_error", model=self.model, started=started, exc=exc
            )
            raise

        try:
            data = response.json()
        except (ValueError, RecursionError) as exc:
            log_generation_failure(
                "json_decoding", model=self.model, started=started, exc=exc,
                status=response.status_code,
            )
            raise OllamaError("Ollama returned an invalid response.") from exc

        generated_text = data.get("response") if isinstance(data, dict) else None
        if not isinstance(generated_text, str):
            log_generation_failure(
                "invalid_structure", model=self.model, started=started,
                status=response.status_code,
            )
            raise OllamaError("Ollama returned an invalid response.")

        generated_text = generated_text.strip()
        if not generated_text:
            log_generation_failure(
                "empty_output", model=self.model, started=started,
                status=response.status_code,
            )
            raise OllamaError("Ollama returned an empty response.")
        return generated_text
