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

## Pendente — ÚLTIMA COISA A RETOMAR (abrir apps no Android)

Relato do usuário após instalar a v1.0.4: "eu peço pra abrir app e não funciona; pedi pra
abrir alguns e precisa de permissão, não dá certo". Exemplo concreto: **pediu para abrir a
câmera, com permissão de câmera já concedida, e não abriu**. Ficou para outro dia; **não
alterar código agora, só anotar**. Diagnóstico já feito para não repetir pesquisa:

- O APK v1.0.4 tem `targetSdkVersion=35`, permissões de câmera/microfone/localização/storage e
  `<queries>` **apenas** para `GET_CONTENT */*` (não declara `VIEW https` nem pacotes).
- `_launch()` já usa `page.launch_url(url, web_window_name="_blank")`, que no Flet 0.28.3
  (`reducers.dart` + `utils/launch_url.dart`) força `LaunchMode.externalApplication`. O
  `url_launcher` do Android faz `activity.startActivity(Intent.ACTION_VIEW, uri)` direto (não
  passa por `canLaunchUrl`), então `<queries>` não bloqueia o `startActivity` em si.
- `open_app` (em `jarvis_mobile/tools.py`) **só conhece 16 apps** (`_PACKAGES` em
  `jarvis_mobile/policy.py`) e **só abre se o pacote estiver em `mobile_allowed_apps`**
  (whitelist em Ajustes > Apps que o Jarvis pode abrir). Apps fora do catálogo respondem
  "Não conheço o app... Diga o nome do pacote"; apps desmarcados respondem "Você não permitiu
  o Jarvis abrir ... Marque esse app em Ajustes > Apps permitidos" — esta é a provável origem
  da mensagem de "precisa de permissão".
- Abertura direta por pacote: `intent:#Intent;package=...;end` **não funciona** via
  `startActivity` (só o Chrome interpreta `intent:`). Alternativa universal sem plugin nativo:
  `market://launch?id=<package>` (Google Play), mas depende do Play Store e, em devices sem
  Play Services falha. A solução robusta exigiria plugin nativo Android
  (`PackageManager.getLaunchIntentForPackage`) ou declarar `<queries>` de `VIEW` no build.
- Caso da câmera (exemplo confirmado): `open_app("câmera")` resolve para `com.android.camera2`,
  que **não tem entrada em `_APP_LINKS`**, então cai no `intent:#Intent;package=...;end` que
  falha. Além disso cada fabricante usa um pacote diferente (Samsung `com.sec.android.app.camera`,
  Xiaomi `com.android.camera`, Pixel `com.google.android.GoogleCamera`, etc.), e o botão 📷 da
  interface usa `intent:#Intent;action=android.media.action.IMAGE_CAPTURE;end`, também não
  resolvido por `ACTION_VIEW`. Ter a permissão `CAMERA` concedida **não ajuda a abrir o app**
  (ela é para captura via plugin, não para lançar a activity).
- Ideia do usuário para a solução (registrada, **não implementada**): "dar pra ele scannear os
  apps e conceder permissão". Ou seja, na tela de Ajustes um botão **Scanear apps** que lista
  os apps realmente instalados no celular (em vez do catálogo fixo de 16) e deixa marcar quais
  o Jarvis pode abrir, com detecção automática do pacote de câmera do fabricante.
  - Viabilidade: o Flet 0.28.3 **não expõe** `PackageManager` nem lançamento por pacote (só
    `page.launch_url` / `can_launch_url`). Para varrer e abrir apps de verdade é preciso um
    plugin nativo Android (Kotlin/Java + MethodChannel: `queryIntentActivities` /
    `getLaunchIntentForPackage` + `startActivity`), e declarar `<queries>` (ou
    `QUERY_ALL_PACKAGES`, sujeito à política da Play Store) no manifest do build.
  - Sobre "conceder permissão": o app **não pode conceder** permissões do Android em nome do
    usuário; pode apenas pedir as suportadas pelo Flet (microfone/localização/fotos) e abrir
    a tela de Permissões do sistema para o usuário liberar. A whitelist de apps é controle
    interno do Jarvis, não permissão do Android.
- Ao retomar: pedir ao usuário **quais apps** e a **mensagem exata / `jarvis_mobile.log`**;
  ampliar o catálogo (TikTok, Uber, iFood, Discord, X, LinkedIn, Mercado Livre, bancos, etc.),
  aceitar nome de pacote explícito (`com.empresa.app`), revisar se a whitelist está marcada e
  considerar fallback `market://launch?id=` + `<queries>` no `flet build apk`.

### Pesquisa feita — melhor forma de implementar (para outra dia, NÃO fazer agora)

Fontes: Android Developers (package visibility / `<queries>` / `getLaunchIntentForPackage`),
código do `flet_cli` 0.28.3 e do `flet-build-template` v0.28.3, `url_launcher` Android.

1. **Fato importante do Android:** `startActivity` com intent explícito **funciona mesmo sem
   `<queries>`** ("You can start another app's activity using either an implicit or explicit
   intent regardless of whether that app is visible to your app"). `<queries>` só é necessário
   para **listar/consultar** os apps instalados. Não precisa `QUERY_ALL_PACKAGES` (política
   restritiva da Google Play); basta o `<queries>` mínimo de launcher:
   ```xml
   <queries>
     <intent>
       <action android:name="android.intent.action.MAIN" />
       <category android:name="android.intent.category.LAUNCHER" />
     </intent>
   </queries>
   ```
2. **O Flet 0.28.3 não tem API Python para `PackageManager` nem MethodChannel arbitrário.**
   O `flet_cli` 0.28.3 aceita `--template <dir>` (cookiecutter) e o template v0.28.3 tem
   `MainActivity.kt` vazio (`class MainActivity: FlutterActivity()`) e `AndroidManifest.xml`
   editável. Ou seja, dá para injetar código nativo **via template de build customizado**
   (cópia local do `flet-build-template` v0.28.3, passada por `--template` no `gerar_apk.bat`
   e no CI).
3. **Ponte mais simples e robusta (sem MethodChannel):** Activity própria exportada no app,
   acionada pelo próprio `page.launch_url(..., web_window_name="_blank")` que já funciona:
   - `<activity android:name=".JarvisBridgeActivity" android:exported="true">` com
     `<intent-filter><action ACTION_VIEW/><category DEFAULT/><data android:scheme="jarvis"
     android:host="bridge"/></intent-filter>`.
   - `jarvis://bridge?action=open&package=<pkg>` → `getLaunchIntentForPackage(pkg)` (fallback
     `getLaunchIntentSenderForPackage` no Android 12+) → `startActivity(...)` → `finish()`.
     Resolve **câmera de qualquer fabricante**, apps fora do catálogo e pacotes explícitos.
   - `jarvis://bridge?action=scan` → `queryIntentActivities(MAIN/LAUNCHER)` grava
     `installed_apps.json` em `filesDir` (mesmo UID do processo Python do Flet, sem permissão
     extra); Python lê esse arquivo para popular "Scanear apps" e a whitelist em Ajustes.
   - `jarvis://bridge?action=settings&package=<pkg>` → `ACTION_APPLICATION_DETAILS_SETTINGS`
     (tela de Permissões do Android para o usuário liberar o que o sistema exige).
   - Vantagem: não depende de Play Store, não depende de `QUERY_ALL_PACKAGES`, não depende de
     ponte WebSocket/MethodChannel e funciona com o Flet 0.28.3 atual.
4. **Sobre "conceder permissão":** nenhum app pode conceder permissões de outro/app em nome do
   usuário. O que dá para fazer: pedir `CAMERA`/`RECORD_AUDIO`/`LOCATION`/`PHOTOS` via
   `PermissionHandler` (já existe), abrir a tela de Permissões do sistema (`action=settings`
   acima) e, se necessário, `ACTION_MANAGE_APP_ALL_FILES_ACCESS_PERMISSION` / otimização de
   bateria. A whitelist de apps continua sendo controle interno do Jarvis.
5. **Alternativa mais fraca (só se não quiser template customizado):**
   `market://launch?id=<pkg>` via `launch_url` usa o Google Play para abrir o app, mas falha
   sem Play Services / Instant Apps desativado e pode abrir a página da loja em vez do app.
6. **Plano de implementação futura:** (a) commitar template customizado v0.28.3 com
   `JarvisBridgeActivity.kt` + `<queries>` launcher; (b) passar `--template` no `gerar_apk.bat`
   e CI; (c) `jarvis_mobile/android_bridge.py` (só ativo no Android, usa `_launch` + lê
   `installed_apps.json`); (d) botão "Scanear apps" em Ajustes + whitelist dinâmica;
   (e) `open_app` usa `jarvis://bridge?action=open&package=...` e câmera detectada pelo
   pacote real; (f) testes com mocks sem Android.
