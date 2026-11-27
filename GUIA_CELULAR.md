# Jarvis para celular (Android)

Versão Flet do Jarvis com ferramentas nativas do celular. O código-fonte fica em
`jarvis_mobile/` e o ponto de entrada é `mobile_main.py`.

## O que funciona

- **Chat e memória**: mesmo cérebro do Jarvis (LLM, histórico, fatos lembrados).
- **Voz**: microfone para ditar + respostas faladas. Síntese com Fish Audio (chave em
  Configurações) ou TTS público como fallback; transcrição pela API OpenAI-compatible
  configurada (Whisper).
- **Chamada por voz**: diga **“Jarvis, ...”**, “Ok Jarvis, ...”, “Ei Jarvis, ...” etc.
  O botão do microfone também aceita o comando sem a palavra de chamada.
- **Arquivos**: listar, buscar (ignora acentos), criar pastas, ler, escrever, mover e
  excluir para a lixeira do Jarvis. Pastas: `downloads`, `documentos`, `imagens`,
  `musicas`, `videos` e `app` (espaço privado).
- **Apps**: abrir WhatsApp, YouTube, câmera, Maps, Gmail, Chrome, loja etc.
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

**APK já gerado neste projeto:** `build\apk\JarvisMobile.apk` (68 MB, pacote
`com.jarvis.app`, label “Jarvis”, com permissões de câmera, microfone, localização e
armazenamento).

Copie o APK para o celular e instale (é preciso permitir “instalar apps desconhecidos”)
ou use `adb install build\apk\JarvisMobile.apk`.

## Permissões

Ao usar pela primeira vez, permita **Microfone**, **Localização** e **Fotos**. Se negar,
as funções correspondentes avisam que não estão disponíveis. Em Android 11+, o acesso a
arquivos de outras pastas é limitado pelo sistema; use o botão de anexar (FilePicker)
quando o sistema pedir acesso a um arquivo específico.

## Configuração

Abra **Ajustes** no app e informe:

- **Provedor/modelo/API key**: a mesma chave usada no desktop.
- **Fish Audio API key** (opcional): voz de melhor qualidade. Sem ela, o app usa um TTS
  público (depende de internet).
- **Falar respostas**: liga a voz nas respostas.

## Testes

```bat
python -m unittest discover -s tests -t .
```

Os testes do celular usam `JARVIS_MOBILE_ROOT` e rodam no Windows, sem Android.
