# Notas — versão Android (retomada)

## Onde parou

Última edição de código em `jarvis_mobile/app.py`, dentro de `save_settings()`:

```python
entry["fallback_model"] = self.fallback_dropdown.value or ""
```

Isso grava o "modelo alternativo" escolhido no dropdown. A partir daqui foi retomada a
verificação e a preparação do push.

## Concluído nesta retomada — abrir apps + segundo plano no Android

Foi implementada a ponte nativa Android (`jarvis://bridge`) via template customizado de
build (`android_template/`), sem depender de Play Store, MethodChannel nem `QUERY_ALL_PACKAGES`.

Arquivos novos:
- `jarvis_mobile/android_bridge.py` — monta URLs `jarvis://bridge?action=...` e lê
  `installed_apps.json` gravado pela ponte nativa.
- `android_template/` — template do Flet (cookiecutter) com:
  - `AndroidManifest.xml`: adiciona `<queries>` MAIN/LAUNCHER, `FOREGROUND_SERVICE`,
    `POST_NOTIFICATIONS`, e a activity `JarvisBridgeActivity` + serviço `JarvisForegroundService`.
  - `JarvisBridgeActivity.kt`: `action=open` (getLaunchIntentForPackage), `action=scan`
    (grava installed_apps.json), `action=settings` (tela de permissões),
    `start_service`/`stop_service`.
  - `JarvisForegroundService.kt`: serviço em primeiro plano com notificação persistente
    (mantém o Jarvis vivo quando sai da tela).
  - `MainActivity.kt` (inalterado).

Mudanças no código existente:
- `jarvis_mobile/tools.py`:
  - `open_app()` agora resolve o pacote pelo catálogo fixo, apps escaneados ou pacote direto,
    e tenta abrir pela ponte nativa primeiro (funciona com câmera de qualquer fabricante e
    apps fora do catálogo fixo), depois link direto (_APP_LINKS), depois `market://launch`
    e por fim `intent:#Intent`.
  - `list_installed_apps()` lista apps escaneados (após "Scanear apps") ou o catálogo fixo.
- `jarvis_mobile/app.py`:
  - `_build_allowed_apps()` tem botão "Scanear apps" e lista apps escaneados + catálogo fixo
    para o usuário marcar na whitelist.
  - `build()` inicia `start_foreground_service()` ao abrir o app (segundo plano).
  - `_scan_apps()` chama a ponte nativa `action=scan`.

Testes: 152 testes OK (`python -m unittest discover -s tests -t .`).

## Onde parou (atualizado)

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

## Concluído depois da retomada

- O botão 📷 tenta abrir o pacote real da câmera detectado pelo escaneamento, usando a ponte
  nativa `action=open`; se nenhum pacote foi encontrado, mantém o fallback antigo.
- Foi adicionada em Ajustes a opção "Manter Jarvis em segundo plano". Ela fica salva no
  `config.json`, inicia ou interrompe o serviço imediatamente ao salvar e respeita a
  preferência também na próxima abertura do app.
- Auditoria final corrigiu falhas que impediam o build/funcionamento:
  - `android_template/` era um template parcial (faltava o bootstrap Flutter e
    `cookiecutter_extensions.py`); agora é o bootstrap completo do `flet-build-template`
    0.28.3 com as alterações nativas por cima.
  - Kotlin: `lines.append` → `lines.add`, imports inúteis removidos, sem dependência de
    `androidx.appcompat`/`androidx.core`, guardas de API para `minSdkVersion=21`, e
    `FOREGROUND_SERVICE_DATA_SYNC` no manifest. Compilação validada por
    `gradlew :app:compileReleaseKotlin` sem erros nem avisos.
  - `launch_bridge()` agora usa `runtime.page` quando chamado pelas ferramentas — antes
    `open_app()` nunca chegava à ponte nativa e caía sempre no fallback de links.
- Catálogo ampliado (TikTok, Uber, 99, iFood, Rappi, Discord, X, LinkedIn, Mercado Livre,
  Shopee, Amazon, Magalu, Shein, Nubank, Itaú, Bradesco, BB, Caixa, Waze, Twitch, Reddit,
  Pinterest, Snapchat, Teams, Zoom, Meet) e `open_app` aceita pacote explícito
  (`com.empresa.app`).
- Ação `settings` ligada à interface: botão "Permissões no Android" e ícone ⚙️ por app em
  Ajustes, além da ferramenta `open_app_settings`.
- Sistema de segundo plano completado no nativo (Kotlin): `JarvisBackground.kt`,
  `JarvisAlarmReceiver.kt` e `JarvisBootReceiver.kt`. Lembretes usam `AlarmManager`
  (`setAndAllowWhileIdle`, sem exigir `SCHEDULE_EXACT_ALARM`) e disparam com a tela
  bloqueada; o serviço é restaurado após boot/atualização. Ajustes pede Notificações e
  ignora otimização de bateria.
- Testes: **164 testes OK** (`python -m unittest discover -s tests -t .`), incluindo
  validação da ponte nativa, pacotes explícitos, alarmes, manifest/template Android e
  toggle do serviço.
- APK final regerado em `build\apk\JarvisMobile.apk` (v1.0.4, build 1798412100) e
  verificado por inspeção do ZIP: classes Kotlin no `classes.dex` e `app.py` atualizado
  dentro de `assets/flutter_assets/app/app.zip`.

## Pendente resolvido — APK público sem chave Fish Audio

- `gerar_apk.bat --public` (ou `JARVIS_PUBLIC_APK=1`) faz `build_mobile_defaults.py` gerar
  `FISH_AUDIO_API_KEY = ""` sem ler o `config.json` do desktop, e salva o resultado em
  `build\apk\JarvisMobile-public.apk` sem sobrescrever o APK privado `JarvisMobile.apk`.
- O build do GitHub (`atualizacoes.yml`) já não injeta a chave do desktop; usa o
  `jarvis_mobile/defaults.py` do repositório, com a chave vazia.
- Testes de regressão em `tests/test_mobile_build.py` cobrem os modos privado e público.

## Fora de escopo

- Wake word em segundo plano (“Jarvis” com a tela desligada) continua fora de escopo:
  exigiria um motor nativo de detecção contínua de voz.
