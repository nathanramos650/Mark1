# Atualizações automáticas via GitHub

Como o repositório é **privado**, o Jarvis usa um **token de acesso** para consultar a
API do GitHub. O token fica salvo nas configurações locais e **nunca** é enviado ao
modelo de IA nem registrado em log.

## Como funciona

1. Você altera o código e dá `push` para `main`.
2. O workflow `.github/workflows/atualizacoes.yml` gera `Jarvis.exe` (Windows) e
   `JarvisMobile.apk` (Android) e publica uma **release** com os dois arquivos mais
   um `update.json` (versão, notas e hashes SHA256).
3. O Jarvis (desktop e celular) consulta a última release ao abrir — ou quando você
   toca em **Verificar agora** — e avisa se houver versão mais nova.
4. No desktop, **Baixar e instalar** baixa o exe, valida o SHA256 e reinicia o app com
   a nova versão. No celular, baixa o APK e abre o instalador.

## 1. Criar o token (uma vez)

1. No GitHub: **Settings → Developer settings → Personal access tokens → Fine-grained tokens**.
2. **Generate new token**, nome `Jarvis Updates`, expiração conforme preferir.
3. Repository access: **Only select repositories** → `nathanramos650/Mark1`.
4. Permissions → Repository permissions: **Contents: Read-only** (cobre releases e
   arquivos) e **Metadata: Read-only**.
5. Copie o token gerado (`github_pat_...`).

## 2. Configurar no app

- **Desktop:** Configurações → card **Atualizações (GitHub)** → preencha
  `nathanramos650/Mark1` no repositório, cole o token e marque **Verificar ao abrir**.
  Clique em **Salvar preferências** e depois em **Verificar agora**.
- **Celular:** Ajustes → seção **Atualizações via GitHub** → mesmos campos → **Salvar**.

## 3. Publicar uma versão nova

Edite `jarvis/version.py`:

```python
__version__ = "1.0.1"
```

Faça commit e push. O workflow gera a release `v1.0.1` com os artefatos. Se a versão
não mudar, os arquivos da release são atualizados (`--clobber`), mas o app não avisa —
por isso **sempre suba o número da versão** quando quiser notificar os usuários.

Acompanhe em **Actions** no GitHub. Se o job `release` falhar, verifique as permissões
do workflow (`contents: write`, já configuradas).

## Solução de problemas

| Mensagem no app | Causa provável | O que fazer |
|---|---|---|
| Token inválido ou sem permissão | Token errado, expirado ou sem acesso ao repo | Gerar novo token com `Contents: Read-only` |
| Nenhuma release encontrada | Nenhum push processado ainda | Rodar o workflow manualmente (`workflow_dispatch`) |
| Falha na verificação de integridade | Download corrompido | Tentar de novo; se persistir, refazer o push |
| APK não instala | Android bloqueia fontes desconhecidas | Permitir “instalar apps desconhecidos” para o Jarvis |

## Segurança

- Use um token **de leitura**, nunca um token clássico com escopo amplo.
- O token é guardado em `%APPDATA%\Jarvis\config.json` (desktop) ou no armazenamento
  privado do app (celular). Não compartilhe esse arquivo.
- Se o token vazou, revogue-o no GitHub e gere outro.
