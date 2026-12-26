"""Camada de acesso aos modelos de IA.

Um único formato interno de mensagem serve para todos os provedores:

    {"role": "system" | "user" | "assistant" | "tool", "content": str, ...}

Para chamadas de ferramenta:
    assistant: {"role": "assistant", "content": "", "tool_calls": [
                   {"id": ..., "name": ..., "arguments": {...}}]}
    tool:      {"role": "tool", "tool_call_id": ..., "name": ..., "content": "..."}
"""

from __future__ import annotations

import base64
import json
import os
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import requests


class LLMError(Exception):
    """Erro amigável para mostrar na interface."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class Reply:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    raw: dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------


def _as_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        parts = []
        for item in value:
            if isinstance(item, str):
                parts.append(item)
            elif isinstance(item, dict) and item.get("type") == "text":
                parts.append(str(item.get("text", "")))
            elif isinstance(item, dict) and "text" in item:
                parts.append(str(item["text"]))
        return "".join(parts)
    return str(value)


def _parse_arguments(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not raw:
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {"value": parsed}
    except Exception:
        return {"_raw": str(raw)}


def _wait_seconds(response: requests.Response) -> float | None:
    """Quanto falta para o limite liberar, segundo os cabeçalhos (None = não informado)."""
    headers = getattr(response, "headers", None) or {}
    retry_after = headers.get("Retry-After")
    try:
        if retry_after is not None:
            return max(float(retry_after), 0.0)
    except (TypeError, ValueError):
        pass
    reset = headers.get("X-RateLimit-Reset")  # OpenRouter: milissegundos desde 1970
    try:
        if reset is not None:
            return max(float(reset) / 1000.0 - time.time(), 0.0)
    except (TypeError, ValueError):
        pass
    return None


def _friendly_wait(seconds: float) -> str:
    if seconds < 90:
        return f"{int(seconds) + 1} segundos"
    if seconds < 5400:
        return f"{int(seconds // 60) + 1} minutos"
    return f"{seconds / 3600:.1f} horas"


def _error_text(response: requests.Response) -> str:
    status = response.status_code
    try:
        data = response.json()
    except Exception:
        return f"HTTP {status}: {response.text[:400]}"
    error = data.get("error") if isinstance(data, dict) else None
    if isinstance(error, dict):
        message = error.get("message") or json.dumps(error, ensure_ascii=False)
        text = f"HTTP {status}: {message}"
        # OpenRouter esconde o motivo real em metadata (quem bloqueou e por quê). Antes o app
        # mostrava só "Provider returned error" e não dava para saber a causa do 429.
        metadata = error.get("metadata") if isinstance(error.get("metadata"), dict) else {}
        extras = []
        if metadata.get("provider_name"):
            extras.append(f"provedor: {metadata['provider_name']}")
        raw = metadata.get("raw")
        if raw:
            extras.append(str(raw if isinstance(raw, str) else json.dumps(raw, ensure_ascii=False))[:300])
        if metadata.get("reason"):
            extras.append(f"motivo: {metadata['reason']}")
        if extras:
            text += " [" + " | ".join(extras) + "]"
    elif isinstance(error, str):
        text = f"HTTP {status}: {error}"
    else:
        text = f"HTTP {status}: {str(data)[:400]}"

    if status == 429:
        wait = _wait_seconds(response)
        if wait is not None:
            text += f" — libera em ~{_friendly_wait(wait)}."
        if "openrouter" in str(getattr(response, "url", "")).lower():
            text += (
                " Dica: modelos terminados em ':free' têm limite de 20 pedidos/min e 50/dia "
                "(1000/dia com US$ 10 em créditos). Veja o motivo no texto acima: se citar um provedor, "
                "o limite é dele; troque de modelo ou espere."
            )
    return text


def _retry_delay(response: requests.Response, attempt: int) -> float:
    """Espera antes de tentar de novo: respeita Retry-After e cresce a cada tentativa."""
    header = response.headers.get("Retry-After", "")
    try:
        return min(max(float(header), 0.5), 20.0)
    except (TypeError, ValueError):
        return min(1.5 * (2**attempt), 12.0)


def _post(url: str, payload: dict, headers: dict, timeout: int = 180) -> dict:
    """POST com até 3 tentativas em erros temporários (429/5xx), com espera crescente."""
    last_error = ""
    attempts = 3
    for attempt in range(attempts):
        try:
            response = requests.post(url, json=payload, headers=headers, timeout=timeout)
        except requests.exceptions.Timeout as exc:
            raise LLMError("O provedor demorou demais para responder. Tente novamente.") from exc
        except requests.exceptions.ConnectionError as exc:
            raise LLMError(
                f"Não foi possível conectar. Verifique a internet (ou se o servidor local está ligado). Detalhe: {exc}"
            ) from exc
        except requests.exceptions.RequestException as exc:
            raise LLMError(f"Falha na requisição: {exc}") from exc

        if response.status_code < 400:
            try:
                return response.json()
            except Exception as exc:
                raise LLMError("O provedor devolveu uma resposta inválida (não é JSON).") from exc

        last_error = _error_text(response)
        if response.status_code in (429, 500, 502, 503, 504, 529) and attempt < attempts - 1:
            wait = _wait_seconds(response) if response.status_code == 429 else None
            if wait is not None and wait > 20:
                # Limite por minuto/dia: tentar de novo em segundos só gasta mais uma requisição.
                raise LLMError(last_error)
            time.sleep(_retry_delay(response, attempt))
            continue
        raise LLMError(last_error)

    raise LLMError(last_error)


def _get(url: str, headers: dict, timeout: int = 20) -> dict:
    """GET simples usado para descobrir modelos disponíveis."""
    try:
        response = requests.get(url, headers=headers, timeout=timeout)
    except requests.exceptions.Timeout as exc:
        raise LLMError("O provedor demorou demais para listar os modelos.") from exc
    except requests.exceptions.ConnectionError as exc:
        raise LLMError(
            "Não foi possível conectar para listar os modelos. Verifique a internet "
            "(ou se o servidor local está ligado)."
        ) from exc
    except requests.exceptions.RequestException as exc:
        raise LLMError(f"Falha ao listar modelos: {exc}") from exc

    if response.status_code >= 400:
        raise LLMError(_error_text(response))
    try:
        return response.json()
    except Exception as exc:
        raise LLMError("O provedor devolveu uma resposta inválida ao listar modelos.") from exc


# ---------------------------------------------------------------------------
# API pública
# ---------------------------------------------------------------------------


def chat(
    provider: dict[str, Any],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None = None,
    temperature: float = 0.4,
    max_tokens: int = 4096,
) -> Reply:
    kind = provider.get("kind", "openai")
    if kind == "anthropic":
        return _chat_anthropic(provider, messages, tools, temperature, max_tokens)
    if kind == "gemini":
        return _chat_gemini(provider, messages, tools, temperature, max_tokens)
    if kind == "opencode":
        return _chat_opencode(provider, messages, tools, max_tokens)
    return _chat_openai(provider, messages, tools, temperature, max_tokens)


_PREFERRED_MODEL_PREFIXES = (
    "openai/",
    "anthropic/",
    "google/",
    "meta-llama/",
    "mistralai/",
    "deepseek/",
    "qwen/",
)


def _model_sort_key(name: str) -> tuple[int, str]:
    lowered = name.lower()
    for rank, prefix in enumerate(_PREFERRED_MODEL_PREFIXES):
        if lowered.startswith(prefix):
            return (rank, lowered)
    return (len(_PREFERRED_MODEL_PREFIXES), lowered)


def list_models(provider: dict[str, Any]) -> list[str]:
    """Consulta a API do provedor e devolve os IDs de modelos disponíveis.

    Funciona com OpenRouter, Ollama, LM Studio, OpenAI e qualquer endpoint
    compatível que exponha ``GET /models``.
    """
    kind = provider.get("kind", "openai")
    provider_id = (provider.get("id") or "").strip().lower()
    base_url = (provider.get("base_url") or "").strip().rstrip("/")
    api_key = provider.get("api_key") or ""
    headers = {"Content-Type": "application/json"}

    names: list[str] = []
    if provider_id == "ollama" or (kind == "openai" and ":11434" in base_url):
        url = base_url.removesuffix("/v1") + "/api/tags"
        data = _get(url, headers)
        for item in data.get("models") or []:
            name = item.get("name") or item.get("model") if isinstance(item, dict) else None
            if name:
                names.append(str(name))
    elif kind == "anthropic":
        if not api_key:
            raise LLMError("Configure a API key da Anthropic para listar modelos.")
        headers["x-api-key"] = api_key
        headers["anthropic-version"] = "2023-06-01"
        data = _get(base_url + "/models", headers)
        for item in data.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                names.append(str(item["id"]))
    elif kind == "gemini":
        if not api_key:
            raise LLMError("Configure a API key do Gemini para listar modelos.")
        headers["x-goog-api-key"] = api_key
        data = _get(base_url + "/models", headers)
        for item in data.get("models") or []:
            if isinstance(item, dict) and item.get("name"):
                names.append(str(item["name"]).removeprefix("models/"))
    elif kind == "opencode":
        base = _opencode_base_url(provider)
        data = _get(base + "/api/model", _opencode_headers(provider), timeout=30)
        for item in data.get("data") or []:
            if not isinstance(item, dict) or item.get("type") not in (None, "chat"):
                continue
            provider_id_op = item.get("providerID") or ""
            model_id = item.get("modelID") or item.get("id") or ""
            if model_id:
                # providerID|modelID identifica o modelo sem ambiguidade.
                names.append(f"{provider_id_op}|{model_id}")
    else:
        if not base_url:
            raise LLMError("Configure a URL base do provedor antes de buscar modelos.")
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        if provider_id == "openrouter":
            headers["HTTP-Referer"] = "https://jarvis.local"
            headers["X-Title"] = "Jarvis"
        data = _get(base_url + "/models", headers)
        for item in data.get("data") or []:
            if isinstance(item, dict) and item.get("id"):
                names.append(str(item["id"]))

    unique = sorted({name.strip() for name in names if name and name.strip()}, key=_model_sort_key)
    if not unique:
        raise LLMError("O provedor não devolveu nenhum modelo disponível.")
    return unique[:1000]


# ---------------------------------------------------------------------------
# OpenAI e compatíveis
# ---------------------------------------------------------------------------


def _to_openai_messages(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result: list[dict[str, Any]] = []
    for m in messages:
        role = m.get("role")
        if role == "tool":
            result.append(
                {
                    "role": "tool",
                    "tool_call_id": m.get("tool_call_id", ""),
                    "content": _as_text(m.get("content")),
                }
            )
        elif role == "assistant" and m.get("tool_calls"):
            result.append(
                {
                    "role": "assistant",
                    "content": _as_text(m.get("content")) or None,
                    "tool_calls": [
                        {
                            "id": tc["id"],
                            "type": "function",
                            "function": {
                                "name": tc["name"],
                                "arguments": json.dumps(tc.get("arguments") or {}, ensure_ascii=False),
                            },
                        }
                        for tc in m["tool_calls"]
                    ],
                }
            )
        else:
            result.append({"role": role or "user", "content": _as_text(m.get("content"))})
    return result


# Modelos que já responderam "não suporto ferramentas": não gasta uma requisição extra tentando de novo.
_NO_TOOLS_MODELS: set[str] = set()
_NO_TOOLS_NOTE = (
    "(Este modelo não suporta ferramentas, então só consigo conversar. Para abrir apps ou mexer "
    "em arquivos, escolha outro modelo em Ajustes.)\n\n"
)


def _chat_openai(provider, messages, tools, temperature, max_tokens) -> Reply:
    base_url = (provider.get("base_url") or "").strip().rstrip("/")
    if not base_url:
        raise LLMError("Configure a URL base do provedor nas configurações.")
    if base_url.endswith("/chat/completions"):
        url = base_url
    else:
        url = base_url + "/chat/completions"

    payload: dict[str, Any] = {
        "model": provider.get("model"),
        "messages": _to_openai_messages(messages),
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    model_key = f"{base_url}|{provider.get('model')}"
    tools_dropped = False
    if tools and model_key in _NO_TOOLS_MODELS:
        tools_dropped = True
    elif tools:
        payload["tools"] = tools
        payload["tool_choice"] = "auto"

    headers = {"Content-Type": "application/json"}
    if provider.get("api_key"):
        headers["Authorization"] = f"Bearer {provider['api_key']}"
    if provider.get("id") == "openrouter":
        headers["HTTP-Referer"] = "https://jarvis.local"
        headers["X-Title"] = "Jarvis"

    try:
        data = _post(url, payload, headers)
    except LLMError as exc:
        # Alguns modelos/servidores recusam parâmetros específicos
        # (o1/o3 usam max_completion_tokens e não aceitam temperature).
        message = str(exc).lower()
        adjusted = False
        if ("max_tokens" in message or "max_completion_tokens" in message) and "max_tokens" in payload:
            payload["max_completion_tokens"] = payload.pop("max_tokens")
            adjusted = True
        if "temperature" in message and "temperature" in payload:
            payload.pop("temperature", None)
            adjusted = True
        if "tool_choice" in message and "tool_choice" in payload:
            payload.pop("tool_choice", None)
            adjusted = True
        # Muitos modelos (sobretudo os grátis do OpenRouter) respondem 404/400 "No endpoints found
        # that support tool use". Antes isso virava um erro; agora o app continua só conversando.
        if "tools" in payload and "tool" in message and any(
            hint in message for hint in ("support", "endpoints found", "not supported", "unsupported")
        ):
            payload.pop("tools", None)
            payload.pop("tool_choice", None)
            _NO_TOOLS_MODELS.add(model_key)
            tools_dropped = True
            adjusted = True
        if not adjusted:
            raise
        data = _post(url, payload, headers)

    choices = data.get("choices") or []
    if not choices:
        raise LLMError(f"Resposta sem conteúdo do provedor: {str(data)[:300]}")
    message = choices[0].get("message") or {}
    text = _as_text(message.get("content"))
    calls: list[ToolCall] = []
    for tc in message.get("tool_calls") or []:
        fn = tc.get("function") or {}
        name = fn.get("name") or ""
        if not name:
            continue
        calls.append(
            ToolCall(
                id=tc.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                name=name,
                arguments=_parse_arguments(fn.get("arguments")),
            )
        )
    if tools_dropped and text and not calls:
        text = _NO_TOOLS_NOTE + text
    return Reply(text=text, tool_calls=calls, raw=data)


# ---------------------------------------------------------------------------
# Anthropic
# ---------------------------------------------------------------------------


def _chat_anthropic(provider, messages, tools, temperature, max_tokens) -> Reply:
    base_url = (provider.get("base_url") or "https://api.anthropic.com/v1").rstrip("/")
    url = base_url + "/messages"
    if not provider.get("api_key"):
        raise LLMError("Configure a API key da Anthropic nas configurações.")

    system_parts = [_as_text(m.get("content")) for m in messages if m.get("role") == "system"]
    system_text = "\n\n".join(p for p in system_parts if p)

    conversation: list[dict[str, Any]] = []

    def push(role: str, blocks: list[dict[str, Any]]) -> None:
        if not blocks:
            return
        if conversation and conversation[-1]["role"] == role:
            conversation[-1]["content"].extend(blocks)
        else:
            conversation.append({"role": role, "content": list(blocks)})

    for m in messages:
        role = m.get("role")
        if role == "system":
            continue
        if role == "tool":
            push(
                "user",
                [
                    {
                        "type": "tool_result",
                        "tool_use_id": m.get("tool_call_id") or "unknown",
                        "content": _as_text(m.get("content")),
                    }
                ],
            )
        elif role == "assistant":
            blocks: list[dict[str, Any]] = []
            text = _as_text(m.get("content"))
            if text:
                blocks.append({"type": "text", "text": text})
            for tc in m.get("tool_calls") or []:
                blocks.append(
                    {
                        "type": "tool_use",
                        "id": tc["id"],
                        "name": tc["name"],
                        "input": tc.get("arguments") or {},
                    }
                )
            if blocks:
                push("assistant", blocks)
        else:
            user_text = _as_text(m.get("content"))
            if user_text.strip():  # a API rejeita bloco de texto vazio com HTTP 400
                push("user", [{"type": "text", "text": user_text}])

    if not conversation:
        conversation.append({"role": "user", "content": [{"type": "text", "text": "Olá"}]})

    payload: dict[str, Any] = {
        "model": provider.get("model"),
        "max_tokens": max_tokens,
        "temperature": temperature,
        "messages": conversation,
    }
    if system_text:
        payload["system"] = system_text
    if tools:
        payload["tools"] = [
            {
                "name": t["name"],
                "description": t.get("description", ""),
                "input_schema": t.get("input_schema") or {"type": "object", "properties": {}},
            }
            for t in tools
        ]

    headers = {
        "x-api-key": provider["api_key"],
        "anthropic-version": "2023-06-01",
        "content-type": "application/json",
    }
    try:
        data = _post(url, payload, headers)
    except LLMError as exc:
        # Alguns modelos novos não aceitam o parâmetro temperature: tenta sem ele.
        if "temperature" in str(exc).lower() and "temperature" in payload:
            payload.pop("temperature", None)
            data = _post(url, payload, headers)
        else:
            raise

    text_parts: list[str] = []
    calls: list[ToolCall] = []
    for block in data.get("content") or []:
        btype = block.get("type")
        if btype == "text":
            text_parts.append(_as_text(block.get("text")))
        elif btype == "tool_use":
            calls.append(
                ToolCall(
                    id=block.get("id") or f"call_{uuid.uuid4().hex[:8]}",
                    name=block.get("name") or "",
                    arguments=_parse_arguments(block.get("input")),
                )
            )
    return Reply(text="".join(text_parts).strip(), tool_calls=calls, raw=data)


# ---------------------------------------------------------------------------
# Gemini
# ---------------------------------------------------------------------------

_GEMINI_TYPES = {
    "object": "OBJECT",
    "string": "STRING",
    "number": "NUMBER",
    "integer": "INTEGER",
    "boolean": "BOOLEAN",
    "array": "ARRAY",
}


def _gemini_schema(schema: Any) -> Any:
    """Converte JSON Schema para o subconjunto aceito pelo Gemini."""
    if isinstance(schema, list):
        return [_gemini_schema(item) for item in schema]
    if not isinstance(schema, dict):
        return schema
    out: dict[str, Any] = {}
    for key, value in schema.items():
        if key == "additionalProperties":
            continue
        if key == "type" and isinstance(value, str):
            out[key] = _GEMINI_TYPES.get(value.lower(), value.upper())
        elif key in ("properties", "items"):
            out[key] = _gemini_schema(value)
        elif key == "required" and not value:
            continue
        else:
            out[key] = _gemini_schema(value) if isinstance(value, (dict, list)) else value
    return out


def _chat_gemini(provider, messages, tools, temperature, max_tokens) -> Reply:
    base_url = (provider.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = (provider.get("model") or "").strip()
    if not model:
        raise LLMError("Escolha um modelo do Gemini nas configurações.")
    if not provider.get("api_key"):
        raise LLMError("Configure a API key do Google Gemini nas configurações.")
    url = f"{base_url}/models/{model}:generateContent"
    headers = {"Content-Type": "application/json", "x-goog-api-key": provider["api_key"]}

    contents: list[dict[str, Any]] = []

    def push(role: str, parts: list[dict[str, Any]]) -> None:
        if not parts:
            return
        if contents and contents[-1]["role"] == role:
            contents[-1]["parts"].extend(parts)
        else:
            contents.append({"role": role, "parts": list(parts)})

    system_parts: list[str] = []
    for m in messages:
        role = m.get("role")
        if role == "system":
            system_parts.append(_as_text(m.get("content")))
        elif role == "tool":
            push(
                "user",
                [
                    {
                        "functionResponse": {
                            "name": m.get("name") or "tool",
                            "response": {"result": _as_text(m.get("content"))},
                        }
                    }
                ],
            )
        elif role == "assistant":
            parts: list[dict[str, Any]] = []
            text = _as_text(m.get("content"))
            if text:
                parts.append({"text": text})
            for tc in m.get("tool_calls") or []:
                parts.append({"functionCall": {"name": tc["name"], "args": tc.get("arguments") or {}}})
            push("model", parts)
        else:
            push("user", [{"text": _as_text(m.get("content"))}])

    if not contents:
        contents.append({"role": "user", "parts": [{"text": "Olá"}]})

    payload: dict[str, Any] = {
        "contents": contents,
        "generationConfig": {"temperature": temperature, "maxOutputTokens": max_tokens},
    }
    system_text = "\n\n".join(p for p in system_parts if p)
    if system_text:
        payload["systemInstruction"] = {"parts": [{"text": system_text}]}
    if tools:
        payload["tools"] = [
            {
                "functionDeclarations": [
                    {
                        "name": t["name"],
                        "description": t.get("description", ""),
                        "parameters": _gemini_schema(t.get("input_schema") or {"type": "object", "properties": {}}),
                    }
                    for t in tools
                ]
            }
        ]

    data = _post(url, payload, headers)

    candidates = data.get("candidates") or []
    if not candidates:
        feedback = data.get("promptFeedback") or {}
        reason = feedback.get("blockReason") or "sem candidatos"
        raise LLMError(f"O Gemini não respondeu ({reason}). Tente reformular a mensagem.")

    content = candidates[0].get("content")
    parts = content.get("parts") or [] if isinstance(content, dict) else []
    text_parts: list[str] = []
    calls: list[ToolCall] = []
    for part in parts:
        if "text" in part:
            text_parts.append(_as_text(part["text"]))
        elif "functionCall" in part:
            fc = part["functionCall"] or {}
            calls.append(
                ToolCall(
                    id=f"call_{uuid.uuid4().hex[:8]}",
                    name=fc.get("name") or "",
                    arguments=_parse_arguments(fc.get("args")),
                )
            )
    return Reply(text="".join(text_parts).strip(), tool_calls=calls, raw=data)


# ---------------------------------------------------------------------------
# OpenCode (API HTTP local)
# ---------------------------------------------------------------------------
# A API do OpenCode não tem /chat/completions nem parâmetro "tools": a geração
# de texto é stateless (POST /api/experimental/generate/text). Para manter o
# laço de ferramentas do Jarvis, montamos um prompt com as ferramentas em JSON
# e pedimos ao modelo que responda também em JSON.

_OPENCODE_MODELS_CACHE: dict[str, tuple[float, list[dict[str, Any]]]] = {}


def _opencode_base_url(provider: dict[str, Any]) -> str:
    """URL do serviço: configurada, descoberta via CLI ou erro amigável."""
    base = (provider.get("base_url") or "").strip().rstrip("/")
    if base:
        return base
    try:
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", "opencode service status"],
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        match = re.search(r"https?://[^\s\"']+", completed.stdout or "")
        if match:
            return match.group(0).rstrip("/")
    except Exception:
        pass
    raise LLMError(
        "Não consegui descobrir a URL do OpenCode. Abra o OpenCode (ou informe a URL "
        "em Configurações → URL base da API) e tente novamente."
    )


def _opencode_headers(provider: dict[str, Any]) -> dict[str, str]:
    """Autenticação usada pelo CLI: Basic opencode:<password> de service.json."""
    headers = {"Content-Type": "application/json"}
    password = ""
    config_home = os.getenv("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    service_file = Path(config_home) / "opencode" / "service.json"
    try:
        password = str(json.loads(service_file.read_text(encoding="utf-8")).get("password") or "")
    except Exception:
        pass
    # Uma chave digitada pelo usuário substitui a senha do arquivo local.
    password = (provider.get("api_key") or "").strip() or password
    if password:
        token = base64.b64encode(f"opencode:{password}".encode("utf-8")).decode("ascii")
        headers["Authorization"] = f"Basic {token}"
    return headers


def _opencode_model_infos(base: str, headers: dict[str, str]) -> list[dict[str, Any]]:
    cached = _OPENCODE_MODELS_CACHE.get(base)
    if cached and time.time() - cached[0] < 60:
        return cached[1]
    data = _get(base + "/api/model", headers, timeout=30)
    infos = [item for item in (data.get("data") or []) if isinstance(item, dict)]
    _OPENCODE_MODELS_CACHE[base] = (time.time(), infos)
    return infos


def _opencode_model_ref(
    provider: dict[str, Any], base: str, headers: dict[str, str]
) -> dict[str, str] | None:
    model = (provider.get("model") or "").strip()
    if not model or model.startswith("(padrão"):
        return None  # o servidor usa o modelo padrão
    if "|" in model:
        provider_id, model_id = model.split("|", 1)
        return {"id": model_id, "providerID": provider_id}
    for item in _opencode_model_infos(base, headers):
        if model in (item.get("id"), item.get("modelID")):
            return {
                "id": str(item.get("id") or item.get("modelID")),
                "providerID": str(item.get("providerID") or ""),
            }
    if "/" in model:
        return {"id": model, "providerID": model.split("/", 1)[0]}
    raise LLMError(f"Modelo '{model}' não encontrado no OpenCode. Clique em 'Buscar modelos'.")


def _opencode_prompt(messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None) -> str:
    lines: list[str] = [
        "Você é o motor de um assistente que usa ferramentas. Responda SEMPRE com UM único "
        "objeto JSON válido, sem texto antes ou depois e sem blocos de código Markdown.",
        'Formato: {"text": "mensagem para o usuário", "tool_calls": [{"id": "call_1", '
        '"name": "nome_da_ferramenta", "arguments": {}}]}. '
        'Se não for usar ferramentas, responda {"text": "...", "tool_calls": []}.',
        "Use tool_calls para executar ações no computador. Coloque em text apenas o que o "
        "usuário deve ler. Nunca invente uma ferramenta que não esteja na lista abaixo.",
    ]
    definitions: list[dict[str, Any]] = []
    for item in tools or []:
        if item.get("type") == "function":
            fn = item.get("function") or {}
            definitions.append(
                {
                    "name": fn.get("name", ""),
                    "description": fn.get("description", ""),
                    "parameters": fn.get("parameters") or {},
                }
            )
        else:
            definitions.append(
                {
                    "name": item.get("name", ""),
                    "description": item.get("description", ""),
                    "parameters": item.get("input_schema") or {},
                }
            )
    lines.append(
        "FERRAMENTAS DISPONÍVEIS (JSON):\n"
        + json.dumps(definitions, ensure_ascii=False, separators=(",", ":"))
        if definitions
        else "Nenhuma ferramenta disponível nesta etapa."
    )

    transcript: list[str] = []
    for message in messages:
        role = message.get("role") or "user"
        content = _as_text(message.get("content"))
        calls = message.get("tool_calls") or []
        if calls:
            content = (
                content
                + "\nChamadas de ferramenta: "
                + json.dumps(
                    [
                        {"id": tc.get("id"), "name": tc.get("name"), "arguments": tc.get("arguments")}
                        for tc in calls
                    ],
                    ensure_ascii=False,
                )
            ).strip()
        transcript.append(f"[{role}] {content}")
    lines.append("CONVERSA:\n" + "\n".join(transcript))
    lines.append("Agora responda com o objeto JSON no formato exigido.")
    return "\n\n".join(lines)


def _parse_opencode_reply(raw: str, tools: list[dict[str, Any]] | None) -> Reply:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
    payload: Any = None
    try:
        payload = json.loads(text)
    except Exception:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            try:
                payload = json.loads(text[start : end + 1])
            except Exception:
                pass
    if not isinstance(payload, dict):
        return Reply(text=text, raw={"text": text})

    allowed: set[str] = set()
    for item in tools or []:
        fn = item.get("function") if item.get("type") == "function" else item
        if isinstance(fn, dict) and fn.get("name"):
            allowed.add(str(fn["name"]))

    calls: list[ToolCall] = []
    for index, entry in enumerate(payload.get("tool_calls") or []):
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "")
        if not name or (allowed and name not in allowed):
            continue
        calls.append(
            ToolCall(
                id=str(entry.get("id") or f"call_{uuid.uuid4().hex[:8]}"),
                name=name,
                arguments=_parse_arguments(entry.get("arguments")),
            )
        )
    return Reply(text=_as_text(payload.get("text")), tool_calls=calls, raw=payload)


def _chat_opencode(
    provider: dict[str, Any],
    messages: list[dict[str, Any]],
    tools: list[dict[str, Any]] | None,
    max_tokens: int,
) -> Reply:
    base = _opencode_base_url(provider)
    headers = _opencode_headers(provider)
    payload: dict[str, Any] = {"prompt": _opencode_prompt(messages, tools)}
    model_ref = _opencode_model_ref(provider, base, headers)
    if model_ref:
        payload["model"] = model_ref

    data = _post(
        base + "/api/experimental/generate/text",
        payload,
        headers,
        timeout=300,
    )
    wrapper = data.get("data") if isinstance(data, dict) else None
    raw_text = _as_text(wrapper.get("text") if isinstance(wrapper, dict) else data)
    if not raw_text.strip():
        raise LLMError("O OpenCode devolveu uma resposta vazia.")
    return _parse_opencode_reply(raw_text, tools)


# ---------------------------------------------------------------------------
# Teste de conexão
# ---------------------------------------------------------------------------


def test_connection(provider: dict[str, Any]) -> str:
    """Faz uma chamada mínima e devolve o nome do modelo que respondeu."""
    reply = chat(
        provider,
        [{"role": "user", "content": "Responda apenas: ok"}],
        tools=None,
        temperature=0,
        max_tokens=16,
    )
    text = (reply.text or "").strip() or "(resposta vazia, mas a conexão funcionou)"
    return f"Conectado com sucesso! Resposta do modelo: {text[:80]}"
