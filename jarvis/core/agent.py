"""O cérebro do Jarvis: laço de conversa + execução de ferramentas."""

from __future__ import annotations

import json
from typing import Any, Callable

from ..config import Config
from ..tools import REGISTRY, execute_tool, tools_for
from ..tools.base import ToolResult
from .llm import LLMError, chat
from .prompts import system_prompt

MAX_HISTORY_MESSAGES = 40
# Se uma ferramenta falhar, o modelo recebe o erro e pode tentar de outro jeito.
MAX_RECOVERY_STEPS = 2
_INTERRUPTED = json.dumps(
    {"ok": False, "message": "Execução interrompida antes de terminar (cancelada ou erro)."},
    ensure_ascii=False,
)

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
        toolkit: Any | None = None,
        prompt_fn: Callable[[Config], str] | None = None,
    ):
        """``toolkit`` permite trocar o conjunto de ferramentas (ex.: versão Android).

        Quando não informado, usa as ferramentas de desktop — comportamento padrão.
        """
        self.config = config
        self.emit = emit
        self.confirm = confirm
        self._cancelled = cancelled or (lambda: False)
        self.cancelled = False
        self.toolkit = toolkit
        self.prompt_fn = prompt_fn

    def _registry(self):
        return self.toolkit.REGISTRY if self.toolkit is not None else REGISTRY

    def _execute_tool(self, name: str, arguments: dict[str, Any]):
        if self.toolkit is not None:
            return self.toolkit.execute_tool(name, arguments)
        return execute_tool(name, arguments)

    def _tools_for(self, kind: str):
        if self.toolkit is not None:
            return self.toolkit.tools_for(kind)
        return tools_for(kind)

    def _system_prompt(self) -> str:
        fn = self.prompt_fn
        if fn is None and self.toolkit is not None:
            fn = getattr(self.toolkit, "system_prompt", None)
        return fn(self.config) if fn else system_prompt(self.config)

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

        messages: list[dict[str, Any]] = [{"role": "system", "content": self._system_prompt()}]
        messages.extend(history)
        messages.append({"role": "user", "content": user_text})

        # Sessões antigas/canceladas podem ter tool_calls sem resposta; o provedor
        # rejeita isso com HTTP 400 e a conversa "trava" para sempre.
        messages[1:] = self._repair_history(messages[1:])

        kind = provider.get("kind", "openai")
        tools = self._tools_for(kind)
        max_steps = max(1, min(int(self.config.max_steps or 12), 30))
        answer = ""
        recoveries = 0
        last_failure = ""            # erro da ÚLTIMA ferramenta desta rodada (vazio = deu certo)
        failed_calls: set[str] = set()  # (ferramenta + argumentos) que já falharam nesta rodada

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
                    if last_failure and recoveries < MAX_RECOVERY_STEPS:
                        # O modelo tentou finalizar, mas a última ferramenta falhou.
                        recoveries += 1
                        messages.append({"role": "assistant", "content": answer})
                        messages.append(
                            {
                                "role": "user",
                                "_recovery": True,
                                "content": (
                                    "[sistema] A última ferramenta falhou e a tarefa NÃO foi concluída: "
                                    f"{last_failure}\n\n"
                                    "Corrija a abordagem e tente de novo com argumentos ou ferramenta "
                                    "diferente. Se realmente não der, explique o problema com "
                                    "honestidade. Não diga que concluiu."
                                ),
                            }
                        )
                        last_failure = ""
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
                    tool_def = self._registry().get(call.name)
                    label = tool_def.label if tool_def else call.name
                    detail = self._short_args(call.arguments)
                    self.emit("tool_start", {"name": call.name, "label": label, "detail": detail})

                    if tool_def and tool_def.requires_approval and self.config.confirm_actions:
                        allowed = self.confirm(
                            f"Permitir: {label}?",
                            self._confirmation_detail(call.name, call.arguments, self._registry()),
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

                    call_key = call.name + "|" + json.dumps(call.arguments, sort_keys=True, ensure_ascii=False, default=str)
                    if call_key in failed_calls:
                        # Evita o laço "tenta a mesma coisa que já falhou" até o limite de passos.
                        result = ToolResult(
                            ok=False,
                            content=json.dumps(
                                {
                                    "ok": False,
                                    "message": "Você já tentou exatamente isso e falhou. "
                                    "Mude os argumentos ou use outra ferramenta.",
                                },
                                ensure_ascii=False,
                            ),
                            summary="Repetição bloqueada",
                        )
                    else:
                        result = self._execute_tool(call.name, call.arguments)
                    if result.ok:
                        last_failure = ""
                    else:
                        failed_calls.add(call_key)
                        last_failure = self._error_of(result.content) or result.summary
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
            history[:] = self._repair_history([m for m in messages[1:] if m.get("role") != "system"])

    # ------------------------------------------------------------------
    @staticmethod
    def _error_of(content: str) -> str:
        """Mensagem de erro de um resultado de ferramenta (JSON do execute_tool)."""
        try:
            payload = json.loads(content or "{}")
        except Exception:
            return str(content or "")[:300]
        return str(payload.get("message") or "falha desconhecida")[:300]

    @staticmethod
    def _repair_history(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Garante que todo assistant.tool_calls tenha uma resposta 'tool' para cada id,
        e remove respostas 'tool' órfãs. Sem isso a API devolve HTTP 400."""
        repaired: list[dict[str, Any]] = []
        total = len(messages)
        index = 0
        while index < total:
            message = messages[index]
            role = message.get("role")
            if role == "tool":      # órfã (o assistant correspondente foi cortado)
                index += 1
                continue
            repaired.append(message)
            calls = message.get("tool_calls") if role == "assistant" else None
            if not calls:
                index += 1
                continue
            ids = {tc.get("id") for tc in calls}
            found: dict[str, dict[str, Any]] = {}
            cursor = index + 1
            while cursor < total and messages[cursor].get("role") == "tool":
                tool_id = messages[cursor].get("tool_call_id")
                if tool_id in ids and tool_id not in found:
                    found[tool_id] = messages[cursor]
                cursor += 1
            for tc in calls:
                repaired.append(
                    found.get(tc.get("id"))
                    or {
                        "role": "tool",
                        "tool_call_id": tc.get("id"),
                        "name": tc.get("name", ""),
                        "content": _INTERRUPTED,
                    }
                )
            index = cursor
        return repaired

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
    def _confirmation_detail(
        name: str, arguments: dict[str, Any], registry: dict[str, Any] | None = None
    ) -> str:
        tool_def = (registry if registry is not None else REGISTRY).get(name)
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
        """Limita o histórico SEM separar um tool_call da sua resposta.

        1) Descarta turnos inteiros (do mais antigo ao mais novo).
        2) Se um único turno já é grande demais (cadeia longa de ferramentas), mantém a
           pergunta original e a cauda, cortando só em fronteira segura.
        """
        if len(messages) <= MAX_HISTORY_MESSAGES + 1:
            return
        starts = [
            i for i, m in enumerate(messages)
            if i > 0 and m.get("role") == "user" and not m.get("_recovery")
        ]
        while len(messages) > MAX_HISTORY_MESSAGES + 1 and len(starts) > 1:
            cut = starts[1]
            del messages[1:cut]
            starts = [i - (cut - 1) for i in starts[1:]]
            starts[0] = 1
        if len(messages) <= MAX_HISTORY_MESSAGES + 1:
            return
        cut = len(messages) - (MAX_HISTORY_MESSAGES - 2)
        while cut < len(messages) and messages[cut].get("role") == "tool":
            cut += 1          # não começar a cauda no meio de uma troca de ferramentas
        if cut < len(messages) and cut > 2:
            del messages[2:cut]
