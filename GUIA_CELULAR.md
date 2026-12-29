# Jarvis para celular (Android)

Versão Flet do Jarvis com ferramentas nativas do celular. O código-fonte fica em
`jarvis_mobile/` e o ponto de entrada é `mobile_main.py`.

## O que funciona

- **Chat e memória**: mesmo cérebro do Jarvis (LLM, histórico, fatos lembrados).
- **Núcleo holográfico**: no topo do chat, com anéis, partículas e brilho iguais aos do
  desktop, e cores para repouso/processando/respondendo. Pausa em segundo plano. Tenta
  usar o renderizador pygame do desktop e cai para a versão nativa se o pacote não existir
  no Android (é o caso neste build).
- **Cancelar / Parar**: botão ⏹ durante a resposta interrompe a espera pelo modelo mesmo que a
  requisição esteja demorando, e não mistura a resposta antiga com a próxima mensagem.
- **Modelos**: seleção por dropdown com "Buscar modelos" — não é preciso digitar o ID.
- **HTTP 429**: se o modelo der limite de requisição, o app troca para o "modelo alternativo"
  escolhido em Ajustes (ou para outro provedor com chave salva) e avisa no chat. Modelos
  `:free` do OpenRouter têm limite compartilhado; uma chave gratuita do Gemini/Groq é mais
  estável.
- **Voz**: microfone para ditar + respostas faladas. Síntese com Fish Audio (chave em
  Configurações) ou TTS público como fallback; transcrição pela API OpenAI-compatible
  configurada (Whisper).
- **Chamada por voz**: diga **“Jarvis, ...”**, “Ok Jarvis, ...”, “Ei Jarvis, ...” etc.
  O botão do microfone também aceita o comando sem a palavra de chamada.
- **Arquivos**: listar, buscar (ignora acentos), criar pastas, ler, escrever, mover e
  excluir para a lixeira do Jarvis. Pastas: `downloads`, `documentos`, `imagens`,
  `musicas`, `videos` e `app` (espaço privado).
- **Apps**: abre qualquer app instalado pela ponte nativa `jarvis://bridge` (Activity Kotlin
  injetada via `android_template/`), usando `getLaunchIntentForPackage` — resolve a câmera de
  qualquer fabricante, apps fora do catálogo e nomes de pacote explícitos (`com.empresa.app`),
  sem Play Store nem `QUERY_ALL_PACKAGES`. Em **Ajustes > Apps que o Jarvis pode abrir**, toque
  em **Scanear apps** para listar os apps realmente instalados, marque os liberados (botões
  "Todos" / "Nenhum" e uma chave por app) e use o ícone ⚙️ ao lado de cada app para abrir a
  tela de Permissões do Android. Apps desmarcados são bloqueados e o Jarvis avisa em vez de
  fingir que abriu. Catálogo ampliado (TikTok, Uber, iFood, Discord, X, LinkedIn, Mercado
  Livre, bancos etc.), com fallback para links diretos e `market://launch`.
- **Internet**: pesquisar (resultados em texto), ler páginas, abrir links, baixar arquivos.
- **Câmera/fotos**: botão da câmera abre o app de foto; botão de galeria anexa a imagem.
- **Localização** e **lembretes** (timer): agendados no `AlarmManager` nativo, disparam mesmo
  com o Jarvis em segundo plano ou o celular bloqueado.
- **Segundo plano**: serviço em primeiro plano (`JarvisForegroundService`) com notificação
  persistente mantém o Jarvis vivo ao trocar de app ou bloquear a tela; opção "Manter Jarvis
  em segundo plano" em Ajustes, com restauração automática após reinício ou atualização do APK.

## O que NÃO funciona no celular

- Ferramentas exclusivas do Windows (desligar o PC, brilho, PowerShell, janelas, lixeira
  do Windows). Elas continuam no app desktop.
- **Wake word em segundo plano** (como “Ok Google” com a tela desligada): a palavra “Jarvis”
  funciona enquanto o app está aberto (modo escuta/fala). O serviço em primeiro plano mantém
  o processo vivo e os lembretes funcionam em segundo plano, mas a detecção contínua de voz
  exigiria um motor de wake word nativo (não incluído).

## Gerando o APK

### Pré-requisitos no Windows

Flet 0.28.3 (`pip install -r requirements.txt`). No primeiro build o próprio Flet baixa
o **Flutter SDK**, o **JDK 17** e o **Android SDK** (pode demorar e usar ~1 GB). Se o
Flet não encontrar o SDK, defina `JAVA_HOME` e `ANDROID_HOME` manualmente — o
`gerar_apk.bat` já aproveita os caminhos padrão (`%USERPROFILE%\java\17.0.13+11` e
`%USERPROFILE%\Android\sdk`).

### Comando

```bat
gerar_apk.bat
```

O script monta uma pasta temporária (`build\mobile_app`) com um `requirements.txt` só
do celular — sem `flet-desktop`, `pygame`, `psutil` etc., que não existem para Android —,
usa o template customizado `android_template/` (bootstrap Flutter 0.28.3 + ponte nativa
Kotlin) via `--template` e depois copia o APK para **`build\apk\JarvisMobile.apk`**.

O APK sai em `build\apk\JarvisMobile.apk` (pacote `com.jarvis.app`, versão lida de
`jarvis/version.py`, atualmente `1.0.4`). Tanto o script local quanto o GitHub usam
`--build-number` com o timestamp em segundos, para o Android aceitar instalar por cima
da versão anterior sem reclamar de downgrade.

Copie o APK para o celular e instale (é preciso permitir “instalar apps desconhecidos”)
ou use `adb install build\apk\JarvisMobile.apk`.

## Permissões

Ao usar pela primeira vez, permita **Microfone**, **Localização**, **Fotos** e
**Notificações** (botão "Pedir permissões" em Ajustes). Para o Jarvis continuar ativo e
avisar lembretes com a tela bloqueada, use **"Permissões no Android"** e desative a
otimização de bateria do Jarvis. O ícone ⚙️ ao lado de cada app em Ajustes abre a tela de
Permissões do Android daquele app. Se negar, as funções correspondentes avisam que não
estão disponíveis. Em Android 11+, o acesso a arquivos de outras pastas é limitado pelo
sistema; use o botão de anexar (FilePicker) quando o sistema pedir acesso a um arquivo
específico.

## Configuração

Abra **Ajustes** no app e informe:

- **Provedor/modelo/API key**: a mesma chave usada no desktop. O celular tem um
  `config.json` próprio — a configuração do PC **não é copiada automaticamente**.
- **Testar conexão**: confirma a chave antes de usar o chat.
- **Fish Audio API key**: o `gerar_apk.bat` já injeta no APK a chave salva no desktop,
  então o campo vem preenchido. Atenção: isso significa que a chave fica dentro do APK —
  qualquer pessoa com o arquivo consegue lê-la. Para compartilhar, gere um APK público com
  `gerar_apk.bat --public` (salvo em `build\apk\JarvisMobile-public.apk`, sem a chave; o APK
  privado `JarvisMobile.apk` permanece intacto). Sem chave, o app usa um TTS público.
- **Arquivos**: copiar, ver informações, data/hora e dados do aparelho também funcionam.
- **Falar respostas**: liga a voz nas respostas.
- **Voz por microfone**: a transcrição usa o provedor ativo quando compatível e,
  se falhar, tenta OpenAI/Groq (quando há chave salva). Sem nenhum desses, use o teclado.
- **Apps que o Jarvis pode abrir**: toque em **Scanear apps**, marque/desmarque os apps
  liberados para o assistente e toque em **Salvar**. O ícone ⚙️ abre as permissões do app
  no Android.
- **Manter Jarvis em segundo plano** (ativado por padrão): inicia o serviço em primeiro
  plano com notificação persistente; ao desativar, o serviço para imediatamente.
- **Atualizações via GitHub**: não exigem token em repositório público; em repositório privado,
  informe o token. Na verificação ao abrir, sem token o app não consulta a API.
- **Modelos sem ferramentas**: se o modelo escolhido (comum entre os `:free` do OpenRouter)
  não suporta chamadas de ferramenta, o Jarvis avisa uma vez e continua só conversando, em vez
  de travar com erro. Para abrir apps ou mexer em arquivos, escolha outro modelo.
- **Lembretes**: no Android o timer é agendado no `AlarmManager` e o aviso aparece mesmo com
  o app em segundo plano ou celular bloqueado (desde que as Notificações estejam liberadas e
  a otimização de bateria não bloqueie o Jarvis).

## Atualizando um APK já instalado

O app baixa o APK novo em `Download/JarvisMobile.apk` e mostra o passo a passo: abra o app
**Arquivos**, toque no APK e confirme a instalação (o Android não permite instalar a partir
da pasta privada do app). Se o botão não responder na versão antiga, baixe o APK da release
do GitHub e instale manualmente uma vez.

Em caso de erro, o app registra o que aconteceu em `JarvisMobile/Jarvis/jarvis_mobile.log`
(e `erro_inicializacao.txt` se falhar ao abrir). A tela Ajustes mostra a versão instalada.

## Testes

```bat
python -m unittest discover -s tests -t .
```

Os testes do celular usam `JARVIS_MOBILE_ROOT` e rodam no Windows, sem Android.
