"""O cérebro do Jarvis: laço de conversa + execução de ferramentas."""

from __future__ import annotations

import json
from typing import Any, Callable

from ..config import Config
from ..tools import REGISTRY, execute_tool, tools_for
from .llm import LLMError, chat
from .prompts import system_prompt

MAX_HISTORY_MESSAGES = 40
# Se uma ferramenta falhar, o modelo recebe o erro e pode tentar de outro jeito.
MAX_RECOVERY_STEPS = 2

EmitFn = Callable[[str, dict[str, Any]], None]
ConfirmFn = Callable[[str, str], bool]


class Agent:
    """Executa uma rodada completa de conversa, incluindo chamadas de ferramentas."""

    def __init__(
        self,
        config: Config,
        emit: EmitFn,
        confirm: ConfirmFn,
        cancelled: Callable[[], bool] | None = None,
    ):
        self.config = config
        self.emit = emit
        self.confirm = confirm
        self._cancelled = cancelled or (lambda: False)
        self.cancelled = False

    def _check_cancel(self) -> bool:
        if self._cancelled():
            self.cancelled = True
            return True
        return False

    # ------------------------------------------------------------------
    def run(self, history: list[dict[str, Any]], user_text: str) -> str:
        provider = self.config.active()
        if not self.config.is_ready():
            raise LLMError(
                "Nenhum modelo configurado ainda. Abra Configurações e adicione uma API key "
                "ou conecte um modelo local (Ollama)."
            )

        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt(self.config)}]
        messages.extend(history)
        messages.append({"role": "user", "content": user_text})

        kind = provider.get("kind", "openai")
        tools = tools_for(kind)
        max_steps = max(1, min(int(self.config.max_steps or 12), 30))
        answer = ""
        failures = 0
        recoveries = 0

        try:
            for step in range(max_steps):
                if self._check_cancel():
                    return ""
                self._trim(messages)
                self.emit("status", {"text": "Pensando..." if step == 0 else "Executando próximos passos..."})

                reply = chat(
                    provider,
                    messages,
                    tools=tools,
                    temperature=float(self.config.temperature if self.config.temperature is not None else 0.4),
                )

                if self._check_cancel():
                    return ""

                if not reply.tool_calls:
                    answer = (reply.text or "").strip() or "Pronto."
                    if failures and recoveries < MAX_RECOVERY_STEPS:
                        # O modelo tentou finalizar apesar de uma ferramenta ter
                        # falhado. Devolve o erro como mensagem de sistema para
                        # forçar uma nova tentativa com outra abordagem.
                        last_error = self._last_tool_error(messages)
                        if last_error:
                            recoveries += 1
                            failures = 0
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        "Uma das ferramentas falhou e a tarefa NÃO foi concluída: "
                                        f"{last_error}\n\n"
                                        "Corrija a abordagem e tente de novo com argumentos ou "
                                        "ferramenta diferente. Se realmente não der, explique o "
                                        "problema com honestidade. Não diga que concluiu."
                                    ),
                                }
                            )
                            continue
                    messages.append({"role": "assistant", "content": answer})
                    return answer

                if reply.text.strip():
                    self.emit("status", {"text": "Pensando..."})

                messages.append(
                    {
                        "role": "assistant",
                        "content": reply.text or "",
                        "tool_calls": [
                            {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                            for tc in reply.tool_calls
                        ],
                    }
                )

                for call in reply.tool_calls:
                    if self._check_cancel():
                        return ""
                    tool_def = REGISTRY.get(call.name)
                    label = tool_def.label if tool_def else call.name
                    detail = self._short_args(call.arguments)
                    self.emit("tool_start", {"name": call.name, "label": label, "detail": detail})

                    if tool_def and tool_def.requires_approval and self.config.confirm_actions:
                        allowed = self.confirm(
                            f"Permitir: {label}?",
                            self._confirmation_detail(call.name, call.arguments),
                        )
                        if not allowed:
                            outcome = "Ação cancelada pelo usuário."
                            messages.append(
                                {
                                    "role": "tool",
                                    "tool_call_id": call.id,
                                    "name": call.name,
                                    "content": json.dumps({"ok": False, "message": outcome}, ensure_ascii=False),
                                }
                            )
                            self.emit(
                                "tool_end",
                                {"name": call.name, "label": label, "ok": False, "summary": outcome},
                            )
                            continue

                    result = execute_tool(call.name, call.arguments)
                    if not result.ok:
                        failures += 1
                    messages.append(
                        {
                            "role": "tool",
                            "tool_call_id": call.id,
                            "name": call.name,
                            "content": result.content,
                        }
                    )
                    self.emit(
                        "tool_end",
                        {
                            "name": call.name,
                            "label": label,
                            "ok": result.ok,
                            "summary": result.summary,
                        },
                    )

            answer = (
                "Cheguei ao limite de passos para esta tarefa. Me diga se quer que eu continue "
                "de onde parei."
            )
            messages.append({"role": "assistant", "content": answer})
            return answer
        except LLMError:
            raise
        except Exception as exc:
            raise LLMError(f"Erro inesperado ao falar com o modelo: {type(exc).__name__}: {exc}") from exc
        finally:
            history[:] = [m for m in messages[1:] if m.get("role") != "system"]

    # ------------------------------------------------------------------
    @staticmethod
    def _last_tool_error(messages: list[dict[str, Any]]) -> str:
        """Extrai a mensagem da última ferramenta que falhou."""
        for message in reversed(messages):
            if message.get("role") != "tool":
                continue
            try:
                payload = json.loads(message.get("content") or "{}")
            except Exception:
                continue
            if payload.get("ok") is False:
                return str(payload.get("message") or "falha desconhecida")[:300]
        return ""
    @staticmethod
    def _short_args(arguments: dict[str, Any]) -> str:
        if not arguments:
            return ""
        first_key = next(iter(arguments))
        value = arguments[first_key]
        text = str(value)
        if len(text) > 70:
            text = text[:67] + "..."
        return text

    @staticmethod
    def _confirmation_detail(name: str, arguments: dict[str, Any]) -> str:
        tool_def = REGISTRY.get(name)
        description = tool_def.description if tool_def else ""
        try:
            args_text = json.dumps(arguments, ensure_ascii=False, indent=2)
        except Exception:
            args_text = str(arguments)
        if len(args_text) > 1200:
            args_text = args_text[:1200] + "..."
        return f"{description}\n\nDetalhes:\n{args_text}"

    @staticmethod
    def _trim(messages: list[dict[str, Any]]) -> None:
        if len(messages) <= MAX_HISTORY_MESSAGES + 1:
            return
        cut = len(messages) - MAX_HISTORY_MESSAGES
        while cut < len(messages) and messages[cut].get("role") != "user":
            cut += 1
        if cut >= len(messages):
            # Nenhuma mensagem de usuário à frente: corta ainda assim para
            # manter o histórico limitado, preservando o system prompt.
            cut = max(1, len(messages) - MAX_HISTORY_MESSAGES)
        del messages[1:cut]
