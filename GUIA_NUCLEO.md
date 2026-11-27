# GUIA TÉCNICO — Núcleo Holográfico e integração com o Jarvis

Este documento explica **como o núcleo holográfico foi implementado e como ele se
comunica com o resto do Jarvis**, para que qualquer alteração futura seja feita com
segurança. O código vivo está em `jarvis/ui/nucleo_holografico.py` e a integração
em `jarvis/ui/app.py`.

---

## 1. Visão geral (arquitetura)

O núcleo é uma esfera 3D desenhada com **pygame + numpy**, mas **não abre janela
própria**. Ele roda em uma thread separada, desenha cada quadro em memória e
entrega PNGs (com transparência) para o Flet exibir dentro da janela principal.

```
 Thread do agente  ──events──>  JarvisApp (thread/loop do Flet)
                                   │
                     set_state()/feed()  (só gravam números)
                                   ▼
                     HologramRenderer (thread pygame)
                     TechOrb.update() + TechOrb.draw()
                                   │
                          PNG + PNG miniatura
                                   ▼
                  _pump_hologram() ──> holo_big / holo_small
                                   ▼
                            page.update()
```

**Pontos de entrada (o que chama o quê):**

| Onde | O que faz |
|---|---|
| `JarvisApp.__init__` (`app.py:120`) | Cria `HologramRenderer(720, 12)` e registra `page.on_close` para parar a thread. |
| `JarvisApp.__init__` (`app.py:135`) | Inicia a task `_pump_hologram`, que entrega os quadros ao Flet. |
| `_set_core_mode()` (`app.py:674`) | Traduz `idle/processing/responding` → `set_state()` do renderer + texto `REPOUSO/PROCESSANDO/RESPONDENDO` na barra lateral. |
| `_send()` (`app.py:1201`) | Chama `_set_core_mode("processing")`. |
| `_finish()` (`app.py:1350`) | Chama `_set_core_mode("responding")` e inicia `_feed_hologram` + `_respond_then_idle`. |
| `_fail()` / `_cancelled()` | Voltam para `_set_core_mode("idle")`. |

A thread do agente **nunca toca diretamente na UI nem no pygame**: ela só publica
eventos na fila (`self.events`), que o `_pump` do Flet consome. O núcleo usa o
mesmo padrão: `set_state()` e `feed()` apenas gravam valores pendentes; quem os
aplica é a thread do renderer.

---

## 2. O renderer (`HologramRenderer`)

`jarvis/ui/nucleo_holografico.py`, classe `HologramRenderer` (final do arquivo).

- `size=720`, `fps=12` por padrão no app.
- `start()` cria a thread `_run` (daemon). `stop()` sinaliza o `threading.Event`.
- `_run()`:
  1. Define globais de desenho (`W`, `H`, `CX`, `CY`, `SCALE`, `UI_SCALE`).
  2. `pygame.init()` + `pygame.display.set_mode((1,1))` com `SDL_VIDEODRIVER=dummy` (sem janela visível).
  3. Cria o `TechOrb` e uma `Surface` fora da tela.
  4. A cada frame: aplica estado/pulso pendente, `orb.update(dt)`, `orb.draw(screen)`.
  5. Converte o frame RGB em RGBA: **o brilho vira opacidade**, o fundo preto vira
     transparente (linha: `alpha = np.clip(rgb.max(axis=2) * 1.7, 0, 255)`).
  6. Gera **dois PNGs**: o principal (720×720) e a miniatura (150×150) — a miniatura
     é gerada aqui para não enviar a imagem grande duas vezes pelo socket do Flet.
  7. Publica em `self._frame` e `self._frame_small`.
- O loop inteiro está dentro de `try/except Exception` com `logging.exception`:
  se der erro, a thread registra no log em vez de morrer silentemente e congelar
  o núcleo.
- **Não chama `pygame.quit()`** no fim: isso desinicializaria o `pygame.mixer` usado
  pela voz do Fish Audio no mesmo processo.

### Propriedades consumidas pelo app
- `hologram.frame` → PNG grande → `holo_big.src_base64`
- `hologram.frame_small` → PNG miniatura → `holo_small.src_base64`
- `hologram.set_state("idle"|"processing"|"responding")`
- `hologram.feed(0.0..1.0)` → pulso extra.

---

## 3. Os três estados (o "coração" da animação)

Em `nucleo_holografico.py`, `PARAMS` define os parâmetros de cada estado:

| Estado | `speed` | `glow` | `pulse_hz` | `sparks` | `flow` | `wave_every` |
|---|---|---|---|---|---|---|
| `IDLE` (repouso) | 1.0 | 1.0 | 0.30 | 0.6 | 0.8 | 3 |
| `PROCESSING` | 3.6 | 1.55 | 2.20 | 2.4 | 3.2 | 1 |
| `RESPONDING` | 1.8 | 1.30 | 0.90 | 1.3 | 1.7 | None |

- **`set_state()`** compara com o estado atual; se mudou, zera `wave_clock` e cria
  uma onda de energia (`spawn_wave(0.9)`) como "estalo" de transição.
  Aceita strings em português e inglês; um valor desconhecido cai em `IDLE` (não
  derruba a thread).
- **`update(dt)`** interpola suavemente (`k = 1 - exp(-dt*2.2)`) os parâmetros do
  estado atual, acumula fases (rotação, fluxo, faíscas, pulso) e calcula `level`
  (intensidade luminosa). No estado `RESPONDING`, `level` recebe `+0.75 * env`,
  onde `env` é o envelope do áudio/tokens vindos de `feed()`.
- **`feed(amplitude)`** atualiza `_amp_in` (máximo) e, se `amplitude > 0.7` e o
  estado for `RESPONDING`, cria uma onda (limitada a uma a cada 0.25 s).
- **Ondas** (`self.waves`): pares `[idade, força]` com vida de `WAVE_LIFE=1.4 s`;
  em `draw()` viram círculos expansivos e um realçe nas partículas cuja distância
  ao centro bate com o raio da onda.

---

## 4. O desenho da esfera (`TechOrb.draw`)

Ordem de composição (importante para profundidade e brilho):

1. **Partículas** (`ParticleSet.render`) — acúmulo aditivo em `np.add.at(buf, ...)`:
   - casca (`N_SHELL=1900`) + interior (`N_INNER=800`) + poeira externa (`N_DUST=500`);
   - cada partícula cintila, " circulating flow" e recebe o realçe das ondas;
   - brilho por profundidade (`fade(z)`) — o que está à frente brilha mais.
2. **Anéis** (`Ring` / `_draw_ring`) — 12 anéis com estilos `solid`, `dash`,
   `arcs`, `ticks`, girando em sentidos/velocidades diferentes.
3. **Arcos de energia e raios** (`ArcSet` / `_draw_arcs`) — 150 arcos na superfície
   e 48 raios do núcleo até a casca, que acendem/apagam (`level()`) e têm faíscas
   correndo por eles (`spark_phase`).
4. **Órbitas** com cometas (`_draw_orbits`) — 8 elipses inclinadas no 3D.
5. **Circuitos** (`_build_circuits`/`_draw_circuits`) — 46 trilhas ortogonais nas
   extremidades com nós piscando.
6. **Polígonos holográficos** (`_draw_polys`) — 20 pequenos triângulos/hexágonos.
7. **Bloom** — dois downscales (`W//4` e `W//12`) reescalados e somados com
   `BLEND_ADD`, criando o brilho difuso.
8. **Núcleo central** (`_draw_core`) — três sprites de glow (`spr_halo`, `spr_mid`,
   `spr_hot`) + círculo branco, todos dimensionados por `self.level`.

**Matemática 3D:** `rx/ry/rz` geram matrizes de rotação; `project()` aplica a
rotação e faz perspectiva com `CAM=5.0` e `SCALE` (proporcional ao tamanho);
`fade(z)` atenua o que está atrás.

---

## 5. Globais e o cuidado necessário ⚠️

O módulo ainda usa **globais mutáveis** para os parâmetros de desenho:

```python
W = H = 900
CX = CY = 450
SCALE = 205.0
UI_SCALE = 1.0
```

Eles são reescritos por `HologramRenderer._run()` conforme o tamanho do renderer.
**Regra importante:** o app cria **apenas uma** instância de `HologramRenderer`.
Se você criar duas ao mesmo tempo (ou reativar a antiga `HologramWindow`, que
existe no arquivo mas não é usada pelo app), a última a escrever os globais
redefine o desenho da outra — causando distorção ou exceções no `np.add.at`.

Também existe `TechOrb.rotate()` / `draw_hud()` / `fake_voice()` / `HologramWindow`
que são **código da versão com janela separada**, mantidos no arquivo mas
**não usados pelo produto**. Não são chamados pelo `app.py`.

Se precisar de múltiplas instâncias no futuro, refatore: passe `size` no
construtor de `TechOrb` e transforme `project`/`draw_*` em métodos que usam
`self.W/self.CX/self.SCALE`.

---

## 6. Integração com a voz (Fish Audio)

`jarvis/voice.py`:
- `speak(text, language, config)` escolhe o motor por `config.tts_engine`:
  - `"fish"` → `speak_fish()` → `POST https://api.fish.audio/v1/tts` com header
    `model: s2.1-pro-free`, corpo `{text, format: mp3, language, reference_id}`;
    salva o MP3 em `%APPDATA%\Jarvis\voz\` e toca com `pygame.mixer`.
  - `"windows"` → `pyttsx3` local.
- `voice_ready(config)` é a **única** checagem de disponibilidade, usada pelo
  switch de configurações e pela ferramenta `speak_text` (`tools/extra.py`).
  Para Fish exige chave (config ou `FISH_AUDIO_API_KEY`); para Windows exige pyttsx3.
- A UI chama `speak(text, ..., self.config)` em `_finish()` (`app.py:1361`).
  **Não reaplique a antiga condição `and tts_available()`** — ela bloqueava o Fish
  Audio quando pyttsx3 não estava instalado.

---

## 7. Persistência e concorrência

- `Config.save()` (`config.py`) e `save_sessions()` (`core/sessions.py`) escrevem
  em arquivos temporários com nome único (`tempfile.mkstemp`) e `os.replace`.
  `Config.save()` usa `self._lock`. Isso evita corrupção quando a UI salva enquanto
  a thread do agente escreve.
- `0` é valor válido para temperatura: use
  `value if value is not None else padrão`, nunca `value or padrão`.
- `Config.provider()` normaliza IDs desconhecidos para `openai`.

---

## 8. Como testar sem quebrar

```powershell
python -m py_compile jarvis\ui\nucleo_holografico.py jarvis\ui\app.py
python -m unittest discover -s tests -v
python -m jarvis
```

Os testes cobrem: transição de estados, estado inválido (não derruba), calculadora
segura (inclusive `inf`), `speak_text` com config ruim, persistência de preferências
e descoberta de modelos. Para testar o renderer isoladamente, use
`HologramRenderer(300, 15).start()` — ele imprime `"frame bytes > 0"` quando ok.

**Atenção ao encerrar:** o shell pode reportar "comando concluído" para o launcher
`python -m jarvis` enquanto o app continua aberto em `pythonw.exe`/`flet.exe`.
Confira sempre `Get-Process | Where-Object {$_.ProcessName -eq 'flet'}` antes de
concluir que o app fechou.

---

## 9. Histórico resumido das decisões

1. O reactor Flet original foi **removido** (`reactor.py` não existe mais); restou
   um `.pyc` órfão em `__pycache__` que pode ser apagado.
2. O núcleo pygame veio de um script independente e foi adaptado para rodar **sem
   janela**, com transparência e miniatura.
3. O layout final tem três colunas: sidebar | núcleo gigante | chat estreito
   (janela 1500×820, chat 460 px).
4. A thread do núcleo tem `try/except` e **não** chama `pygame.quit()`.
5. A voz Fish Audio usa a chave configurada e `s2.1-pro-free`; o switch respeita
   `voice_ready()`.
