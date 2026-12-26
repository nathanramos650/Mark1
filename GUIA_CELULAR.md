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
- **Apps**: abrir WhatsApp, YouTube, Maps, Gmail, Chrome, loja etc. por links que o Android
  entrega ao app instalado. Em **Ajustes > Apps que o Jarvis pode abrir** você escolhe quais
  apps o assistente tem permissão para abrir (botões "Todos" / "Nenhum" e uma chave por app).
  Apps desmarcados são bloqueados e o Jarvis avisa em vez de fingir que abriu.
- **Internet**: pesquisar (resultados em texto), ler páginas, abrir links, baixar arquivos.
- **Câmera/fotos**: botão da câmera abre o app de foto; botão de galeria anexa a imagem.
- **Localização** e **lembretes** (timer).

## O que NÃO funciona no celular

- Ferramentas exclusivas do Windows (desligar o PC, brilho, PowerShell, janelas, lixeira
  do Windows). Elas continuam no app desktop.
- **Wake word em segundo plano** (como “Ok Google” com a tela desligada): o Flet não
  fornece um motor de detecção contínua nem serviço em background. A palavra “Jarvis”
  funciona enquanto o app está aberto (modo escuta/fala). Para ativação em segundo plano
  seria preciso um plugin Android nativo com modelo de wake word.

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
do celular — sem `flet-desktop`, `pygame`, `psutil` etc., que não existem para Android —
e depois copia o APK para **`build\apk\JarvisMobile.apk`**.

O APK sai em `build\apk\JarvisMobile.apk` (pacote `com.jarvis.app`, versão lida de
`jarvis/version.py`, atualmente `1.0.4`). Tanto o script local quanto o GitHub usam
`--build-number` com o timestamp em segundos, para o Android aceitar instalar por cima
da versão anterior sem reclamar de downgrade.

Copie o APK para o celular e instale (é preciso permitir “instalar apps desconhecidos”)
ou use `adb install build\apk\JarvisMobile.apk`.

## Permissões

Ao usar pela primeira vez, permita **Microfone**, **Localização** e **Fotos**. Se negar,
as funções correspondentes avisam que não estão disponíveis. Em Android 11+, o acesso a
arquivos de outras pastas é limitado pelo sistema; use o botão de anexar (FilePicker)
quando o sistema pedir acesso a um arquivo específico.

## Configuração

Abra **Ajustes** no app e informe:

- **Provedor/modelo/API key**: a mesma chave usada no desktop. O celular tem um
  `config.json` próprio — a configuração do PC **não é copiada automaticamente**.
- **Testar conexão**: confirma a chave antes de usar o chat.
- **Fish Audio API key**: o `gerar_apk.bat` já injeta no APK a chave salva no desktop,
  então o campo vem preenchido. Atenção: isso significa que a chave fica dentro do APK —
  qualquer pessoa com o arquivo consegue lê-la. Se for compartilhar o APK, limpe o campo
  antes de gerar. Sem chave, o app usa um TTS público.
- **Arquivos**: copiar, ver informações, data/hora e dados do aparelho também funcionam.
- **Falar respostas**: liga a voz nas respostas.
- **Voz por microfone**: a transcrição usa o provedor ativo quando compatível e,
  se falhar, tenta OpenAI/Groq (quando há chave salva). Sem nenhum desses, use o teclado.
- **Apps que o Jarvis pode abrir**: marque/desmarque os apps liberados para o assistente e
  toque em **Salvar**.
- **Atualizações via GitHub**: não exigem token em repositório público; em repositório privado,
  informe o token. Na verificação ao abrir, sem token o app não consulta a API.
- **Modelos sem ferramentas**: se o modelo escolhido (comum entre os `:free` do OpenRouter)
  não suporta chamadas de ferramenta, o Jarvis avisa uma vez e continua só conversando, em vez
  de travar com erro. Para abrir apps ou mexer em arquivos, escolha outro modelo.
- **Lembretes**: o aviso só aparece com o Jarvis aberto na tela; com o app em segundo plano ou
  celular bloqueado o Android pode pausar o timer.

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
