from unittest.mock import patch

import httpx
import pytest

from app.llm.ollama_client import OllamaClient, OllamaError


def test_generate_success():
    client = OllamaClient()

    mock_response = httpx.Response(
        200,
        json={
            "response": "  RAG combines retrieval and generation.\n",
            "done": True,
            "eval_count": 7,
        },
        request=httpx.Request("POST", "http://localhost:11434/api/generate"),
    )

    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.return_value = (
            mock_response
        )

        result = client.generate(
            prompt="Explain RAG.",
            system_prompt="You are a research assistant.",
        )

    assert result == "RAG combines retrieval and generation."


def test_empty_prompt_is_rejected():
    client = OllamaClient()

    with pytest.raises(ValueError):
        client.generate("   ")


def test_invalid_temperature_is_rejected():
    client = OllamaClient()

    with pytest.raises(ValueError):
        client.generate("Explain RAG.", temperature=3)


def test_connection_failure():
    client = OllamaClient()

    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.side_effect = (
            httpx.ConnectError("Connection refused")
        )

        with pytest.raises(OllamaError, match="Could not connect"):
            client.generate("Explain RAG.")


@pytest.mark.parametrize(
    ("body", "message", "category"),
    [
        (b"<html>bad gateway</html>", "invalid response", "json_decoding"),
        (b"\xff", "invalid response", "json_decoding"),
        (b"[]", "invalid response", "invalid_structure"),
        (b"null", "invalid response", "invalid_structure"),
        (b'"text"', "invalid response", "invalid_structure"),
        (b"{}", "invalid response", "invalid_structure"),
        (b'{"response": null}', "invalid response", "invalid_structure"),
        (b'{"response": 42}', "invalid response", "invalid_structure"),
        (b'{"response": {"text": "nested"}}', "invalid response", "invalid_structure"),
        (b'{"response": ""}', "empty response", "empty_output"),
        (b'{"response": "   "}', "empty response", "empty_output"),
    ],
)
def test_generate_rejects_invalid_upstream_output(body, message, category, caplog):
    response = httpx.Response(
        200, content=body, request=httpx.Request("POST", "http://localhost/api/generate")
    )
    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.return_value = response
        with pytest.raises(OllamaError, match=message):
            OllamaClient().generate("Synthetic question")

    assert f"category={category}" in caplog.text
    assert "upstream_status=200" in caplog.text
    assert "Synthetic question" not in caplog.text
    assert "bad gateway" not in caplog.text


@pytest.mark.parametrize(
    ("fault", "category", "message"),
    [
        (httpx.ConnectError, "connection", "Could not connect"),
        (httpx.ConnectTimeout, "timeout", "timed out"),
        (httpx.ReadTimeout, "timeout", "timed out"),
        (httpx.RemoteProtocolError, "transport", "Could not connect"),
        (httpx.DecodingError, "response_decoding", "invalid response"),
    ],
)
def test_generate_sanitizes_transport_failure(fault, category, message, caplog):
    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.side_effect = fault(
            "synthetic-sensitive-upstream-detail"
        )
        with pytest.raises(OllamaError, match=message) as error:
            OllamaClient(model="qwen2.5:3b").generate("Synthetic question")

    assert "synthetic-sensitive-upstream-detail" not in str(error.value)
    assert "synthetic-sensitive-upstream-detail" not in caplog.text
    assert f"category={category}" in caplog.text
    assert f"exception={fault.__name__}" in caplog.text
    assert "attempt_id=" in caplog.text
    assert "elapsed_ms=" in caplog.text
    assert "model='qwen2.5:3b'" in caplog.text


def test_generate_classifies_upstream_http_error_without_parsing_body(caplog):
    response = httpx.Response(
        503,
        text="synthetic-sensitive-upstream-body",
        request=httpx.Request("POST", "http://localhost/api/generate"),
    )
    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.return_value = response
        with pytest.raises(OllamaError, match="Ollama returned HTTP 503"):
            OllamaClient().generate("Synthetic question")

    assert "category=upstream_http" in caplog.text
    assert "upstream_status=503" in caplog.text
    assert "synthetic-sensitive-upstream-body" not in caplog.text


def test_generate_does_not_reclassify_unexpected_programming_error(caplog):
    with patch("app.llm.ollama_client.httpx.Client") as mock_client:
        mock_client.return_value.__enter__.return_value.post.side_effect = ValueError(
            "synthetic internal detail"
        )
        with pytest.raises(ValueError, match="synthetic internal detail"):
            OllamaClient().generate("Synthetic question")

    assert "category=internal_error exception=ValueError" in caplog.text
    assert "synthetic internal detail" not in caplog.text
