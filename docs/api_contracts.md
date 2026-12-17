# API contracts

The Swagger UI at `/docs` (and `/openapi.json`) is the full reference. This file
documents the rules that don't fit in Swagger descriptions. Errors use the standard body `{"error": {"code", "message"}}`.

Any authenticated endpoint returns 401 `TOKEN_REVOKED` when the token's user no longer exists
or has a status that login refuses (`DELETED`, `DISABLED`, `PENDING_APPROVAL`). A deleted or
deactivated account loses access at once, without waiting for the token to expire.

## Account deactivation

| Method | Path | Who |
|---|---|---|
| `POST` | `/v1/users/<id>/desativar` | gestor |
| `POST` | `/v1/users/<id>/reativar` | gestor |

Only passenger (`ALUNO`) and driver (`MOTORISTA`) accounts of the gestor's organization.
`desativar` moves `ACTIVE` to `DISABLED`; `reativar` moves `DISABLED` back to `ACTIVE`.
Both return the user (`UserResponse`).

On `desativar`:

- the account's `fcm_token` is cleared, so it stops getting pushes;
- a passenger's confirmations on future scheduled trips are withdrawn (plugins release
  their own trips through the `aluno_desativado` hook);
- a driver with a future `AGENDADA` trip, a commitment reported by a plugin
  (`hooks.compromissos_do_motorista`), or set as `motorista_padrao` of a route (the message
  lists the routes) is refused with 409: the gestor reassigns them first.

A disabled driver gets no new work: manual trip creation re-checks that the driver is
`ACTIVE` after locking the driver row.

Checks run in this order, and the first failing one answers: `id` not a UUID (400), caller
not an `ACTIVE` gestor (403), own account (400), other organization (403), not found (404),
state (409). The same order applies to `POST /v1/users/<id>/ativar`.

| Status | When |
|---|---|
| 400 | `id` is not a UUID; target is the gestor's own account |
| 403 | caller is not a gestor, or the gestor is not `ACTIVE`; account from another organization (any role or status) |
| 404 | user not found, not a passenger/driver, or deleted |
| 409 | `desativar` on an account that is not `ACTIVE`, or on one in a trip `EM_ANDAMENTO`, or on a driver with future trips/commitments/default routes; `reativar` on one that is not `DISABLED` |

## Trips and routes (RF-05, RF-06)

The product runs `FIXA` routes. A route of another `tipo` (`SOB_DEMANDA`) needs a plugin
that registers its handler (`hooks.tipos_de_viagem`); without one, `POST /v1/rotas/`
with that `tipo` returns 400 "Tipo de rota não suportado". The on-demand flow (ride
requests, buffer window, availability windows, per-segment capacity) lives in the
PaqTcPB plugin.

- A vehicle has at most one active trip (`EM_ANDAMENTO`, plus any state a plugin adds).
- A trip linked only by `rota_id` (no `horario_rota`) has `horario_saida` /
  `horario_inicio` / `sentido` set to `null`; its "time" is `created_at` until it starts,
  then `inicio_real`.
- Trip responses carry `rota_id`, `status`, `buffer_fim` and `garantida` (the last two are
  only filled by plugins).

### Fixed route schedules (RF-05)

| Method | Path | Who |
|---|---|---|
| `POST` | `/v1/rotas/<id>/horarios` | gestor |
| `PUT` | `/v1/rotas/<id>/horarios/<horario_id>` | gestor |
| `DELETE` | `/v1/rotas/<id>/horarios/<horario_id>` | gestor |

`PUT` body is the same as `POST` and replaces the whole schedule:
`{"horario_saida": "HH:MM", "sentido": "IDA"|"VOLTA"|"CIRCULAR", "dias": ["SEG", ...]}`.
Repeated weekdays in `dias` are stored once; an empty `dias` returns 400.

A route may have several active schedules on the same weekday (e.g. `IDA` 06:00 and
`VOLTA` 17:00). Only an exact duplicate is rejected: same `sentido` and `horario_saida` as
another active schedule of the route on one of the weekdays.

The `horarios` list in `POST /v1/rotas/` follows the same rules: invalid `sentido`,
`horario_saida` or weekday, or an empty `dias`, returns 400 (invalid weekdays used to be silently dropped),
repeated weekdays are stored once, and exact duplicates (also inside the same request)
return 409.

Trips read their time and direction from the schedule, so a schedule that already has
trips (any status) is never rewritten or deleted:

- `PUT` on a schedule with trips deactivates it and creates a new one with the new values.
  The response is the new schedule, with a **new `id`**; use it from then on. A schedule
  with no trips is updated in place and keeps its `id`.
- `DELETE` on a schedule with trips only deactivates it; one with no trips is deleted.
- Inactive schedules no longer appear in `GET /v1/rotas/<id>/horarios` or in
  `GET /v1/rotas/<id>`, trips are no longer generated from them, and `PUT`/`DELETE` on
  them return 404. Their past trips keep `horario_rota_id`, `horario_inicio` and `tipo`.

`sentido` in schedule responses (`POST`, `PUT`, `GET /v1/rotas/<id>/horarios`,
`GET /v1/rotas/<id>`) is the plain value `"IDA"` / `"VOLTA"` / `"CIRCULAR"`. Before this
change it came out as `"SentidoViagem.IDA"`; clients parsing that must switch.

| Status | When |
|---|---|
| 400 | invalid body, same rules as creation; the route's type has no timetable (plugin types) |
| 403 | not a gestor; route from another organization |
| 404 | route not found; schedule not in that route or inactive |
| 409 | `PUT`/`DELETE`: the schedule has an `AGENDADA` trip dated today or later, or an `EM_ANDAMENTO` trip of any date |
| 409 | `POST`/`PUT`: another active schedule of the route has the same `sentido` and `horario_saida` on one of the weekdays |

### Fixed trip generation

`POST /v1/viagens/` body: `{"rota_id": "<uuid>", "data": "YYYY-MM-DD", "horario_rota_id": "<uuid>"?}`.

- Without `horario_rota_id`: uses the route's only active schedule on that weekday. If
  there are several, returns 400 with them in `error.details.horarios`
  (`[{id, sentido, horario_saida}]`); send one as `horario_rota_id`.
- With `horario_rota_id`: it must belong to the route (404), be active (404, also right
  after a `PUT` versioned it: use the new `id`) and run on that weekday (400).
- 409 when the route already has a non-`CANCELADA` trip on that date with the same
  `sentido` and `horario_saida`, whatever schedule version it came from. A cancelled slot
  can be generated again.
- 404 when the route was deactivated by `DELETE /v1/rotas/<id>`.

### Driver and vehicle allocation (RF-05, RF-06)

The same check runs when a trip is generated (`hora` is the departure time). Resting is
only checked when the driver starts the trip.

A trip occupies its driver and vehicle for its route's `duracao_estimada_minutos` (1 to
1440, set on `POST /v1/rotas/` and `PUT /v1/rotas/<id>`; `null` uses the
`VIAGEM_DURACAO_PADRAO_MINUTOS` setting, default 60), in local time (`TIMEZONE`):

- a fixed trip from `data` + `horario_saida`, while not `CANCELADA` or `FINALIZADA`;
- a trip without `horario_rota` from `inicio_real` (or its creation, if not started),
  while in an active state (`EM_ANDAMENTO`, plus any state a plugin adds).

Two trips clash when these intervals overlap; a trip may leave exactly when the other one
ends. A trip of the day before that crosses midnight counts. `PUT /v1/rotas/<id>` with a
new `duracao_estimada_minutos` returns 409 when a future `AGENDADA` trip of the route would
then overlap another trip of its driver or vehicle.

| Status | When |
|---|---|
| 400 | `data` before today; fixed route without `veiculo_padrao_id` |
| 400 | driver does not work on that weekday or at that time (the after-midnight part of a night shift counts for the day it started) |
| 409 | the driver, or the vehicle, already has another trip whose interval overlaps this one |

Related checks on the same rules:

- `PATCH /v1/users/motoristas/<id>`: 409 when new working hours or days leave out a future
  `AGENDADA` trip of the driver; the message lists them (`dd/mm/aaaa HH:MM`).
  Also 409 when they leave out an active schedule of a route where the driver is
  `motorista_padrao_id`.
- `POST /v1/rotas/` and `PUT /v1/rotas/<id>` with `motorista_padrao_id`, and
  `POST`/`PUT /v1/rotas/<id>/horarios`: 400 when the default driver does not work on one of the
  route's active schedules (weekday and departure time).

### Trip by id

`GET /v1/viagens/<id>`: gestor only. Returns the same body as one item of
`GET /v1/viagens/`.

| Status | When |
|---|---|
| 403 | not a gestor |
| 404 | trip not found, or it belongs to another organization (ids do not leak) |

### Route removal

`DELETE /v1/rotas/<id>` (gestor): a route with no trips is deleted. A route with trips
(any status) is only deactivated, together with its schedules, so past trips keep their
route, time and direction. A deactivated route disappears from `GET /v1/rotas/` and
`GET /v1/rotas/me`; `GET`/`PUT`/`DELETE` on it, its stops and schedules and trip
generation return 404.

| Status | When |
|---|---|
| 409 | the route has an `AGENDADA` trip dated today or later, or an active (`EM_ANDAMENTO`, or a plugin's active state) trip of any date |

### Route on/off

`PUT /v1/rotas/<id>` with `{"ligada": false}` / `{"ligada": true}` (gestor of the route's
organization, else 403). Route responses carry `ligada`. A switched-off route stays in
the listings and can be edited and switched back on, but trip generation
(`POST /v1/viagens/`) returns 400.

| Status | When |
|---|---|
| 409 | switching off a route with a pending trip, same rule as route removal |

### Operation parameters (RF-10, RF-11)

The product has no route for them. It reads `{minimo_alunos, pausa_entre_viagens_minutos,
antecedencia_motorista_minutos}` per organization from a provider: the `OPERACAO_*_PADRAO`
settings by default, or the one a client plugin registers (see `docs/plugins.md`,
"Operation parameters"). The PaqTcPB plugin stores them per organization under
`/v1/paqtcpb/parametros-operacao`.
The product's fixed trips ignore them: only a route-type plugin reads them (for the
on-demand flow, `minimo_alunos` and the organization pause `motorista.pausa_ate`, kept
apart from the legal rest `descanso_ate`). A fixed trip's `INICIAR` and the
`EM_DESCANSO_OBRIGATORIO` status ignore `pausa_ate`.

### Scheduler jobs

Only run in the scheduler process (`RUN_SCHEDULER`).

- `job_24h`, every hour: 23 to 25 h before a fixed trip, reminds the students subscribed to
  its route (`RotaAluno`) to confirm (`aviso_24h_enviado`).
- `job_10min`, every 10 min: 5 to 20 min before a fixed trip, sends the driver the
  institutions of the confirmed students (`aviso_10min_enviado`).
- `job_convites`, every minute: sends the queued invite e-mails (`INVITE_SEND_BATCH_SIZE`
  per run).
- `job_tickets`, every 15 min: notifies passengers who ran out of tickets once a refill or a
  new window gives them tickets again (see [Tickets](#tickets-de-viagem-gestor)).
- `job_retencao`, quarterly (Jan, Apr, Jul, Oct, day 1, 03:00): anonymizes retained e-mail
  and CPF whose retention period is over.
- Plugins add their own jobs through `registrar_job` (see `docs/plugins.md`).

### Changes to existing endpoints

- `POST /v1/viagens/` returns 201 with the serialized trip (before, it returned the raw ORM
  object).
- `POST /v1/rotas/<id>/pontos` and `DELETE /v1/rotas/<id>/pontos/<ponto_id>` return 400
  when `<id>` is not a UUID (it was not validated before), like the other route endpoints.
  `POST` returns 200 `{"message": "Pontos adicionados com sucesso"}`.
- `PUT /v1/viagens/<id>/confirmacao`: once a fixed trip is no
  longer `AGENDADA` the attendance is kept as the trip's record, with one exception:
  `{"confirmacao": false}` on an `EM_ANDAMENTO` trip is a dropout (200): it sets
  `confirmacao = false` and `desistencia_em`, so the student leaves the boarding list,
  approach notices and auto-checkin, and the driver gets the same "Desistência de passageiro"
  notice; resending it keeps the first `desistencia_em`. A student who was
  not confirmed gets 200 with no change (no `desistencia_em`). It returns 409 if the student
  already boarded. Everything else after
  `AGENDADA` (`confirmacao: true` on `EM_ANDAMENTO`, any change on `FINALIZADA`/`CANCELADA`)
  returns 409.
- `PUT /v1/viagens/<id>/cancelar` returns 404 for a trip of another organization (same
  body as a missing trip, so ids do not leak). Optional body `{"motivo": "..."}` (up to 255 characters, 400 if
  longer): the reason is appended to the notices. The trip's driver is notified too.
  Cancelling a `FINALIZADA` or `CANCELADA` trip returns 409 (it was 400).
- `PUT /v1/viagens/<id>/acao` (`INICIAR`/`FINALIZAR`): only the trip's driver or a gestor
  of the trip's organization. Other roles get 403; another driver or a gestor of another
  organization gets 404 (it was 200 for anyone but another driver, who got 403).
  `INICIAR` on a trip with no driver returns 409, and so does `INICIAR` while the vehicle is
  on another active trip.
- `GET /v1/viagens/<id>/localizacao`: a gestor of another organization gets 404 (it was 403).
  With `?sem_erro=1` (or `true`), a trip that is not in progress returns 200 with
  `latitude`, `longitude` and `atualizado_em` set to `null` instead of 400.
- Trip listings, the student agenda and the dashboard include trips without `horario_rota`.
- Every `/v1/viagens/<id>/...` route (`pontos-embarque`,
  `credencial-embarque`, `confirmacao`, `acao`, `cancelar`, `localizacao`,
  `localizacao-aluno`), every
  `/v1/embarque/viagens/<viagem_id>/...` route (`roteiro`, `roteiro/avancar`, `validacao`,
  `checkin`, `confirmacao`, `recusa`, `manual`, `sincronizacao`) and
  `GET /v1/dashboard/viagens/<viagem_id>/progresso` and `/trajeto-real` take the id through
  Werkzeug's `uuid` converter. A malformed id returns 404 at routing (it was 400, or a 500 on some routes).
  The converter only matches the canonical hyphenated form, so a hyphenless or braced
  UUID also returns 404.
- `GET /v1/viagens/?rota_id=&motorista_id=`: any spelling Python's `uuid.UUID` accepts
  (hyphenless, braced, `urn:uuid:`) is normalized before filtering; anything else is 400.
- `POST /v1/viagens/<id>/localizacao`: body `{"latitude": -90..90, "longitude":
  -180..180}`, both required numbers; a missing or invalid body returns 400
  (`VALIDATION_ERROR`). 403 unless the caller is the trip's driver (also when the trip
  has no driver, so the assignment does not leak), and authorization runs before the
  status check.
- `POST /v1/viagens/<id>/localizacao-aluno`: same body validation (400). A student not
  confirmed on the trip now gets 403 before the status check; on a trip that is not
  running this was 400 before.

## Embarque por QR com conferência da foto (RF-15 a RF-18)

### QR dinâmico (RF-15)

`GET /v1/viagens/<id>/credencial-embarque` (aluno) devolve
`{credencial_id, segredo, algoritmo, passo_segundos, digitos, ponto_embarque_id, expira_em, usado}`.
Sai o `token` estático. O app do aluno gera o código sem rede, no padrão TOTP (RFC 6238):
`HMAC-SHA1(segredo, floor(unix_time / passo_segundos))` com truncamento dinâmico, `digitos`
dígitos (padrão 30 s e 6 dígitos; o `segredo` vem em hexadecimal, 32 bytes). O QR desenhado
é `<credencial_id>.<codigo>` e muda a cada passo. O servidor aceita o passo corrente e
`QR_JANELA_PASSOS` passos de cada lado (padrão 1). A credencial continua valendo 4 h e uma vez.
Vale a credencial do ponto em que o aluno está hoje na lista; há no máximo uma ativa por
aluno e viagem (reemitida para outro ponto, a antiga é revogada).

### Embarque (RF-17)

Todas as rotas abaixo são do motorista da viagem, com a viagem `EM_ANDAMENTO`
(outro motorista ou papel: 403). Online vale sempre o relógio do servidor: `ocorrido_em`
saiu dos corpos de `checkin`, `confirmacao`, `recusa` e `manual` e é ignorado se vier.
`qr_token` é o conteúdo lido do QR, `<credencial_id>.<codigo>`. Recusas usam o corpo de erro
padrão com um `code`:

| code | status | quando |
|---|---|---|
| `CREDENCIAL_DESCONHECIDA` | 404 | QR fora do formato ou credencial inexistente |
| `CREDENCIAL_DE_OUTRA_VIAGEM` | 409 | credencial de outra viagem |
| `CREDENCIAL_DE_OUTRO_PONTO` | 409 | o passageiro embarca em outra parada |
| `CREDENCIAL_DESATUALIZADA` | 409 | o ponto do aluno mudou ou a credencial foi reemitida |
| `CREDENCIAL_RECUSADA` | 409 | o motorista já recusou este QR nesta viagem |
| `CREDENCIAL_JA_UTILIZADA` | 409 | o passageiro já embarcou |
| `CREDENCIAL_EXPIRADA` | 409 | passou a validade de 4 h |
| `CODIGO_EXPIRADO` | 409 | código fora da janela (print antigo) ou de outra credencial |
| `PASSAGEIRO_NAO_PREVISTO` | 409 | aluno fora da lista de embarque |
| `SEM_FOTO_EXIGE_MANUAL` | 409 | confirmação de aluno sem foto (só em `confirmacao`) |

O embarque por QR tem dois passos:

1. `POST /v1/embarque/viagens/<id>/checkin` `{qr_token}`: confere a credencial e o código e
   devolve `{viagem_id, aluno_id, nome, foto_url, sem_foto, ponto_embarque_id, ponto_destino_id}`.
   **Não embarca e não consome a credencial.** Credencial inválida: erro, sem foto.
2. O motorista compara a foto com a pessoa e chama um dos dois:
   - `POST /v1/embarque/viagens/<id>/confirmacao` `{qr_token}`: refaz as conferências com as
     linhas travadas, registra o embarque (`embarcado_em`) e marca a credencial como usada.
     Resposta: `{viagem_id, aluno_id, nome, ponto_embarque_id, embarcado_em, manual: false,
     foto_url, sem_foto}`. Duas confirmações ao mesmo tempo: uma embarca, a outra recebe 409
     `CREDENCIAL_JA_UTILIZADA`. Se o código girou além da janela entre os dois passos
     (`CODIGO_EXPIRADO`), o app relê o QR.
   - `POST /v1/embarque/viagens/<id>/recusa` `{qr_token, motivo, observacao?}`,
     `motivo` = `FOTO_NAO_CONFERE` ou `SEM_FOTO`, `observacao` até 500 caracteres: não embarca,
     **recusa a credencial** e abre uma ocorrência (`OUTRO`, `ABERTA`) para o gestor. Resposta:
     `{viagem_id, aluno_id, motivo, ocorrencia_id}`. A recusa não confere o código (ele pode
     ter girado enquanto o motorista olhava a foto). Daí em diante o mesmo QR recebe
     `CREDENCIAL_RECUSADA` em `checkin`, `confirmacao` e na fila offline: a vaga fica
     indisponível para aquela credencial. O passageiro real embarca pelo fallback manual,
     conferido pela foto da lista do ponto. Não há rota para desfazer a recusa.

Aluno sem foto: `checkin` devolve `sem_foto: true`, `foto_url: null`, e `confirmacao`
recusa com `SEM_FOTO_EXIGE_MANUAL`. O motorista usa o fallback manual (que gera ocorrência) ou
recusa com `SEM_FOTO`.

`POST /v1/embarque/viagens/<id>/validacao`: **descontinuado, responde 410**
`ENDPOINT_DESCONTINUADO` com a mensagem "Esta versão do app do motorista não é mais suportada.
Atualize o app...".

`POST /v1/embarque/viagens/<id>/manual` `{aluno_id}` (falha de leitura do QR, aluno sem foto,
passageiro real depois de uma recusa): o motorista confere o rosto pela foto da lista do ponto.
Gera uma ocorrência (`RESOLVIDA`) por uso. A resposta traz `foto_url` e `sem_foto`.

`GET /v1/embarque/viagens/<id>/roteiro` (e `.../roteiro/avancar`): cada passageiro de
`pontos[].passageiros` traz `foto_url`, `sem_foto`, `credencial_id` e `qr_segredo` (sai
`qr_token`). É a lista do ponto para o fallback manual e o que o app baixa antes de perder a
rede: com o `qr_segredo` o app confere o código do QR sem conexão, e as fotos são lidas em
`GET /v1/alunos/<aluno_id>/foto`, liberado ao motorista enquanto a viagem está em rota.

### Fila offline (RF-18)

`POST /v1/embarque/viagens/<id>/sincronizacao`:

- `EMBARQUE_CONFIRMADO` `{qr_token, ponto_id?}`: o QR conferido e confirmado pelo motorista.
  O código é conferido contra o `ocorrido_em` do evento. Mesmas recusas do online.
- `EMBARQUE` (o tipo antigo): recusado evento a evento com `EVENTO_DESCONTINUADO`; os outros
  eventos do lote seguem.
- `RECUSA` `{qr_token, motivo, observacao?}`: abre a ocorrência uma vez só por `evento_id`
  (reenvio: `ja_aplicado`) e recusa a credencial. Não exige o ponto corrente nem a credencial
  sem uso, porque pode chegar depois do embarque manual do passageiro real.
- `EMBARQUE_MANUAL`, `CHEGADA_PONTO` e `POSICAO` sem mudança.

O `evento_id` é um texto livre (1 a 64 caracteres) e só precisa ser único dentro da fila da
viagem: o mesmo `evento_id` em outra viagem é outro evento.
Use um UUID gerado no aparelho: se o app for reinstalado no meio da viagem e a numeração
recomeçar em "1", uma recusa real seria respondida `ja_aplicado` e perdida.

Os eventos são aplicados em ordem de `ocorrido_em` (empate: ordem da fila) e `resultados` sai
nessa ordem. Uma `RECUSA` bloqueia qualquer embarque posterior do mesmo QR, no mesmo lote ou
num lote seguinte (`CREDENCIAL_RECUSADA`). O `ocorrido_em` é limitado: mais de
`SYNC_TOLERANCIA_SEGUNDOS` (padrão 120) no futuro do relógio do servidor dá
`EVENTO_NO_FUTURO`, e um embarque ou recusa de antes da emissão da credencial (com a mesma
tolerância) dá `EVENTO_ANTES_DA_CREDENCIAL`. A validade é conferida no `ocorrido_em`.

### Mudanças para os apps

App do aluno:

- `GET .../credencial-embarque` não traz mais `token`. O app gera o código TOTP a partir de
  `segredo`, `passo_segundos` e `digitos` e desenha o QR `<credencial_id>.<codigo>`,
  renovando a cada passo. Um QR com o token antigo é recusado (`CREDENCIAL_DESCONHECIDA`).

App do motorista:

- **`POST .../validacao` responde 410** `ENDPOINT_DESCONTINUADO`: o app antigo falha alto e
  pede atualização. A leitura passa a ser `POST .../checkin`, que não embarca; depois o app
  chama `.../confirmacao` ou `.../recusa`.
- `qr_token` é o conteúdo do QR (`<credencial_id>.<codigo>`). `ocorrido_em` saiu das rotas
  online.
- Novos códigos de recusa: `CREDENCIAL_RECUSADA`, `CREDENCIAL_DESATUALIZADA`,
  `CODIGO_EXPIRADO`, `SEM_FOTO_EXIGE_MANUAL`. Aluno sem foto: só pelo fallback manual.
- Roteiro: `qr_token` vira `credencial_id` + `qr_segredo`; com eles o app confere o QR offline.
- Fila offline: o embarque por QR é `EMBARQUE_CONFIRMADO`; `EMBARQUE` é recusado com
  `EVENTO_DESCONTINUADO`. Novos códigos `EVENTO_NO_FUTURO` e `EVENTO_ANTES_DA_CREDENCIAL`.
  Os `resultados` vêm em ordem de `ocorrido_em`; case por `evento_id`.

## Foto do aluno

### `PUT /v1/alunos/me/foto`

Aluno envia a própria foto, usada pelo motorista na conferência do embarque (RF-15/RF-17).

- `multipart/form-data`, campo `foto`. Sem o campo: 400.
- Tipo decidido pelos primeiros bytes, não pelo nome nem pelo `Content-Type`: JPEG, PNG
  ou WEBP. Outro tipo, arquivo corrompido ou acima de `FOTO_ALUNO_MAX_BYTES`
  (padrão 5 MB): 400.
- Largura x altura acima de `FOTO_ALUNO_MAX_PIXELS` (padrão 25 milhões): 400, com a
  mensagem "A foto deve ter no máximo N megapixels". As dimensões vêm do cabeçalho (IHDR
  no PNG, SOFn no JPEG, VP8X/VP8/VP8L no WEBP); sem dimensões ou com dimensão 0: 400.
  A conferência acontece antes de gravar, então a foto anterior fica.
- Metadados são removidos antes de gravar: EXIF/GPS, XMP e comentários (JPEG), `eXIf`,
  `tEXt`, `zTXt`, `iTXt` e `tIME` (PNG), `EXIF` e `XMP ` (WEBP). O perfil de cor fica.
- A foto nova substitui a anterior. Se a gravação falhar (500), a anterior continua.
- Só aluno: outro papel recebe 404.
- 200: o perfil do aluno, com `foto_url` = `/v1/alunos/<id>/foto`.

### `GET /v1/alunos/<aluno_id>/foto`

Devolve a imagem (`image/jpeg`, `image/png` ou `image/webp`).

- Podem ver: o próprio aluno; o gestor da organização do aluno; o motorista de uma viagem
  `AGENDADA` ou `EM_ANDAMENTO` em que o aluno confirmou presença, ou a quem um plugin
  libera (`providers.driver_passenger_checks`). Os demais: 403.
- `aluno_id` que não é UUID: 400. Aluno inexistente ou sem foto: 404.

## Ausências e desistências

### `GET /v1/dashboard/ausencias?inicio=YYYY-MM-DD&fim=YYYY-MM-DD&page=1&per_page=20`

Gestor lista os alunos da sua organização que faltaram ou desistiram de uma viagem no
período (datas inclusivas, pela data da viagem). Outro papel: 403.

- `AUSENCIA`: aluno confirmado (`alunos_confirmados.confirmacao`) que não embarcou numa
  viagem `FINALIZADA`.
- `DESISTENCIA`: aluno que não embarcou e desistiu após a partida, em viagem não
  `CANCELADA`. Viagem fixa: `alunos_confirmados.desistencia_em`. Plugins somam as suas
  (`providers.dropout_sources`), no máximo uma linha por viagem e aluno.
- `registrado_em` não muda depois: `AUSENCIA` usa o fim da viagem (`fim_real`);
  `DESISTENCIA` usa a hora da desistência (`desistencia_em`, ou `registrado_em` da fonte do
  plugin). Sem esses valores, cai na partida prevista em hora local
  (`data` + `horario_saida`, ou `data` às 00:00 em viagem sem horário), então nunca é nulo.
- Calculado dos dados existentes, sem tabela nova. Ordem: data desc, nome do aluno, e
  `viagem_id`/`aluno_id`/`tipo` para desempate estável entre páginas.
- Resposta: `{items, total, page, per_page}`; cada item tem `tipo`, `aluno_id`,
  `aluno_nome`, `foto_url`, `viagem_id`, `rota_nome`, `data`, `registrado_em`.
  `page` >= 1, `per_page` de 1 a 100; fora disso, ou `inicio` > `fim`, ou sem as datas: 400.
  Página além da última: `items` vazio e `total` real.

## Resposta do gestor a uma ocorrência (RF-08)

`PUT /v1/ocorrencias/<id>/resposta` `{resposta}`: gestor ativo responde a uma ocorrência da
sua organização. Grava `resposta`, `respondida_em` e quem respondeu, e notifica o autor
(notificação interna e push). Responder de novo substitui a resposta e notifica outra vez. Não
muda o `status`: resolver continua em `PATCH /v1/ocorrencias/<id>/resolver`.

- Texto vazio, ou acima de `OCORRENCIA_RESPOSTA_MAX_CARACTERES` (padrão 2000) depois de tirar
  os espaços das pontas: 400. Outro papel: 403. Ocorrência de outra organização: 404.
- `GET /v1/ocorrencias/minhas`: o autor (aluno ou motorista) lista as próprias ocorrências.
- As respostas de ocorrência (criar, listar, resolver, minhas) ganham `resposta` e
  `respondida_em` (ISO 8601), ambos `null` enquanto não houver resposta.

## Aviso do gestor para uma viagem (RF-08)

`POST /v1/notificacoes/` `{titulo, mensagem, viagem_id}`: avisa só as pessoas daquela viagem,
não a rota inteira. Destinatários: alunos confirmados, os que um plugin soma (`providers.trip_recipients`) e o motorista da
viagem, se ativo (o motorista que envia não recebe cópia). O motorista continua limitado à
própria viagem `EM_ANDAMENTO` (403 fora disso).

- Gestor, viagem `FINALIZADA` ou `CANCELADA`: 400. `viagem_id` junto com `rota_id`: 400. Viagem de
  outra organização: 404.

## Acessibilidade do aluno

`necessidades_acessibilidade` (lista de `CADEIRA_DE_RODAS`, `MOBILIDADE_REDUZIDA`,
`DEFICIENCIA_VISUAL`, `DEFICIENCIA_AUDITIVA`, `DEFICIENCIA_INTELECTUAL`, `OUTRA`) e
`observacao_acessibilidade` (texto, até 500 caracteres) são aceitos em
`PUT /v1/alunos/me` e no aceite do convite (`POST /v1/convites/aceite/<token>`). Valor fora
da lista ou texto acima do limite: 400. Itens repetidos são guardados uma vez só, na ordem
em que vieram. Aparecem para o gestor (`GET /v1/alunos/<id>`) e para o motorista na lista
de passageiros da viagem. A exclusão da conta apaga os dois campos.

## PIN do convite

`POST /v1/convites/pin` manda um PIN de **8 dígitos** (antes eram 6), válido por 10 minutos,
ao e-mail de um convite pendente; um PIN novo só sai 60 segundos depois do anterior.
`POST /v1/convites/pin/validar` devolve o token do convite quando o PIN confere.

**Mudança para os apps:** o campo do PIN precisa aceitar 8 dígitos. Um `pin` que não seja
8 dígitos (espaços nas pontas são ignorados) volta 400 de validação sem gastar tentativa.

- Cada PIN aceita 5 erros; no quinto ele deixa de valer.
- Os erros também somam por convite, em todos os PINs, e um PIN novo não zera essa soma. Ao
  chegar em `CONVITE_PIN_MAX_ERROS_TOTAL` (padrão 20), o PIN do convite entra em pausa por
  `CONVITE_PIN_BLOQUEIO_MINUTOS` (padrão 60): o pedido não envia nada e a validação recusa até
  o PIN certo. No fim da pausa a soma zera e o PIN volta a funcionar. A pausa é temporária de
  propósito: um bloqueio definitivo deixaria qualquer um trancar o convidado de verdade. O link
  do e-mail do convite continua valendo, e o gestor libera na hora reenviando o convite
  (`POST /v1/convites/<id>/reenviar`), que também troca o token.
- O e-mail do PIN sai numa thread em segundo plano, fora da requisição: o pedido de um e-mail
  habilitado responde no mesmo tempo que o de um desconhecido. O PIN nunca é gravado em texto
  puro (só o hash).
- As respostas nunca revelam o estado: o pedido sempre responde 200 com a mesma mensagem e a
  validação sempre falha com 400 `PIN inválido ou expirado`.

## Ativação de motorista (RF-02, RF-06)

`POST /v1/users/<id>/ativar`: gestor `ACTIVE` da mesma organização. Sem body.
O motorista criado pelo gestor nasce `PENDING_SIGNUP`; esta rota o passa para `ACTIVE`.
Retorna 200 com o usuário.
A ordem das checagens é a mesma de `desativar`/`reativar`.

Para a tela de aprovação, `GET /v1/users/motoristas?status=PENDING_SIGNUP` lista os
motoristas pendentes da organização do gestor. `status` aceita qualquer valor de
`UserStatus`; valor inválido retorna 400 (igual em `GET /v1/alunos/?status=`), e quem não é
gestor recebe 403. Sem `status`, lista
todos. Não há rejeição: o motorista criado por engano é removido com
`DELETE /v1/users/motoristas/<id>`.

A ativação não registra aceite do termo (RF-09). Todo motorista sem o aceite da versão
vigente recebe 403 em qualquer rota autenticada, exceto `/v1/auth/*`, `/v1/consentimento`,
`/v1/users/me` (GET, PATCH, DELETE), `/v1/users/change-password` e `/v1/users/fcm-token`
(caminhos exatos), até aceitar o termo em `POST /v1/consentimento`.

Criar, reenviar e cancelar convites e resolver ocorrências também exigem gestor `ACTIVE`
(403 caso contrário), como as mudanças de conta.

| Status | When |
|---|---|
| 400 | `id` não é um UUID; é a própria conta do gestor |
| 403 | não é gestor ou o gestor não está `ACTIVE`; conta de outra organização (qualquer papel ou status) |
| 404 | não encontrado, não é motorista, ou motorista `DELETED` |
| 409 | cadastro não está `PENDING_SIGNUP` (já `ACTIVE`, ou `DISABLED`) |

## Gestor edita e remove passageiro (RF-02, RF-20)

| Método | Rota | Regra |
|---|---|---|
| `PUT` | `/v1/alunos/<aluno_id>` | mesmo body e resposta de `PUT /v1/alunos/me` (atualização parcial) |
| `DELETE` | `/v1/alunos/<aluno_id>` | mesma exclusão e anonimização de `DELETE /v1/users/me`, sem pedir e-mail e senha |

Gestor `ACTIVE` da organização do passageiro. A remoção vale para qualquer status (inclusive
`PENDING_APPROVAL`), envia ao passageiro o mesmo e-mail de conta excluída e retorna 200.

| Status | When |
|---|---|
| 400 | `aluno_id` não é um UUID; body inválido (`PUT`) |
| 403 | não é gestor ou o gestor não está `ACTIVE`; passageiro de outra organização |
| 404 | não encontrado, não é passageiro, ou já `DELETED` |
| 409 | passageiro em viagem em andamento (`DELETE`) |

## Grupos de passageiros (gestor)

O gestor junta passageiros da organização em grupos (ex.: uma turma ou um contrato) e
acompanha quem participou de cada um e quantas viagens fez no período.

| Método | Rota | Quem |
|---|---|---|
| `GET` | `/v1/grupos` | gestor (todos os grupos, por nome) |
| `POST` | `/v1/grupos` `{nome, descricao?, data_inicio?, data_fim?, grupo_pai_id?}` | gestor |
| `PUT` | `/v1/grupos/<id>` `{nome?, descricao?, data_inicio?, data_fim?, grupo_pai_id?}` | gestor; muda só os campos enviados |
| `DELETE` | `/v1/grupos/<id>` | gestor; apaga o grupo e o histórico de vínculos dele |
| `GET` | `/v1/grupos/<id>/membros` | gestor; vínculos atuais e antigos, com as viagens |
| `POST` | `/v1/grupos/<id>/membros` `{usuario_id}` | gestor |
| `DELETE` | `/v1/grupos/<id>/membros/<usuario_id>` | gestor; fecha o vínculo, o histórico fica |
| `GET` | `/v1/grupos/<id>/regras-email` | gestor |
| `POST` | `/v1/grupos/<id>/regras-email` `{dominio}` | gestor |
| `DELETE` | `/v1/grupos/<id>/regras-email/<regra_id>` | gestor |
| `GET` | `/v1/convites/sugestao-grupos?email=` | gestor; só sugere, não grava nada |

- `nome`: 1 a 100 caracteres, único na organização (409). O mesmo nome em outra organização é
  permitido. `descricao` até 255 caracteres. `data_fim` anterior a `data_inicio`: 400.
- Sem `data_fim`, o grupo vale até o gestor encerrar. Encerrar ou renovar é mandar `data_fim`
  no `PUT`; `data_fim: null` reabre. Grupo com `data_fim` no passado está encerrado: não
  recebe membros (409) nem aparece nas sugestões. `GrupoResponse` traz `ativo` (já começou e
  não foi encerrado).
- Subgrupos, um nível só: `grupo_pai_id` precisa ser um grupo raiz da mesma organização, e um
  grupo com subgrupos não pode ganhar pai (400). Quem está num subgrupo conta como membro do
  pai: a lista de membros do pai traz também os vínculos dos subgrupos (`grupo_id` e
  `grupo_nome` dizem de qual grupo é o vínculo). Grupo com subgrupos não pode ser apagado (409).
- Cada passagem de uma pessoa pelo grupo é um vínculo. Remover fecha o vínculo com
  `data_fim` = hoje; quem volta ganha um vínculo novo. Só um vínculo aberto por pessoa e grupo
  (409 se já participa). Excluir a conta fecha os vínculos abertos.
- Membros: cada item tem `grupo_id`, `grupo_nome`, `usuario_id`, `nome`, `data_inicio`,
  `data_fim`, `atual` (vínculo aberto em grupo não encerrado) e as viagens do período do
  vínculo: `viagens_confirmadas` (confirmadas e não canceladas), `viagens_finalizadas` e
  `viagens_com_presenca` (embarque registrado). O período vai da entrada até o menor entre a
  saída, o fim do grupo e hoje; vínculo de subgrupo conta para o pai só dentro do período do
  pai. Ordem: vínculo mais recente primeiro, depois nome.
- Regras de e-mail: `dominio` aceita `@nubank.com` ou `nubank.com` e é guardado em minúsculas,
  sem `@`. Domínio inválido: 400; repetido no grupo: 409. Apagar uma regra não muda convites
  já enviados.
- Sugestão: `ana@aluno.nubank.com` casa as regras `aluno.nubank.com` e `nubank.com`, do
  domínio mais específico para o mais geral; um grupo aparece uma vez. Resposta:
  `{items, total}` com `GrupoResponse`. E-mail inválido: 400.
- Convites: cada item de `POST /v1/convites` aceita `grupo_ids` (lista de UUIDs de grupos da
  organização, não encerrados; senão a linha volta `INVALIDO` com o motivo). A pessoa entra nesses grupos ao
  concluir o cadastro; grupo encerrado nesse meio tempo é ignorado. `ConviteResponse` ganha
  `grupo_ids`.

| Status | Quando |
|---|---|
| 400 | id que não é UUID; dados inválidos; pai inválido; domínio ou e-mail inválido |
| 403 | não é gestor; escrita por gestor que não está `ACTIVE` |
| 404 | grupo, passageiro ou regra de outra organização ou inexistente; passageiro que não participa do grupo |
| 409 | nome já usado; já é membro; grupo encerrado; grupo com subgrupos; domínio já cadastrado |

## Tickets de viagem (gestor)

O gestor define quantos tickets cada passageiro tem; confirmar uma viagem fixa gasta tickets.
Passageiro sem nenhuma política que case com a viagem não paga nada.

| Método | Rota | Quem |
|---|---|---|
| `GET` | `/v1/politicas-ticket?grupo_id=&usuario_id=` | gestor |
| `POST` | `/v1/politicas-ticket` | gestor |
| `GET` | `/v1/politicas-ticket/<id>` | gestor |
| `PUT` | `/v1/politicas-ticket/<id>` | gestor; muda só os campos enviados, o alvo não muda |
| `DELETE` | `/v1/politicas-ticket/<id>` | gestor; só sem histórico (senão encerre com `vigencia_fim`) |
| `POST` | `/v1/tickets/concessoes` `{politica_id, quantidade, motivo?, usuario_id \| grupo_id}` | gestor |
| `GET` | `/v1/tickets/movimentos?usuario_id=&politica_id=&limite=` | gestor; `limite` padrão 100, teto 500 |
| `GET` | `/v1/tickets/consumo?de=&ate=&grupo_id=&politica_id=` | gestor; com `politica_id`, por passageiro |
| `GET` | `/v1/alunos/me/tickets` e `/v1/alunos/me/tickets/movimentos` | passageiro |
| `GET` | `/v1/alunos/<aluno_id>/tickets` e `/v1/alunos/<aluno_id>/tickets/movimentos` | gestor |
| `PUT` | `/v1/viagens/<id>/custo` `{custo_tickets}` | gestor; só viagem `AGENDADA` |

- Política: `tipo` `RECARGA` (saldo até `teto`, com `recarga_quantidade` a cada
  `recarga_intervalo_minutos`, opcionalmente só em `recarga_dias_semana`, 0 = segunda),
  `COTA` (`teto` por `janela` `DIA`, `SEMANA`, `MES` ou `HORAS` + `janela_horas`) ou
  `ILIMITADO`. Campo que não vale para o tipo: 400. Alvo: `usuario_id`, `grupo_id` (nunca os
  dois) ou nenhum (organização). Filtros opcionais: vigência, `rota_id`, `sentido`,
  `horario_de`/`horario_ate`. Limites dos números: `TICKET_*_MAX` no `.env.example`.
- Qual política vale: a da pessoa, senão a de um grupo ativo dela (subgrupo conta no pai),
  senão a da organização; no primeiro nível com política que casa com a viagem, a mais
  generosa (`ILIMITADO`, senão o maior `teto`). O saldo é calculado na leitura, a recarga não
  depende de job.
- Confirmar (`PUT /v1/viagens/<id>/confirmacao`) gasta `custo_tickets` da viagem (padrão 1),
  primeiro do bônus. 409 se faltar ticket ou fora de `antecedencia_min_horas` /
  `antecedencia_max_dias`. Confirmar de novo não cobra.
- Desmarcar, desistir ou ter a conta desativada pelo gestor devolve, exceto com menos de
  `cancelamento_prazo_horas` para a partida. Viagem cancelada pelo gestor devolve a todos. Em
  `COTA`, ticket de uma janela que já virou não volta. O que passa do `teto` vira bônus.
- Ao finalizar: quem embarcou recebe de volta se `devolve_ao_finalizar`; quem confirmou e não
  embarcou perde o ticket e paga `no_show_penalidade`.
- Concessão soma ao bônus da pessoa ou de cada membro atual do grupo (`quantidade` até
  `TICKET_CONCESSAO_MAX`); `ILIMITADO` não recebe (400). Resposta:
  `{politica_id, passageiros, quantidade}`.
- Movimentos: `GASTO`, `DEVOLUCAO`, `CONCESSAO`, `NO_SHOW`, do mais novo ao mais velho.
- O passageiro é avisado quando os tickets acabam, quando um ticket não volta e quando volta a
  ter tickets (`job_tickets`).

| Status | Quando |
|---|---|
| 400 | dados inválidos; campo que não vale para o tipo; período com `ate` antes de `de`; `custo_tickets` fora de 1..`TICKET_CUSTO_MAX`; custo de viagem não `AGENDADA` |
| 403 | não é gestor (rotas do gestor); não é passageiro (`/me`) |
| 404 | política, grupo, passageiro, rota ou viagem de outra organização ou inexistente |
| 409 | apagar política com histórico; na confirmação: tickets insuficientes ou fora da antecedência |

## Senha (buska-core)

### `POST /v1/users/change-password`

Corpo igual ao de antes (`current_password`, `new_password`). A resposta agora traz
`token`: um JWT novo. Todo token emitido antes da troca passa a receber 401
`TOKEN_REVOKED`, então o app deve trocar o token salvo pelo da resposta.

| Status | When |
|---|---|
| 200 | `{"message": "...", "token": "<jwt>"}` |
| 400 | senha atual errada (antes 401), confirmação, ou senha nova fraca: 8 a 128 caracteres, não comum, não vazada (haveibeenpwned), sem o e-mail nem só o nome |
| 401 | token ausente, expirado ou `TOKEN_REVOKED` (senha trocada em outro aparelho) |
| 422 | token malformado |
| 429 | `RATE_LIMITED`: rate limit, ou 5 senhas atuais erradas seguidas (bloqueio de 15 min, sem `Retry-After`) |

### `POST /v1/auth/forgot-password` e `POST /v1/auth/reset-password`

Mesmos corpos e o mesmo link (`<FRONTEND_URL>/redefinir-senha?token=<token>`, válido por
1 hora). O banco guarda só o SHA-256 do token. A senha nova segue as mesmas regras da
troca, e a redefinição também revoga os tokens emitidos antes dela.

## Rate limit

Every route is limited by Flask-Limiter. Over the limit, the API answers `429`
with the standard error body (`code: "RATE_LIMITED"`, `details.limit` is the
limit that was hit) and a `Retry-After` header in seconds. Every limited
response also carries `X-RateLimit-Limit`, `X-RateLimit-Remaining` and
`X-RateLimit-Reset`.

Counting key depends on the route:

- Login and the other public auth routes count **per e-mail**, never per IP:
  campus Wi-Fi and mobile carrier NAT put many students behind one IP, so a
  per-IP limit blocked whole classes and let one person lock everyone out. The
  key is the `email` from the JSON body, trimmed and lowercased, for
  `POST /v1/auth/login`, `POST /v1/auth/forgot-password`,
  `POST /v1/convites/pin` and `POST /v1/convites/pin/validar`. A body without
  a valid e-mail (missing, not a string, no `@`, over 254 chars, not JSON)
  counts in one shared `sem-email` bucket; those requests fail validation
  anyway. Known trade-off: anyone can use up a victim's e-mail bucket and block
  that one user's login for up to a minute.
- `POST /v1/auth/reset-password`: the body's e-mail if it has one, otherwise
  the reset `token` from the JSON body. `GET`/`POST /v1/convites/aceite/<token>`: the token. No token: one shared
  `sem-token` bucket.
- E-mails, tokens and IPs are stored in the key as a keyed hash
  (HMAC-SHA256 with `JWT_SECRET_KEY`, first 32 hex chars), never in clear
  text, so reset links, invitation tokens, e-mails and IPs do not show up in
  Redis key names and cannot be guessed back by dictionary. Counting is the
  same. Rotating the secret only resets the current counters.
- Every other route (`change-password`, realtime and the default limit): the JWT
  identity when the request has a valid token, otherwise the connection IP
  (`request.remote_addr`). IP is only left as the key for anonymous routes with
  no e-mail or token. The app has no `ProxyFix`, so `X-Forwarded-For` is
  ignored; behind a reverse proxy every client would share the proxy's IP, so
  add `ProxyFix` before putting one in front.

Each route and each HTTP method counts on its own (`GET` and `POST` on the
same path have separate counters). CORS preflight (`OPTIONS`) is never
counted, and CORS exposes `Retry-After` and `X-RateLimit-*` to the browser.

| Setting | Default | Routes |
|---|---|---|
| `RATELIMIT_SENSITIVE` | `5 per minute` | `POST /v1/convites/pin/validar`, `POST /v1/auth/reset-password`, `POST /v1/users/change-password` |
| `RATELIMIT_AUTH` | `10 per minute` | `POST /v1/auth/login`, `POST /v1/auth/forgot-password`, `GET`/`POST /v1/convites/aceite/<token>`, `POST /v1/convites/pin` |
| `RATELIMIT_REALTIME` | `120 per minute` | `GET`/`POST /v1/viagens/<id>/localizacao`, `POST /v1/viagens/<id>/localizacao-aluno`, `POST /v1/telemetria/ingestao`, `POST /v1/embarque/viagens/<id>/` `roteiro/avancar`, `checkin`, `confirmacao`, `recusa`, `manual`, `sincronizacao` |
| `RATELIMIT_DEFAULT` | `2000 per hour` | every other route |
| (none) | | `/health`, `/ready` (probes are never limited) |

Other settings: `RATELIMIT_ENABLED` (default `true`; accepts `1`/`true`/`yes`/`on`;
the test suite turns it off), `RATELIMIT_STORAGE_URI` (default `memory://`) and
`RATELIMIT_KEY_SECRET` (HMAC key for e-mail/token/IP in counter keys; defaults to
`JWT_SECRET_KEY`).

Storage: with `memory://` each gunicorn worker keeps its own counters, so the
real limit is N times the setting with N workers. Production must use Redis
(`redis://redis:6379/0` in `docker-compose.prod.yml`, no persistence: counters are
ephemeral, so a restart just resets them); with `FLASK_ENV=production`
and the limiter on, `memory://` makes the app refuse to start. If Redis goes
down at request time the API keeps answering: each worker falls back to
in-memory counters (logged as a warning by `flask-limiter`) and goes back to
Redis once it answers again.
