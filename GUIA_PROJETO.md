# GUIA GERAL DO PROJETO — JARVIS

Documentação técnica completa do Jarvis: arquitetura, fluxo de dados, módulos,
ferramentas, configuração, voz, núcleo holográfico e testes.

> Para detalhes exclusivos do núcleo holográfico, veja também `GUIA_NUCLEO.md`.
> Para o guia do usuário final (instalação e uso), veja `README.md`.

---

## 1. O que é e como rodar

Aplicativo desktop Windows em **Python + Flet 0.28.3** que conecta um modelo de IA
de sua escolha e executa tarefas reais no computador (abrir apps, criar documentos,
organizar arquivos, controlar mídia, voz, etc.).

```powershell
python -m jarvis                          # rodar
python -m unittest discover -s tests -v   # testar
gerar_exe.bat                             # gerar .exe (flet pack --icon jarvis.ico)
```

- **Instalação**: `instalar.bat` (instala Python 3.12 via winget se faltar + `requirements.txt`).
- **Launcher**: `Jarvis.bat` (usa `pythonw.exe`, sem console).
- **Atalho**: `criar_atalho.bat` → `Jarvis.lnk` na Área de Trabalho (usa `jarvis.ico`).
- **Build**: `gerar_exe.bat` → `flet pack main.py --name Jarvis --icon jarvis.ico`.
- **Ícone**: `jarvis.ico` (multi-resolução) e `jarvis_logo.png` (mesma arte em PNG),
  gerados a partir da imagem do núcleo dourado. `page.window.icon` aponta para o PNG
  quando rodando do código-fonte; o `.exe` e o atalho usam o `.ico`.
- **Dependências** (`requirements.txt`): `flet`, `flet-desktop`, `requests`,
  `psutil`, `python-docx`, `send2trash`, `pygame`, `numpy`.
- **Opcionais** (instalados à mão): `pyttsx3`, `SpeechRecognition`, `pyaudio`,
  `pyinstaller`.

> Ao encerrar, o shell pode dizer "comando concluído" para o launcher enquanto o
> app segue aberto em `pythonw.exe`/`flet.exe`. Confira com
> `Get-Process | Where-Object {$_.ProcessName -eq 'flet'}` antes de concluir que fechou.

---

## 2. Estrutura de pastas

```
Mark1/
├─ .gitignore, README.md, GUIA_NUCLEO.md, GUIA_PROJETO.md
├─ requirements.txt, main.py
├─ instalar.bat, Jarvis.bat, criar_atalho.bat, gerar_exe.bat
├─ jarvis.ico, jarvis_logo.png (ícone do exe/atalho e da janela)
├─ jarvis/
│  ├─ __init__.py            (__version__ = "1.0.0")
│  ├─ __main__.py            (logging + excepthook → ui.app.run())
│  ├─ config.py              (PROVIDERS, Config, caminhos %APPDATA%)
│  ├─ voice.py               (Fish Audio / pyttsx3 / microfone)
│  ├─ core/
│  │  ├─ llm.py              (clientes OpenAI / Anthropic / Gemini)
│  │  ├─ agent.py            (laço de raciocínio + ferramentas)
│  │  ├─ prompts.py          (prompt de sistema)
│  │  └─ sessions.py         (persistência JSON)
│  ├─ tools/
│  │  ├─ base.py             (@tool, REGISTRY, schemas, execute_tool)
│  │  ├─ apps.py, files.py, system.py, web.py, memory.py, extra.py
│  │  └─ __init__.py         (importa módulos → registra as tools)
│  └─ ui/
│     ├─ app.py               (janela principal / chat)
│     ├─ settings.py          (tela de configurações)
│     ├─ nucleo_holografico.py (pygame + numpy)
│     ├─ style.py, theme.py
└─ tests/test_jarvis.py       (23 testes unittest)
```

---

## 3. Arquitetura e fluxo completo (mensagem → resposta)

```
Usuário (Enter / botão / mic)
        │
        ▼
JarvisApp._send()  ──▶ _start_agent()  ──▶ thread daemon _run_agent()
   (UI/Flet)              (busy, cancel_event)        │
                                                     │ Agent.run()
                                                     │  ├─ system_prompt + histórico
                                                     │  ├─ llm.chat(... tools ...)
                                                     │  ├─ execute_tool() setool_calls
                                                     │  └─ emit() → self.events (queue)
                                                     ▼
                                              _pump (task Flet) ──▶ _handle_event
                                                     │
                        status / tool_start / tool_end / confirm / final / error / cancelled
                                                     ▼
                              _finish / _fail / _cancelled  (UI + speak + núcleo)
                                                     │
Núcleo pygame (thread própria) ◀── set_state()/feed() ┘
        │  PNG principal + miniatura (base64)
        ▼
_pump_hologram ──▶ holo_big / holo_small ──▶ page.update()
```

**Passo a passo detalhado:**

1. `_send()` (`app.py:1201`) valida o texto e `config.is_ready()`; chama
   `_start_agent(text, add_user=True)`.
2. `_start_agent()` (`app.py:1215`) grava `{role:"user", text}` em `current["display"]`,
   define o título, desenha o balão, seta `busy=True`, cria o `Event` de cancelamento,
   chama `_set_core_mode("processing")`, salva sessões e inicia a thread `_run_agent`.
3. `_run_agent()` (`app.py:1240`) monta o `Agent` com:
   - `emit = lambda kind, payload: self.events.put((kind, payload))`
   - `confirm = self._ask_confirmation`
   - `cancelled = event.is_set`
   e chama `agent.run(current["messages"], text)`.
4. `Agent.run()` (`agent.py:42`) monta `[system] + histórico + usuário`, obtém
   `tools_for(kind)` e chama `llm.chat` em loop (até `max_steps`). Emite `status`,
   `tool_start` e `tool_end`. Ações que exigem aprovação bloqueiam a thread do agente
   até o usuário responder no diálogo (`_ask_confirmation`, até 300 s).
5. **O agente nunca toca na UI**: tudo passa por `queue.Queue`. A task `_pump`
   (`app.py:1278`) consome eventos com `get_nowait()` e chama `_handle_event`.
6. No fim: `("final")` → `_finish()` grava a resposta em `display`, seta núcleo
   `responding`, inicia `_feed_hologram` + `_respond_then_idle` (3 s → idle), salva a
   sessão e, se `speak_replies`, chama `speak(text, language, config)`.
   `("error")` → `_fail()`; `("cancelled")` → `_cancelled()`.
7. O `finally` de `Agent.run()` (`agent.py:153`) devolve `messages[1:]` (sem system)
   para `current["messages"]`, atualizando o histórico mesmo em erro/cancelamento.

### Atalhos de teclado
`Enter` envia · `Shift+Enter` quebra linha · `Esc` para a tarefa ·
`Ctrl+L`/`Ctrl+K` foca o campo · `Ctrl+N` nova conversa.

---

## 4. Configuração (`config.py`)

- `app_data_dir()` = `%APPDATA%\Jarvis` (ou `~` como fallback).
- Arquivos: `config.json`, `sessions.json`, `memoria.md`, `jarvis.log`, pasta `voz\`.
- **11 provedores** (`PROVIDERS`):

| id | kind | base_url | env | chave? |
|---|---|---|---|---|
| openai | openai | api.openai.com/v1 | OPENAI_API_KEY | sim |
| anthropic | anthropic | api.anthropic.com/v1 | ANTHROPIC_API_KEY | sim |
| google | gemini | generativelanguage.googleapis.com/v1beta | GEMINI_API_KEY | sim |
| groq | openai | api.groq.com/openai/v1 | GROQ_API_KEY | sim |
| openrouter | openai | openrouter.ai/api/v1 | OPENROUTER_API_KEY | sim |
| deepseek | openai | api.deepseek.com/v1 | DEEPSEEK_API_KEY | sim |
| mistral | openai | api.mistral.ai/v1 | MISTRAL_API_KEY | sim |
| ollama | openai | localhost:11434/v1 | — | não |
| lmstudio | openai | localhost:1234/v1 | — | não |
| opencode | opencode | "" (auto: `opencode service status`) | — | não |
| custom | openai | "" (editável) | — | não |

- `Config` (dataclass) campos persistidos: `active_provider`, `providers`, `user_name`,
  `temperature`, `max_steps`, `confirm_actions`, `speak_replies`, `voice_language`,
  `tts_engine`, `fish_audio_api_key`, `fish_audio_reference_id`, `fish_audio_model`,
  `first_run_done`.
- `load()` mescla JSON com defaults e cria entradas para todos os provedores.
  `save()` é **atômico** (`mkstemp` + `os.replace`) e protegido por `_lock`.
  `provider()` preenche `base_url` do catálogo e `api_key` via env var, normalizando
  IDs inválidos para `openai`. `is_ready()` exige `model`, `base_url` e chave se aplicável.

> **Atenção**: `0` é valor válido para temperatura — nunca use `valor or padrão`;
> use `valor if valor is not None else padrão`.

---

## 5. Tela de configurações (`settings.py`)

Substitui o conteúdo do `body_holder` (`_open_settings`). Três cards:

1. **Modelo de IA** — dropdown de provedor (com `hint`), API key (senha revelável),
   modelo (dropdown **editável**), URL base, link "Obter API key", **Buscar modelos**,
   **Testar conexão** e **Salvar e usar**.
2. **Preferências** — nome (máx. 40), temperatura (0–1), passos máximos (1–30),
   idioma da voz, motor de voz (`windows`/`fish`), chave/reference/modelo Fish Audio,
   switches "Pedir confirmação" e "Falar respostas", **Salvar preferências**.
3. **Sobre** — caminho de `app_data_dir()` + botão "Abrir pasta de dados".

- **Busca de modelos** (`_fetch_models`, `asyncio.to_thread(list_models, ...)`):
  automática ao abrir com OpenRouter e ao trocar para OpenRouter/Ollama/LM Studio/OpenCode.
  O campo aceita digitar qualquer ID, inclusive modelos novos fora da lista.
- `_load_preferences()` preenche todos os campos salvos ao abrir a tela (foi a correção
  do bug "meu nome não salva").
- Trocar de provedor chama `_stash_fields()` para não perder o que foi digitado.
- `voice_ready(config)` habilita/desabilita o switch de voz.

---

## 6. Persistência de sessões (`sessions.py`)

JSON: `{"sessions": [ {id, title, created, updated, messages, display} ]}` — até 60.

- **`messages`**: histórico no formato da API (`role`, `content`, `tool_calls`,
  `tool_call_id`, `name`) enviado ao modelo.
- **`display`**: espelho visual (`role: user|assistant|tool`, com `text` ou
  `label`/`ok`/`summary`) usado para redesenhar o chat.
- `id` = 12 hex de `uuid4`; `title_from()` limita a 48 chars.
- Escrita atômica com `.tmp` único. A UI mostra as 40 conversas mais recentes.

---

## 7. Núcleo de IA (`llm.py` + `agent.py` + `prompts.py`)

- **`chat(provider, messages, tools, temperature, max_tokens)`** despacha por `kind`:
  - **OpenCode**: `POST /api/experimental/generate/text`. Sem `/chat/completions`,
    sem parâmetro `tools` e sem `temperature`/`max_tokens`. O cliente monta um
    prompt com histórico + schemas das ferramentas em JSON e converte a resposta
    em `Reply(text, tool_calls)` (`_opencode_prompt` / `_parse_opencode_reply`).
    URL descoberta via `opencode service status` quando `base_url` está vazia;
    auth Basic `opencode:<password>` lida de `~/.config/opencode/service.json`
    (ou `api_key` do próprio provedor). Modelos vêm de `GET /api/model` como
    `providerID|modelID`; modelo vazio = padrão do servidor. Cache de 60 s.
  - **OpenAI-compatible** (8 provedores): `POST /chat/completions`, `Bearer`,
    `tool_choice=auto`, retry em 429/5xx, adaptação automática para `max_completion_tokens`
    e remoção de `temperature`/`tool_choice` (modelos o1/o3).
  - **Anthropic**: `POST /messages`, `x-api-key` + `anthropic-version: 2023-06-01`,
    system separado, `tool_result` em blocos de usuário, `tool_use` em assistant.
  - **Gemini**: `:generateContent`, `x-goog-api-key`, `functionDeclarations` com schema
    convertido (`_gemini_schema`), `functionCall`/`functionResponse`.
- `list_models()` consulta `GET /models` (Ollama usa `/api/tags`) e ordena preferindo
  `openai/`, `anthropic/`, `google/`, etc.
- `_post()` retria 2 vezes em erros temporários (1,5 s).
- `test_connection()` faz uma chamada mínima ("Responda apenas: ok").
- `Agent.run()` limita o histórico a 40 mensagens (`_trim`), respeita cancelamento
  antes de cada chamada e antes de cada ferramenta, e usa `temperature` com
  `is not None`.
- `system_prompt()` define identidade, estilo (sempre pt-BR, conciso, chamar o usuário
  pelo nome), regras de ferramentas, data/hora e memória (`memory_text(2500)`).

---

## 8. Ferramentas (`tools/`) — 37 no total

`@tool(name, description, parameters, requires_approval, label)` registra a função em
`REGISTRY`. `tools_for(kind)` gera o schema para OpenAI/Anthropic/Gemini.
`execute_tool()` filtra argumentos inventados pelo modelo (pelas `properties` do
schema), chama a função, normaliza o retorno em `ToolResult(ok, content, summary,
display)` e trunca em 6000 caracteres.

| Módulo | Ferramentas |
|---|---|
| **apps.py (4)** | `open_app`, `list_installed_apps`, `close_app`*, `open_folder` |
| **files.py (11)** | `create_document`, `write_file`, `read_file`, `list_files`, `search_files`, `create_folder`, `copy_file`, `move_file`, `delete_file`*, `file_info`, `open_item` |
| **system.py (12)** | `get_datetime`, `get_system_info`, `run_command`*, `take_screenshot`, `clipboard_set`, `clipboard_get`, `media_control`, `lock_screen`, `shutdown_computer`*, `cancel_shutdown`, `set_brightness`, `set_timer` |
| **web.py (4)** | `open_url`, `web_search`, `read_webpage`, `download_file` |
| **memory.py (3)** | `remember`, `recall_memory`, `forget_memory` |
| **extra.py (4)** | `calculate`, `speak_text`, `window_control`, `list_running_apps` |

`*` = `requires_approval=True`: `close_app`, `delete_file`, `run_command`,
`shutdown_computer`. A confirmação pode ser desligada em Configurações.

**Destaques**: `apps.py` resolve apps por App Paths, PATH, atalhos, Menu Iniciar,
Store apps e URIs; `media_control` usa Core Audio + `SendInput`; `take_screenshot`
cobre todos os monitores com DPI; `calculate` usa AST (sem `eval`) e entende
"15% de 240"; `delete_file` usa a Lixeira (`send2trash`).

### Comportamento de execução (importante)
- **Uma tarefa só está concluída quando a ferramenta confirma com `ok=true`**.
  Se uma ferramenta falha e o modelo tenta finalizar mesmo assim, o agente devolve
  o erro como mensagem nova e o força a tentar de outro jeito (até 2 recuperações).
- `create_folder(path, open_after=true)` cria e **já abre a pasta no Explorer**.
  `create_document(..., open_after=true)` abre o arquivo no app padrão.
- `open_item(path)` abre qualquer arquivo/pasta no app padrão do Windows.
- Intenções como "cria e abre", "faz e mostra" exigem as duas ações no mesmo turno.
- Correções do usuário ("você não fez") devem ser reconhecidas e refeitas, sem argumentar.

### Criar nova ferramenta
```python
from jarvis.tools.base import tool, schema

@tool("contar_piadas", "Conta uma piada.", schema({"tema": {"type": "string"}}), label="Piada")
def contar_piadas(tema: str = "") -> dict:
    return {"ok": True, "message": "Piada...", "display": "Piada contada"}
```
Depois, importe o módulo em `jarvis/tools/__init__.py`. Retorne `dict` com `ok`,
`message` (lido pelo modelo) e `display` opcional (texto curto no chat).

---

## 9. Voz (`voice.py`)

- **Fish Audio (online)**: `POST https://api.fish.audio/v1/tts` com header
  `model: s2.1-pro-free`, corpo `{text, format: mp3, language, reference_id}`;
  chave em `config.fish_audio_api_key` ou `FISH_AUDIO_API_KEY`; MP3 salvo em
  `%APPDATA%\Jarvis\voz\` e tocado com `pygame.mixer`.
- **Windows (local)**: `pyttsx3` em thread daemon, voz pt-BR.
- `voice_ready(config)` é a checagem autoritativa (Fish exige chave; Windows exige
  pyttsx3). Usada pelo switch e por `speak_text`.
- `speak(text, language, config)` escolhe o motor por `config.tts_engine`.
  **Nunca reaplique `and tts_available()`** na chamada da UI (`app.py:1361`) — isso
  bloqueava o Fish quando pyttsx3 não estava instalado.
- `listen()` usa SpeechRecognition + `recognize_google` (timeout 6 s, frase até 15 s).

---

## 10. Núcleo holográfico (`nucleo_holografico.py`)

Resumo (detalhes em `GUIA_NUCLEO.md`): esfera 3D dourada desenhada com pygame+numpy
em uma thread daemon **sem janela própria** (`SDL_VIDEODRIVER=dummy`). O `TechOrb`
compõe 8 camadas (partículas → anéis → arcos/raios → órbitas → circuitos →
polígonos → bloom → núcleo). O `HologramRenderer` transforma o brilho em alpha
(fundo transparente), gera PNG principal + miniatura e os entrega ao Flet via
`src_base64` (`_pump_hologram`).

Três estados controlados por `_set_core_mode`: `REPOUSO`, `PROCESSANDO` (rápido e
intenso), `RESPONDENDO` (pulsos via `feed()`). A thread tem `try/except` com log e
**não chama `pygame.quit()`** (o mixer da voz usa pygame no mesmo processo).

> ⚠️ O módulo usa globais `W/H/CX/CY/SCALE/UI_SCALE` — mantenha **apenas uma**
> instância de `HologramRenderer`. `HologramWindow`, `draw_hud`, `fake_voice` e
> `rotate` são legados da versão com janela separada e não são usados pelo app.

---

## 11. Interface (`ui/app.py`, `ui/settings.py`)

- Layout final: **sidebar (264 px) | núcleo gigante (expansível) | chat (460 px)**,
  janela 1500×820 (mín. 1200×620).
- `ToolChip` mostra ferramentas em execução/concluídas; `_assistant_row` usa avatar
  dourado; `_welcome` traz sugestões clicáveis.
- `_regenerate()` refaz a última resposta, mas **recusa se ela usou ferramentas**
  (para não repetir ações).
- `_ask_confirmation()` mostra um `AlertDialog` modal com os detalhes em Consolas.
- `theme.py`/`style.py` centralizam paleta e helpers visuais.

---

## 12. Testes (`tests/test_jarvis.py`)

28 testes em 5 classes, com `APPDATA` redirecionado para pasta temporária (não tocam
nos dados reais):

| Classe | Cobre |
|---|---|
| TestCalculator | expressões, segurança (sem `eval`), `inf`, "15% de", `speak_text` com config ruim |
| TestMemoryAndSessions | memória, sessões, títulos, `is_ready`, preferências, SettingsView |
| TestLLM | conversão OpenAI, schema Gemini, `list_models`, tool calls, adaptador OpenCode |
| TestAgent | cancelamento antes do modelo, sequência tool call → resposta |
| TestHologram | delegação de estado, estado inválido não derruba |

```powershell
python -m unittest discover -s tests -v
```

---

## 13. Dados e segurança

- Tudo em `%APPDATA%\Jarvis`: `config.json` (chaves em texto puro), `sessions.json`,
  `memoria.md`, `jarvis.log`, `voz\`.
- Ações destrutivas pedem confirmação (desligar pode ser cancelado com `shutdown /a`).
- O Jarvis não escreve em `C:\Windows`, `Program Files` ou `ProgramData`.
- Arquivos apagados vão para a Lixeira; se falhar, o fallback irreversível avisa
  explicitamente na mensagem e registra no log.
- Nada é enviado além do provedor de IA escolhido (e da Fish Audio, se a voz estiver
  ativa). Se uma chave vazar, rotacione-a no painel do provedor.

---

## 14. Decisões históricas (não refazer ao contrário)

1. O antigo `reactor.py` (Flet) foi removido — hoje o núcleo é pygame embutido.
2. A janela separada do núcleo foi abandonada: os quadros são exibidos dentro do Flet.
3. O nome salvo nas preferências é carregado de volta em `_load_preferences()`.
4. A voz Fish Audio não depende mais de `pyttsx3` instalado.
5. A renderização usa arquivos temporários únicos + lock para não corromper dados.
6. Configurações e sessões usam escrita atômica; `0` é válido para temperatura.
