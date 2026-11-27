# JARVIS — assistente pessoal de IA para Windows

Um app desktop em Python que conecta **o modelo de IA que você quiser** e executa
tarefas de verdade no seu computador: abre aplicativos, cria documentos no Word,
organiza arquivos, pesquisa na internet, controla a mídia e cria lembretes.

![status](https://img.shields.io/badge/Windows-10%2F11-2F81F7) ![python](https://img.shields.io/badge/Python-3.10%2B-38E1F0)

---

> Para entender **como o núcleo holográfico funciona e como mexer nele com segurança**,
> leia **`GUIA_NUCLEO.md`** (arquitetura, estados, desenho 3D, globais, integração
> com a voz e testes).

## Começar rápido

1. Dê duplo clique em **`instalar.bat`** (instala o Python e as dependências).
2. Dê duplo clique em **`Jarvis.bat`**.
3. Na tela que abrir, escolha o **provedor**, cole sua **API key**, clique em
   **Testar conexão** e depois em **Salvar e usar**.

> Também funciona sem chave usando um modelo local (Ollama ou LM Studio).

O **Núcleo Holográfico** aparece embutido no app: uma esfera 3D dourada com
milhares de partículas, circuitos e anéis que muda de comportamento conforme o
Jarvis está em repouso, processando ou respondendo. O mesmo núcleo aparece grande
na tela inicial e em miniatura na barra lateral, sempre visível. Não abre janela
separada: os quadros são renderizados com pygame e exibidos dentro do Flet.

Para criar um atalho na Área de Trabalho, rode **`criar_atalho.bat`**.

---

## Provedores de IA suportados

| Provedor | Precisa de chave | Observação |
|---|---|---|
| OpenAI (GPT-4o, GPT-4.1, o4-mini) | sim | `platform.openai.com/api-keys` |
| Anthropic (Claude) | sim | `platform.claude.com/settings/keys` |
| Google Gemini | sim | plano gratuito em `aistudio.google.com` |
| Groq (Llama, Qwen) | sim | muito rápido, plano gratuito |
| OpenRouter | sim | centenas de modelos, lista atualizada automaticamente |
| DeepSeek | sim | barato, bom em código |
| Mistral | sim | plano gratuito limitado |
| **Ollama (local)** | não | 100% grátis e offline |
| **LM Studio (local)** | não | servidor local compatível |
| **OpenCode (local)** | não | usa os modelos já configurados no OpenCode |
| Personalizado | depende | qualquer endpoint `/chat/completions` |

Todos ficam na mesma tela de configurações: você pode cadastrar várias chaves e
trocar de modelo quando quiser. As configurações também aceitam chaves vindas de
variáveis de ambiente (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, ...).

Ao selecionar **OpenRouter**, **Ollama**, **LM Studio** ou **OpenCode**, o Jarvis
consulta a API do provedor e preenche o campo **Modelo** com a lista real de modelos disponíveis
(474 modelos na OpenRouter no momento da escrita). Para qualquer outro provedor,
clique em **Buscar modelos** na tela de configurações. O campo também é editável:
você pode digitar diretamente qualquer ID de modelo, inclusive os mais novos que
ainda não estão na lista salva do app.

### Usar de graça com Ollama

```powershell
winget install Ollama.Ollama
ollama pull llama3.2
```

Depois, no Jarvis: **Configurações → Provedor → Ollama (local)** e clique em
**Salvar e usar**. Nenhuma chave é necessária.

### Usar os modelos do OpenCode

Se você já usa o OpenCode, o Jarvis pode falar direto com ele — sem cadastrar
outra chave e sem pagar duas vezes pelo mesmo modelo:

1. Deixe o OpenCode aberto (o serviço em segundo plano precisa estar rodando).
2. No Jarvis: **Configurações → Provedor → OpenCode (servidor local)**.
3. Clique em **Buscar modelos** e escolha um. Deixando o modelo em branco, o
   servidor usa o modelo padrão dele.
4. Clique em **Salvar e usar**.

A **URL base** pode ficar vazia: o Jarvis descobre a URL com
`opencode service status`. Se preferir fixar, use o endereço mostrado por esse
comando (ex.: `http://127.0.0.1:28894`). A autenticação reutiliza a senha em
`~/.config/opencode/service.json` (variável `XDG_CONFIG_HOME` é respeitada);
também é possível colar essa senha no campo **API key**.

> A API HTTP do OpenCode é *stateless* e não aceita `tools`, `temperature` nem
> `max_tokens`. Para não perder as 37 ferramentas do Jarvis, o cliente envia o
> histórico + os schemas das ferramentas em um único prompt e converte a resposta
> JSON em chamadas de ferramenta. Na prática funciona igual aos outros
> provedores, mas modelos muito pequenos podem ter dificuldade com o formato JSON.

---

## O que o Jarvis faz

**Aplicativos**
- Abrir qualquer app instalado (Chrome, Word, Excel, Spotify, Bloco de Notas...)
- Abrir pastas, sites e busca no Google
- Listar apps instalados quando não souber o nome
- Fechar aplicativos (com confirmação)

**Documentos e arquivos**
- Criar documentos `.docx` (Word), `.txt`, `.md`, `.html`, `.csv`, `.json`, `.py`
- Ler, escrever, copiar, mover, renomear e pesquisar arquivos
- Criar pastas (já abre a pasta no Explorador) e abrir arquivos/pastas no app padrão (`open_item`)
- Excluir mandando para a **Lixeira** (com confirmação)

**Computador**
- Data/hora, informações do PC (CPU, memória, disco, bateria)
- Executar comandos PowerShell (com confirmação)
- Captura de tela (todos os monitores, com suporte a escala/DPI), área de transferência
- Controlar mídia (play/pause, próxima, anterior, parar) e volume
  (aumentar, diminuir, definir %, mudo/ativar som)
- Ajustar o brilho da tela, bloquear a tela, lembretes/timers
- Desligar/reiniciar (com confirmação) e cancelar um desligamento agendado

**Internet**
- Abrir sites, pesquisar, ler o conteúdo de páginas
- Baixar arquivos

**Produtividade e controle**
- Calcular expressões com exatidão (`calculate`) — inclusive “15% de 240” e `sqrt(144)`
- Listar aplicativos abertos (`list_running_apps`) e minimizar/maximizar/restaurar janelas (`window_control`)
- Falar textos em voz alta sob demanda (`speak_text`)
- **Parar uma tarefa a qualquer momento** (botão vermelho ou `Esc`) e **regenerar a última resposta**
  pelo botão no cabeçalho

**Memória**
- Guarda fatos sobre você entre conversas (`remember`)
- Você pode pedir "o que você sabe sobre mim?" a qualquer momento

O histórico de conversas também é salvo: dá para fechar o app e continuar depois.

---

## Atalhos de teclado

| Atalho | Ação |
|---|---|
| `Enter` | Enviar mensagem |
| `Shift + Enter` | Quebrar linha no campo de mensagem |
| `Esc` | Parar a resposta/tarefa atual |
| `Ctrl + L` (ou `Ctrl + K`) | Focar o campo de mensagem |
| `Ctrl + N` | Nova conversa |

---

## Configurações avançadas

Além do provedor, modelo e API key, a tela de configurações permite ajustar:
temperatura, **passos máximos por tarefa**, idioma da voz, nome do usuário,
confirmação de ações e leitura automática das respostas.

O campo **Seu nome** agora é carregado corretamente ao reabrir a tela e pode ser
salvo sozinho com o botão **Salvar preferências**, sem precisar salvar o provedor
de novo. O nome salvo aparece na tela inicial e é usado pelo Jarvis nos cumprimentos.

---

## Testes automatizados

O projeto inclui testes rápidos (sem rede e sem tocar nos seus dados reais):

```powershell
python -m unittest discover -s tests -v
```

Eles cobrem calculadora segura, registro/execução de ferramentas, memória,
sessões, conversão de mensagens para os provedores, cancelamento e o laço do agente.

---

## Voz (opcional)

O app suporta dois motores, escolhidos em **Configurações → Preferências → Motor de voz**:

- **Fish Audio (online)** — voz clonada com `reference_id`, sem instalar nada extra.
  Preencha **API key Fish Audio**, **Reference ID da voz** e, se quiser, o modelo
  (`s2.1-pro-free` é gratuito). Use o modelo gratuito `s2.1-pro-free` quando não
  houver crédito na conta. Chave também pode vir de `FISH_AUDIO_API_KEY`.
- **Windows (pyttsx3)** — voz local, instale com:

```powershell
python -m pip install pyttsx3
```

Para **ouvir**: ligue "Falar respostas (voz)". Para **falar**: use o botão de
microfone ao lado do campo de mensagem (requer `SpeechRecognition` e `pyaudio`).
Idioma padrão: `pt-BR`.

> A chave da API fica salva em texto puro em `%APPDATA%\Jarvis\config.json`, como
> as outras chaves. Se você compartilhou a chave em algum lugar, rotacione-a no
> painel da Fish Audio.

Sem nenhum desses recursos o Jarvis continua funcionando normalmente por texto.

---

## Onde ficam os dados

Tudo em **`%APPDATA%\Jarvis`**:

| Arquivo | Conteúdo |
|---|---|
| `config.json` | provedores, chaves de API e preferências |
| `sessions.json` | histórico de conversas |
| `memoria.md` | fatos memorizados |
| `jarvis.log` | log de erros (útil para diagnosticar) |

> As chaves ficam **em texto puro** no seu usuário do Windows. Não compartilhe esse
> arquivo nem suba a pasta para repositórios públicos.

---

## Segurança

- Ações destrutivas **pedem confirmação** antes de executar (apagar arquivos, fechar
  apps, rodar comandos, desligar o PC). Dá para desativar em Configurações.
- O Jarvis **não escreve** em `C:\Windows`, `Program Files` ou `ProgramData`.
- Arquivos apagados vão para a **Lixeira** (via `send2trash`).
- Nada é enviado para servidores além do provedor de IA que você escolheu —
  as conversas são enviadas apenas para a API do modelo selecionado.

---

## Estrutura do projeto

```
Mark1/
├─ Jarvis.bat            # abre o app
├─ instalar.bat          # instala Python + dependências
├─ criar_atalho.bat      # atalho na Área de Trabalho (com ícone)
├─ gerar_exe.bat         # gera dist/Jarvis.exe com ícone
├─ jarvis.ico            # ícone do executável/atalho
├─ jarvis_logo.png       # mesma logo em PNG (ícone da janela)
├─ main.py               # entrada para empacotar em .exe
├─ requirements.txt
├─ jarvis/
│  ├─ config.py          # provedores + configuração persistente
│  ├─ voice.py           # fala e microfone (opcional)
│  ├─ core/
│  │  ├─ llm.py          # clientes OpenAI / Anthropic / Gemini
│  │  ├─ agent.py        # laço de raciocínio + ferramentas
│  │  ├─ prompts.py      # personalidade e regras do Jarvis
│  │  └─ sessions.py     # histórico persistente
│  ├─ tools/             # ferramentas do sistema
│  │  ├─ apps.py  files.py  system.py  web.py  memory.py  extra.py
│  │  └─ base.py         # registro e schemas
│  └─ ui/
│     ├─ app.py               # janela principal / chat
│     ├─ settings.py          # tela de configuração
│     ├─ nucleo_holografico.py # núcleo 3D (pygame + numpy)
│     └─ theme.py, style.py
└─ tests/                # testes automatizados (unittest)
```

---

## Adicionar suas próprias ferramentas

Crie uma função com o decorador `@tool` e importe o módulo em
`jarvis/tools/__init__.py`:

```python
from jarvis.tools.base import tool, schema

@tool(
    "contar_piadas",
    "Conta uma piada aleatória para o usuário.",
    schema({
        "tema": {"type": "string", "description": "Tema da piada (opcional)."},
    }),
    label="Contar piada",
)
def contar_piadas(tema: str = "") -> dict:
    return {
        "ok": True,
        "message": f"Piada sobre {tema or 'programação'}: ...",
        "display": "Piada contada",
    }
```

Regras simples: retorne um `dict` com `ok` (bool), `message` (o que o modelo lê) e,
opcionalmente, `display` (texto curto que aparece no chat). Se a ação for perigosa,
passe `requires_approval=True`.

---

## Gerar um `.exe` (opcional)

Dê duplo clique em **`gerar_exe.bat`** (ou rode o comando abaixo). Ele empacota o
app com o ícone `jarvis.ico` (a imagem dourada do núcleo, convertida para o formato
de ícone do Windows):

```powershell
python -m pip install pyinstaller
flet pack main.py --name Jarvis --icon jarvis.ico
```

O executável aparece em `dist/Jarvis.exe`, com a logo do Jarvis. O atalho criado
por `criar_atalho.bat` e a janela do app (ao rodar via `Jarvis.bat`) também usam a
mesma imagem (`jarvis_logo.png`).

---

## Problemas comuns

| Problema | Solução |
|---|---|
| "Não encontrei o aplicativo X" | Peça para o Jarvis **listar os aplicativos** e use o nome do menu iniciar |
| App abre e fecha na hora | Confira se ele está realmente instalado (o Jarvis só confirma depois de abrir) |
| Erro 401 / 403 | API key inválida ou sem créditos no provedor |
| Erro 429 | Limite de uso do provedor; tente outro modelo ou aguarde |
| Ollama não conecta | Rode `ollama serve` e confira `ollama list` |
| Janela não abre | Rode `python -m jarvis` no terminal para ver o erro e olhe `%APPDATA%\Jarvis\jarvis.log` |
| Microfone não aparece | Instale `SpeechRecognition` **e** `pyaudio` |
