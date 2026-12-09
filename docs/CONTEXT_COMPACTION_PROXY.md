# Proxy de compactacion (v3)

> Estado: implementado en `feature/context-compactor` (`src/npsc_proxy.py`,
> `src/compaction_summary_cache.py`). Complementa a `docs/CONTEXT_COMPACTION.md`:
> alli el compactor es una funcion/CLI, aqui es un **servicio HTTP** que cualquier
> cliente compatible con Ollama puede usar sin cambiar codigo.

## Que es y que no es

Es un proxy local que se sienta entre el cliente (Hermes, Open WebUI, `ollama run`
con `--host`, scripts con `requests`) y el servidor Ollama. Solo transforma
`POST /api/chat`: si el historial supera el umbral de la politica, lo compacta,
lo verifica y lo reenvia; el resto de la API se retransmite sin tocar.

No es:

- un servidor de produccion (sin TLS, sin autenticacion, pensado para loopback);
- un tokenizer exacto (el conteo es `~4 caracteres/token`, declarado en el informe);
- una garantia de equivalencia semantica (la verificacion es estructural y
  extractiva, no una prueba de que el modelo seguira las mismas instrucciones);
- un mecanismo para conversaciones con `tool_calls`: el proxy **no compacta**
  peticiones agenticas con protocolo de herramientas (las reenvia intactas).

## Flujo

```text
cliente -> 127.0.0.1:11435 (npsc-proxy)
   POST /api/chat
     validar JSON y forma de los mensajes
     num_ctx: options.num_ctx del cliente, o fallback --num-ctx
     tokens estimados < umbral? -> passthrough byte a byte
     compact_with_gate(protect_users=True)
        offload (opcional) -> resumen (opcional, con cache) -> ensamblado
     compuerta -> applied | blocked (segun --strict/--on-block)
     no reduce tokens? -> passthrough (reason=no_gain)
   resto de rutas -> passthrough
-> 127.0.0.1:11434 (Ollama)
   respuesta retransmitida en streaming (NDJSON sin bufferizar)
```

## Arranque

```bash
pip install -e .
npsc-proxy --level safe --num-ctx 8192 --quiet
# o sin instalar:
PYTHONPATH=src python -m npsc_proxy --level safe --num-ctx 8192
```

Validar la configuracion sin abrir el socket:

```bash
npsc-proxy --check --num-ctx 8192 --level balanced
```

Salida: JSON con `listen`, `upstream`, `level`, `trigger_tokens`, `strict`,
`protect_users`, `summarizer` y `cache`. Codigo de salida 2 si la configuracion
es invalida (nivel desconocido, puerto fuera de rango, host no loopback sin
`--allow-remote`).

### Con resumen generado por el modelo local y cache

```bash
npsc-proxy \
  --level safe \
  --num-ctx 8192 \
  --summarizer ollama \
  --summarizer-model qwen3.5:4b-q4_K_M \
  --cache ~/.local/state/nscp/summary-cache.db \
  --offload-dir ~/.local/state/nscp/offload
```

La cache es clave en un proxy: `/api/chat` es stateless, asi que sin cache el
mismo bloque intermedio se resume en cada turno. Con cache, la clave es el hash
de (nivel, modelo, version del prompt, rol+contenido de cada turno): un cambio
de un caracter invalida la entrada.

### Como servicio de usuario (systemd)

```bash
mkdir -p ~/.config/systemd/user
cp packaging/npsc-proxy.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now npsc-proxy
journalctl --user -u npsc-proxy -f
```

La unidad de ejemplo usa `--quiet`, `StateDirectory=nscp` y `ProtectHome=read-only`
con `ReadWritePaths=%S/nscp`: el proxy solo escribe en su directorio de estado.

## Apuntar el cliente al proxy

| Cliente | Ajuste |
|---|---|
| Hermes / plugins Ollama | `OLLAMA_HOST=http://127.0.0.1:11435` (o `base_url` del cliente) |
| ollama CLI | `OLLAMA_HOST=127.0.0.1:11435 ollama run hermes3:8b` |
| Open WebUI | URL de Ollama: `http://host.docker.internal:11435` (o la IP del host) |
| curl | `curl -s http://127.0.0.1:11435/api/chat -d @peticion.json` |

Ejemplo de peticion:

```bash
curl -sS http://127.0.0.1:11435/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"model":"hermes3:8b","stream":false,
       "messages":[{"role":"system","content":"..."},{"role":"user","content":"..."}],
       "options":{"num_ctx":4096}}' \
  -D /tmp/cabeceras.txt
```

Cabeceras de respuesta:

| Cabecera | Significado |
|---|---|
| `X-NSCP-Compaction` | `applied`, `skipped` o `blocked` |
| `X-NSCP-Compaction-Request` | id del informe (consultable en `/nscp/report?id=...`) |
| `X-NSCP-Tokens-Before` / `After` | tokens estimados antes/despues |
| `X-NSCP-Verification-Score` | puntuacion de la compuerta (0-100) |
| `X-NSCP-Blocked` | `1` si la compuerta estricta rechazo la compactacion |

Cabecera de peticion `X-NSCP-Compaction: off` desactiva la compactacion para esa
llamada (util para comparar y para depurar).

## Endpoints propios

- `GET /nscp/status`: configuracion activa, contadores (aplicadas, omitidas,
  bloqueadas, tokens ahorrados acumulados) y estado de la cache.
- `GET /nscp/report`: ultimo informe completo.
- `GET /nscp/report?id=<id>`: informe concreto (404 si ya salio de la ventana de
  64 informes).

Ningun endpoint devuelve el contenido de los mensajes: los informes llevan
recuentos, acciones, digests y motivos, no texto del prompt.

## Flags

| Flag | Defecto | Efecto |
|---|---|---|
| `--upstream` | `http://127.0.0.1:11434` | Ollama real |
| `--host` / `--port` | `127.0.0.1` / `11435` | escucha; no loopback exige `--allow-remote` |
| `--level` | `safe` | `safe` / `balanced` / `aggressive` |
| `--num-ctx` | `4096` | ventana si la peticion no trae `options.num_ctx`; `0` = no compactar |
| `--protect-users` | activo | conserva verbatim cada turno de usuario |
| `--strict` | desactivado | compuerta estricta: perdida => `blocked` |
| `--on-block` | `passthrough` | `passthrough` reenvia sin compactar; `error` responde 409 |
| `--summarizer` | `none` | `none` (determinista, sin modelo) u `ollama` |
| `--cache` | ninguno | ruta SQLite de la cache de resumenes |
| `--offload-dir` | ninguno | directorio de volcado de turnos grandes sin codigo |
| `--max-body-bytes` | 32 MiB | 413 si el cuerpo lo supera |
| `--max-concurrency` | 4 | peticiones simultaneas; el resto espera o recibe 429 |
| `--queue-timeout` | 30 s | espera maxima antes del 429 |
| `--upstream-timeout` | 900 s | tiempo de lectura del upstream |

## Decisiones que el informe hace visibles

1. `num_ctx_source`: `client` (la peticion lo traia), `fallback_assumed` (valor
   por defecto del proxy, no verificado contra tu instalacion) o `absent`.
2. `reason`: `below_trigger`, `compacted`, `no_gain`, `blocked_strict`,
   `tool_protocol`, `non_text_content`, `unsupported_role`,
   `unsupported_message_shape`, `empty_messages`, `no_messages`,
   `client_disabled`, `invalid_json`, `no_num_ctx`, `invalid_num_ctx`,
   `compaction_error`.
3. `actions`: `offloaded`, `summarized_turns`, `dropped_turns`,
   `code_turns_kept`/`code_turns_dropped`, `user_turns_kept`/`user_turns_dropped`.
4. `verification`: `score`, `fact_retention`, `facts_lost`, `code_blocks_lost`,
   `critical_losses`, `gate_reasons`.

`no_gain` existe porque envolver el historial sin reducirlo empeora el prompt:
si la compactacion no baja el numero de tokens, se reenvia el original.

## Que garantiza el diseno

- Si no se compacta, el cuerpo sale **byte a byte** igual: no se reserializa ni se
  reordenan claves.
- El historial original nunca se modifica: la compactacion produce una lista nueva.
- Los turnos con bloques de codigo nunca se offloadean; si no caben se descartan
  y se cuentan en `code_turns_dropped` (el verificador lo marca como perdida).
- Con `--protect-users` (defecto) cada turno de usuario se conserva verbatim si
  cabe; si no cabe, se descarta y se cuenta en `user_turns_dropped`.
- La cache solo guarda resumenes; un fallo de cache degrada a resumen sin cache,
  nunca rompe la peticion.
- Un fallo del plan (JSON invalido, ventana insuficiente) reenvia el original.

## Limitaciones explicitas

- Con `--protect-users`, si los turnos de usuario no dejan hueco, no se resume
  prosa (no se sacrifica autoridad del usuario para resumir respuestas del
  asistente); se descarta prosa y se cuenta. El resumen se usa cuando hay espacio.
- `--strict` es un modo **sin perdidas**: en conversaciones que exceden la
  ventana suele terminar en `blocked` y reenvio del original (el cliente vera el
  historial completo, que Ollama recortara por su cuenta). Es el comportamiento
  esperado, no un fallo.
- El verificador mide retencion estructural de hechos, no equivalencia semantica.
- No se soportan `tool_calls`, mensajes `tool`, imagenes ni `content` no textual.
- Una sola instancia por puerto; no hay descubrimiento automatico de `num_ctx`
  real (`ollama show` sigue siendo la fuente de verdad).

## Medido en sintetico (no es calidad semantica)

`python tools/benchmark_compaction_proxy.py` (historial de 3305 tokens
estimados, con bloques de codigo, `--protect-users` activo):

| nivel | num_ctx | strict | estado | antes | despues | ratio | score |
|---|---|---|---|---|---|---|---|
| safe | 1024 | no | applied | 3305 | 969 | 3.41 | 40 |
| safe | 2048 | no | applied | 3305 | 2013 | 1.64 | 80 |
| safe | 4096 | no | skipped (`no_gain`) | 3305 | 3305 | - | - |
| safe | 2048 | si | blocked | 3305 | 3305 | - | 80 |

Historial dominado por prosa del asistente (2269 tokens, `assistant-heavy`), con
resumen y ventana 1200: 2269 -> 468 tokens (ratio 4.85), `score` 100, `user_turns_dropped` 0.

El score cae cuando se descartan turnos de usuario o bloques de codigo: es la
senal para subir `num_ctx`, bajar el nivel de agresividad o aceptar el recorte
conscientemente.

## Verificacion local

```bash
python -m pytest tests/test_npsc_proxy.py tests/test_compaction_summary_cache.py -q
python tools/benchmark_compaction_proxy.py
# y contra tu Ollama real, con el proxy arrancado:
curl -s http://127.0.0.1:11435/nscp/status | python -m json.tool
ollama show hermes3:8b   # num_ctx real que debes pasar a --num-ctx
```

## Roadmap restante

- v4: digest extractivo determinista de los turnos de usuario descartados, para
  conservar sus restricciones en el contexto cuando no caben verbatim.
- v4: plugin opcional LLMLingua-2 para prosa larga (nunca codigo).
- v5: metrica de calidad medida (no solo estructural) sobre un set fijo de tareas.
- Pendiente: integracion de una pestana en la GUI que muestre `/nscp/status`.
