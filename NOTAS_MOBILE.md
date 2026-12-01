# Notas — versão Android (retomada)

## Onde parou

Última edição de código em `jarvis_mobile/app.py`, dentro de `save_settings()`:

```python
entry["fallback_model"] = self.fallback_dropdown.value or ""
```

Isso grava o "modelo alternativo" escolhido no dropdown. A partir daqui foi retomada a
verificação e a preparação do push.

## O que já estava pronto antes da pausa (e foi verificado nesta retomada)

- `_FALLBACK_SUGGESTIONS` e `_friendly_error()` no topo de `jarvis_mobile/app.py`.
- `from jarvis.core.llm import LLMError, chat, list_models, test_connection`.
- Métodos novos: `_fallback_model()`, `_alternative_providers()`, `_try_fallbacks()`.
- `_respond()`: em erro `429`, mostra "Tentando alternativas...", usa o modelo alternativo
  ou outro provedor com chave salva; se nada funciona, exibe mensagem amigável.
- Dropdown "Modelo alternativo (se der HTTP 429)" em Ajustes.
- Verificação: `py_compile` OK e `python -m unittest discover -s tests -t .` → **110 testes OK**.

## Detalhes fechados nesta retomada

- `_on_provider_change()` também atualiza as opções do dropdown alternativo ao trocar de
  provedor.
- Teste de regressão para `_friendly_error()`.
- `GUIA_CELULAR.md` atualizado com o comportamento de 429.
- APK regerado com todas as mudanças.

## Artefatos

- `build\apk\JarvisMobile.apk` — versão `1.0.1`, versionCode gerado por timestamp.
- `dist\Jarvis.exe` — desktop com as correções de UI (update agrupado, watchdog, voz fora
  do event loop).
- `jarvis/version.py` — `1.0.1`.

## Ressalvas

- A chave Fish Audio é injetada no APK no build (`build_mobile_defaults.py`). Se o APK for
  compartilhado, qualquer pessoa consegue ler a chave. Limpe o campo antes de gerar um
  APK público.
- O núcleo do desktop usa pygame/numpy, que não possui pacote para o alvo Android. O app
  tenta usá-lo (`nucleo_desktop.py`) e cai para o núcleo nativo em Flet, com a mesma
  paleta do `jarvis/ui/theme.py`.
- Limites HTTP 429 dos modelos gratuitos do OpenRouter são externos ao app. Trocar de
  modelo/provedor ajuda; criar uma chave gratuita no Gemini/Groq é a alternativa mais
  estável.
