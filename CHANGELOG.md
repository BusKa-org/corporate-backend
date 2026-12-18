# Changelog

All notable changes to this project will be documented in this file.

## [Unreleased]

### Added
- Release workflow (`.github/workflows/release.yml`): a `v*` tag builds the Nuitka-compiled
  image with corporate-deploy's recipe, checks it holds no source and pushes it to
  `ghcr.io/<owner>/corporate-backend:<tag>`. A manual run only builds and checks.
- Initial codebase, copied from `municipal-backend` at `v1.2.0`.
  Shared foundation: authentication, users, fleet, geographic points,
  notifications, tracking, error handling, logging, Docker, CI.
- LGPD consent: `GET/POST/DELETE /v1/consentimento`, `consentimento_pendente`
  flag on login and `GET /v1/users/me`, and a 403 on trip attendance confirmation
  until the current terms version is accepted.
- Account deletion: `DELETE /v1/users/me` for passengers anonymizes personal
  data, keeps finished-trip history without PII and adds the `DELETED` user status.
  E-mail and CPF are kept in a restricted `retencao_legal` table for 10 years for
  legal purposes. After that a quarterly job replaces them with irreversible hashes (the row
  stays, with nothing sensitive in it).
- Passenger invitations: the gestor invites people by e-mail, one by one or in a JSON
  batch (`POST /v1/convites`), and lists, resends or cancels them. The person finishes
  the registration from the e-mailed link (`/v1/convites/aceite/<token>`). The invitation
  counts as the gestor's approval, so the account is created active. E-mails are sent in
  the background by a scheduler job. New optional setting `APP_DOWNLOAD_URL`.
  A person who types an enabled e-mail straight into the app gets a 10-minute PIN by e-mail
  (`POST /v1/convites/pin`, `POST /v1/convites/pin/validar`) instead of using the link.
- Trip types (`TipoViagem`: `FIXA`, `SOB_DEMANDA`) on `Rota`. On-demand routes
  take `buffer_minutos` and `prazo_inicio_minutos` instead of a timetable;
  `POST`/`PUT /v1/rotas` accept and return them. Defaults and limits are settings:
  `ROTA_BUFFER_MINUTOS_PADRAO` (5), `ROTA_BUFFER_MINUTOS_MAX` (30),
  `ROTA_PRAZO_INICIO_MINUTOS_PADRAO` (10), `ROTA_PRAZO_INICIO_MINUTOS_MAX` (120).
- On-demand trip lifecycle (Plan 2, RF-05/10/11/12/19). Availability windows per
  vehicle with an assigned driver (`/v1/onibus/<id>/janelas`); ride requests
  (`POST /v1/rotas/<id>/solicitacoes`) that open a `SOLICITADA` trip and notify the
  window's driver; driver start (`POST /v1/viagens/<id>/iniciar-percurso`) that opens
  the `BUFFER_ABERTO` window and broadcasts to the organization's students; request
  cancellation (`DELETE /v1/viagens/<id>/solicitacao`), recorded as a no-show once the
  trip is en route; the active round of a route with the buffer countdown
  (`GET /v1/rotas/<id>/viagem-ativa`). Scheduler jobs close expired buffers (`EM_ANDAMENTO`) and alert the
  gestor once when the driver misses the start deadline. Trips now carry `rota_id`,
  `buffer_fim` and the new statuses. New settings
  `JOB_BUFFER_INTERVALO_SEGUNDOS`, `JOB_PRAZO_INICIO_INTERVALO_SEGUNDOS`.
- On-demand capacity and boarding on top of that lifecycle (RF-13 to RF-18, RF-21, RF-22).
  During the buffer the student declares origin and destination
  (`POST /v1/viagens/<id>/declaracao`, which also joins the trip if the student only got
  the broadcast); the segment load vector accepts it or marks the request `NEGADA`.
  When the buffer closes, each declared request becomes a passenger with a QR boarding
  credential and the driver's itinerary is built; with no declared route the trip is
  cancelled. Driver itinerary, QR/manual boarding and offline sync (`/v1/embarque/...`),
  gestor indicators and CSV export (`/v1/dashboard/indicadores`) and battery telemetry
  (`/v1/telemetria`) work on these trips. Cancelling during the buffer gives the segment
  back; after departure it is a no-show and leaves the driver's boarding list.
- Circuit editing (`DELETE /v1/rotas/<id>/pontos/<ponto_id>`, gap-free stop order) is
  blocked while a trip that uses the circuit is active.
- Driver working hours and state: the gestor sets `horario_inicio`, `horario_fim` and
  `dias_trabalho` (`PATCH /v1/users/motoristas/<id>`). User responses show the driver's
  `status_motorista` (`ATIVO`, `EM_ROTA`, `EM_DESCANSO_OBRIGATORIO`) and `descanso_ate`. The
  state is computed, not stored: `EM_ROTA` while a trip is `EM_ANDAMENTO`, otherwise
  `EM_DESCANSO_OBRIGATORIO` while `descanso_ate` is in the future, otherwise `ATIVO`.
  Finishing or cancelling a started trip stores `descanso_ate` when the max continuous
  driving time was reached. Starting a trip returns 409 if the driver is `EM_ROTA` and 403
  during rest or outside working hours. It locks the trip and driver rows, so two
  simultaneous starts can't both pass.
  New settings `MOTORISTA_HORAS_MAX_DIRECAO`, `MOTORISTA_DESCANSO_MINUTOS` and `TIMEZONE` (default `America/Sao_Paulo`; also used for the
  availability windows).
- Passenger accessibility needs (`necessidades_acessibilidade`, `observacao_acessibilidade`)
  on registration and `PUT /v1/alunos/me`, shown to the gestor and to the driver of the trip.
- Passenger photo: `PUT /v1/alunos/me/foto` (multipart, JPEG/PNG/WEBP, EXIF/GPS and text
  metadata removed) and `GET /v1/alunos/<id>/foto` for the passenger, the organization's
  gestor, and the driver of a scheduled or in-progress trip the passenger confirmed.
  Photos over `FOTO_ALUNO_MAX_PIXELS` (default 25 MP) are rejected with a 400.
  New settings `FOTOS_ALUNO_DIR`, `FOTO_ALUNO_MAX_BYTES` and `FOTO_ALUNO_MAX_PIXELS`; production keeps photos in the
  `fotos_aluno` volume. Account deletion removes the photo file and the accessibility data.
- Photo check on QR boarding (RF-15/RF-17/RF-18). `POST /v1/embarque/viagens/<id>/checkin`
  checks the credential and returns the passenger with `foto_url`/`sem_foto`, without boarding.
  The driver then calls `POST .../confirmacao` (boards and uses the credential, with row locks so
  two simultaneous confirmations board once) or `POST .../recusa` (`FOTO_NAO_CONFERE`/`SEM_FOTO`:
  no boarding, the credential becomes rejected and boards no one else, an open ocorrência for
  the gestor). The old `POST .../validacao` returns 410 `ENDPOINT_DESCONTINUADO`. A student with
  no photo cannot board by QR (`SEM_FOTO_EXIGE_MANUAL`); the driver uses the manual path.
  Online boarding uses the server clock and ignores `ocorrido_em`.
- Rotating boarding QR (RF-15). The credential keeps a 32-byte secret instead of a static token;
  the student app derives a TOTP code (RFC 6238, HMAC-SHA1, 30 s, 6 digits) and shows
  `<credencial_id>.<codigo>`. New settings `QR_PASSO_SEGUNDOS`, `QR_DIGITOS`, `QR_JANELA_PASSOS`.
  At most one active credential per student and trip; re-issuing for another stop revokes the
  old one, and a credential for a stop that is no longer the student's is refused
  (`CREDENCIAL_DESATUALIZADA`). Migration `c1d2e3f4a5b6`.
- Offline sync: QR boardings use the new event type `EMBARQUE_CONFIRMADO` (the old `EMBARQUE` is
  refused per event with `EVENTO_DESCONTINUADO`), events apply in event-time order, a `RECUSA`
  blocks later boardings with the same QR, and event times are bounded (`EVENTO_NO_FUTURO`,
  `EVENTO_ANTES_DA_CREDENCIAL`, setting `SYNC_TOLERANCIA_SEGUNDOS`).
  **Breaking for both apps:** see `docs/api_contracts.md`.
- Rate limiting with Flask-Limiter: `429` in the standard error body (`RATE_LIMITED`)
  with `Retry-After`. Settings `RATELIMIT_ENABLED`, `RATELIMIT_STORAGE_URI`,
  `RATELIMIT_DEFAULT` (2000/hour), `RATELIMIT_AUTH` (10/min: login, password and
  invitation routes), `RATELIMIT_SENSITIVE` (5/min: PIN check, password reset and
  change) and `RATELIMIT_REALTIME` (120/min: GPS, telemetry, boarding). Counters live
  in Redis, shared by all gunicorn workers: new `redis` service in both compose files
  and `make db-up`; production refuses `memory://`. `/health` and `/ready` are exempt.
  Public auth routes count per e-mail (or per invitation/reset token), not per IP;
  counters are per route and per method; CORS preflight is not counted and CORS
  exposes `Retry-After` and `X-RateLimit-*`. See `docs/api_contracts.md`.
- CI (Tests job) runs the Alembic migrations on an empty database: `upgrade head`, `alembic check`,
  `downgrade base`, `upgrade head`. `alembic check` compares tables, columns, column types and
  server defaults, so the job fails when a model and the migrations disagree on any of them
  (PostGIS tables and the generated `ponto.geom` column are excluded). Models now declare the
  server defaults the database already had, and migration `e4f5a6b7c8d9` widens
  `instituicao.nome` to 200 characters to match the model.
- Passenger groups: the gestor creates groups (optionally with start and end dates), adds and
  removes passengers, and lists each membership with its trip counts (confirmed, finished and
  with boarding recorded). Removing a member keeps the history, and rejoining creates a new
  membership. Endpoints under `/v1/grupos`. An invitation can list `grupo_ids`, and the person
  joins those groups when finishing the registration. Deleting an account closes the open
  memberships. A group can have a parent (one level): a member of the subgroup also counts as a
  member of the parent, the parent report lists the subgroup memberships, and a group with
  subgroups cannot be deleted. Email-domain rules per group (`/v1/grupos/<id>/regras-email`)
  feed `GET /v1/convites/sugestao-grupos?email=`, which suggests the groups for an address
  (`ana@aluno.nubank.com` matches `aluno.nubank.com` and `nubank.com`) without applying them.
- Trip tickets: the gestor sets ticket policies (`/v1/politicas-ticket`: `RECARGA`, `COTA`,
  `ILIMITADO`, per organization, group or person, optionally per route, direction and time
  range), grants extra tickets (`POST /v1/tickets/concessoes`), and reads the history
  (`GET /v1/tickets/movimentos`) and a consumption report (`GET /v1/tickets/consumo`).
  Confirming a fixed trip spends its `custo_tickets` (default 1, set with
  `PUT /v1/viagens/<id>/custo`) and returns 409 without enough tickets or outside the
  policy's notice; cancelling gives them back, a no-show loses them plus a penalty. Passengers
  see their balance and history at `/v1/alunos/me/tickets`, the gestor at
  `/v1/alunos/<id>/tickets`. New `job_tickets` and `TICKET_*_MAX` settings.
- Student projects: the gestor groups students into projects (`/v1/projetos`,
  `PUT /v1/alunos/<id>/projeto`, `GET /v1/alunos/?projeto_id=`).
- Operation parameters per organization (`GET`/`PUT /v1/parametros-operacao`: minimum
  students, pause between trips, driver notice), with `OPERACAO_*_PADRAO` defaults.
- Route on/off (`PUT /v1/rotas/<id>` with `ligada`); `DELETE /v1/rotas/<id>` deactivates a
  route that has trips instead of deleting it.
- Guaranteed on-demand trip: `POST /v1/viagens/` on an on-demand route with `motorista_id`
  opens the round without a student request (`garantida: true`).
- Fixed route schedules can be edited and removed (`PUT`/`DELETE /v1/rotas/<id>/horarios/<id>`);
  an edit creates a new schedule version so past trips keep theirs.
- Trip generation checks the driver's working days and hours, the vehicle's availability
  windows and clashes with other trips of the driver or vehicle (400/409), and driver
  schedule edits that would leave out scheduled trips or default routes return 409.
- `GET /v1/viagens/<id>` for the gestor; the gestor can read the bus location of the
  organization's trips; `GET /v1/viagens/<id>/localizacao?sem_erro=1` answers 200 with a null
  position when the trip is not running.
- `PUT /v1/viagens/<id>/cancelar` takes an optional `motivo` and also notifies the driver.
- Incidents: `PUT /v1/ocorrencias/<id>/resposta` (gestor answers, the author is notified) and
  `GET /v1/ocorrencias/minhas`.
- `GET /v1/dashboard/ausencias`: students who missed or dropped out of a trip in a period.
- Notices: `POST /v1/notificacoes/` takes `viagem_id` (only that trip's people) or
  `destinatario_id` (one user).
- Account management by the gestor: `POST /v1/users/<id>/ativar` for a new driver,
  `POST /v1/users/<id>/desativar` and `/reativar`, `GET /v1/users/motoristas?status=`, and
  `PUT`/`DELETE /v1/alunos/<id>` to edit or remove a passenger.
- `INVITE_SEND_BATCH_SIZE` (default 50) sets how many invite e-mails each job run sends.

### Changed
- Auth, config, logging, rate limit, routing, notifications and push now come from the shared
  `buska-core` package (pinned in `.buska-core-version`). `POST /v1/users/change-password`
  returns a new `token` and revokes every token issued before the change (401
  `TOKEN_REVOKED`); a wrong current password is 400 (was 401).
- buska-core bumped to v0.5.0: e-mails carry `Date` and `Message-ID` headers and a
  `From` display name (`MAIL_SENDER_NAME`, default `BusKá`, passed by the deploy files); single-row id
  locks use its `lock_rows`.

### Removed
- `GET`/`PUT /v1/parametros-operacao` and the `ParametrosOperacao` model moved to the PaqTcPB
  plugin (`/v1/paqtcpb/parametros-operacao`). The product reads the parameters from a provider
  a plugin can replace (`parametros_operacao_service.registrar_provedor`); without one it uses
  the `OPERACAO_*_PADRAO` settings. The `parametros_operacao` table stays; deploy the plugin
  together with this change, or saved rows stop applying.
- dev's first on-demand implementation, replaced by the one above before any release:
  `POST /v1/viagens/solicitar`, `GET /v1/viagens/rodada-ativa`, `DELETE /v1/viagens/<id>/declaracao`
  and `/v1/janelas` (see `docs/api_contracts.md` for the replacements), the `OCIOSA` and
  `EM_ROTA` trip statuses and the request status on `alunos_confirmados`.
- Passenger self-signup (`POST /v1/alunos/signup`), the guardian consent endpoints, the
  single and batch approval endpoints (`POST /v1/alunos/<id>/aprovar`, `POST /v1/alunos/aprovar`)
  and the gestor-creates-account-with-password endpoint (`POST /v1/users/alunos`).
  Invitations replace all of them: nobody signs up on their own.
- The guardian consent leftovers: login no longer refuses a minor in `PENDING_SIGNUP` whose
  guardian never consented (nothing could record that consent anymore, so those accounts were
  locked out), and `email_responsavel` and `guardian_consented_at` left the aluno responses.
  Migration `e4f5a6b7c8d9` drops `aluno.guardian_token`, `aluno.email_responsavel` and
  `aluno.guardian_consented_at`. **Deploying it deletes those columns and their data for good**;
  the downgrade only recreates them empty.
- Student projects (`/v1/projetos`, `PUT /v1/alunos/<id>/projeto`, `GET /v1/alunos/?projeto_id=`
  and `projeto_id`/`projeto` in the aluno responses) moved to the PaqTcPB plugin, under
  `/v1/paqtcpb/`. The `projeto` table and `aluno.projeto_id` stay in the database untouched.
- Trip tickets left the product (the PaqTcPB plugin brings them back on the same paths):
  `/v1/politicas-ticket`, `/v1/tickets/{concessoes,movimentos,consumo}`,
  `/v1/alunos/me/tickets[/movimentos]`, `/v1/alunos/<id>/tickets[/movimentos]`,
  `PUT /v1/viagens/<id>/custo`, the `job_tickets` job and the `TICKET_*_MAX` settings except
  `TICKET_CUSTO_MAX` (still bounds a timetable's `custo_tickets`). Confirming a trip no longer
  spends tickets without the plugin. The `politica_ticket`, `saldo_ticket` and
  `movimento_ticket` tables and the `custo_tickets`, `politica_ticket_id` and `tickets_gastos`
  columns stay in the database untouched.
- The on-demand model (ride requests, buffer window, start deadline, guaranteed trip,
  availability windows, per-segment capacity) left the product; it is ported to the PaqTcPB
  plugin, which keeps the same paths. Removed routes: `POST /v1/rotas/<id>/solicitacoes`,
  `GET /v1/rotas/<id>/viagem-ativa`, `POST /v1/viagens/<id>/declaracao`,
  `DELETE /v1/viagens/<id>/solicitacao`, `POST /v1/viagens/<id>/iniciar-percurso`,
  `GET`/`POST /v1/onibus/<id>/janelas` and `DELETE /v1/onibus/<id>/janelas/<janela_id>`;
  the `job_fechar_buffers` and `job_prazo_inicio` jobs; the settings
  `JOB_BUFFER_INTERVALO_SEGUNDOS`, `JOB_PRAZO_INICIO_INTERVALO_SEGUNDOS`,
  `ROTA_BUFFER_MINUTOS_PADRAO` and `ROTA_PRAZO_INICIO_MINUTOS_PADRAO`
  (`ROTA_*_MAX` stay: they bound the route columns). Without the plugin, creating a
  `SOB_DEMANDA` route returns 400 and `negacoes_por_ponto` is absent from
  `/v1/dashboard/indicadores`. The `solicitacao_viagem` and `janela_disponibilidade` tables
  and the columns `rota.buffer_minutos`, `rota.prazo_inicio_minutos`, `viagem.buffer_fim`,
  `viagem.garantida` and `viagem.aviso_prazo_enviado` stay in the database untouched; deploy
  the plugin together with this change: without it, existing `SOB_DEMANDA` routes refuse trip
  generation and timetables (400), and open `SOLICITADA`/`BUFFER_ABERTO` trips are left as they
  are, since only the plugin's jobs close them.
- The nine on-demand and ticket columns left the product models: `viagem.custo_tickets`,
  `buffer_fim`, `garantida`, `aviso_prazo_enviado`, `rota.buffer_minutos`,
  `prazo_inicio_minutos`, `horario_rota.custo_tickets`, `alunos_confirmados.politica_ticket_id`
  and `tickets_gastos`. The PaqTcPB plugin maps them back. They stay in the database (no
  migration; `PLUGIN_COLUMNS` in `migrations/env.py` keeps `alembic check` quiet). Without the
  plugin, `/v1/rotas`, its timetables and `/v1/viagens` neither accept nor return them, and
  the settings `ROTA_BUFFER_MINUTOS_MAX`, `ROTA_PRAZO_INICIO_MINUTOS_MAX` and `TICKET_CUSTO_MAX`
  are gone (the plugin reads them). A plugin adds such fields to the route, timetable and trip
  API through `providers.entity_fields` (see `docs/plugins.md`). Deploy with the plugin
  version that maps the columns.

### Fixed
- A driver or vehicle is no longer booked on two trips that overlap in time (RF-05): a trip
  lasts its route's new `duracao_estimada_minutos` (migration `ba0125ad81a2`) or the new
  `VIAGEM_DURACAO_PADRAO_MINUTOS` setting (default 60), guaranteed trips are checked too, and
  `INICIAR` returns 409 while the vehicle is on another trip.
- Sending an e-mail no longer writes the SMTP password (`MAIL_PASSWORD`), the mail settings or the
  recipient's address to the logs; only the subject is logged. Rotate the mail password if the logs
  of an earlier build were kept.
- Rate limit keys no longer hold the raw password reset / invitation token, the
  e-mail or the client IP: all are stored as an HMAC-SHA256 keyed with
  `JWT_SECRET_KEY`, so they no longer appear in Redis key names.
- After `DELETE /v1/users/me` the old JWT kept working for up to 2 hours. Every authenticated
  request now loads the user and returns 401 `TOKEN_REVOKED` when the user no longer exists or
  has a status login refuses (`DELETED`, `DISABLED`, `PENDING_APPROVAL`). The rate limiter
  counts such a token by IP. `POST /v1/viagens/<id>/declaracao` also checks, after its locks,
  that the student account is active (403), so a deleted student cannot join a trip in the buffer.
- `PUT /v1/viagens/<id>/confirmacao`: a double tap on the first attendance confirmation of a
  fixed-route trip returned 409 (primary key) for the second tap. The student row is now locked
  before reading the confirmation, so the second tap gets 200 with the same result. Confirming
  while already in another trip en route still returns 409.
- `POST /v1/convites/pin` sent twice at the same time e-mailed two PINs and only the second one
  worked. The invitation row is now locked, so the second request sees the 60-second interval
  between PINs and sends nothing: one valid PIN, one e-mail. Asking again after the interval
  still sends a new PIN.
- Invitation PIN brute force: every new PIN reset the 5-try counter and a new PIN could be asked
  every 60 seconds, so anyone who knew an invited e-mail got about 50,000 guesses over the 7 days
  of the invitation (about 5% odds of creating the account). The PIN now has 8 digits instead
  of 6 (client change: the apps must accept 8 digits; a `pin` that is not 8 digits is a 400
  validation error that costs no try). Wrong guesses also add up per invitation
  (`convite.pin_erros_total`, migration `d2e3f4a5b6c7`), across every PIN. At
  `CONVITE_PIN_MAX_ERROS_TOTAL` (new setting, default 20) PIN entry pauses for
  `CONVITE_PIN_BLOQUEIO_MINUTOS` (new setting, default 60, stored in `convite.pin_bloqueado_ate`):
  `POST /v1/convites/pin` sends nothing and `POST /v1/convites/pin/validar` refuses even the
  right PIN, with the same answers as always. A `convite_pin_bloqueado` security event is
  logged. When the pause ends the count resets. The pause is temporary so an attacker cannot
  lock a real invitee out for good. The gestor's resend (`POST /v1/convites/<id>/reenviar`)
  clears it at once; the e-mailed link keeps working meanwhile.
- `POST /v1/convites/pin` sent the PIN e-mail inside the request only for an enabled e-mail, so
  an enabled e-mail answered measurably slower than an unknown one (account enumeration). The
  e-mail now goes out from a background thread pool; the PIN still only exists in memory and
  as a hash.
- `DELETE /v1/users/me` cancels the student's active ride request with the same rules as
  `DELETE /v1/viagens/<id>/solicitacao` (the segment is given back, a trip left with nobody is
  cancelled). Before, the request kept its seat and could become a passenger with a boarding
  credential at buffer close. With an on-demand trip already en route it returns 409, and a
  deleted account can no longer request rides.
- `POST /v1/auth/reset-password`: the same link used twice at the same time changed the
  password twice (or failed with 500). The token row is locked, so the second use gets 400.
- `PUT /v1/alunos/me/foto`: a PNG and a JPEG uploaded at the same time could delete each
  other and leave the student with no photo file. Uploads of the same student now run one at a time.
- `DELETE /v1/users/me` sent twice at the same time returned 500 for one of them; the account
  row is now locked and the second request gets 401.
- `POST /v1/convites/pin/validar` locks the invitation. Parallel wrong guesses were counted as
  one attempt (the 5-attempt limit could be bypassed) and the right PIN could be used twice.
- `POST /v1/embarque/viagens/<id>/sincronizacao`: the same offline queue sent twice at the
  same time answered `recusado`/`CONFLICT` for `RECUSA` and `POSICAO` events instead of
  `ja_aplicado`. The duplicate check now runs after the row lock.
- `POST /v1/embarque/viagens/<id>/sincronizacao`: `RECUSA` and `POSICAO` were deduplicated by
  `evento_id` across all trips, so a `RECUSA` "1" on one trip came back `ja_aplicado` when
  another trip already had a "1": the QR was not closed and no incident reached the gestor
  (same for GPS points). The dedupe key now includes the trip; `evento_id` only needs to be
  unique within the trip's queue.
- `POST /v1/viagens/<id>/declaracao` reloads the trip after taking its lock, so a declaration
  that waited for the buffer close job sees the new status (400) instead of a stale one (404).
- The buffer close job locks the trips it closes. Before, a cancellation running at the same
  time could still turn the student into a confirmed passenger with a boarding credential.
- `DELETE /v1/viagens/<id>/solicitacao` now locks the vehicle and the trip. Before, cancelling
  the last request while another student joined left that student in a cancelled trip, and
  cancelling while the driver started the route overwrote the open buffer with `CANCELADA`.
- A ride request and `POST /v1/viagens/<id>/iniciar-percurso` at the same time deadlocked
  and one of them returned 500. The serialization locks on vehicle, student and trip are now
  `FOR NO KEY UPDATE`, which does not block the foreign key checks of the other request.
- `POST /v1/rotas/<id>/solicitacoes`: a student requesting two routes served by different
  vehicles at the same time ended up with two active requests. The student row is now locked.
- `PUT /v1/rotas/<id>` with a different `tipo` returns 400 instead of 200 doing nothing; the
  route type can't be changed (send the current one or leave it out).
- `PUT /v1/viagens/<id>/cancelar` checks that the trip belongs to the gestor's
  organization (404 otherwise, same as a missing trip). Before, any gestor could cancel any trip.
- `POST /v1/viagens/` returns the created trip serialized; it returned the raw ORM object.
- Malformed ids on the `/v1/onibus` routes return 400 instead of 500.
- `PUT /v1/alunos/me` is a partial update again: omitted fields are left alone. Before,
  the schema defaulted every omitted field to `None`, so sending only the address wiped
  `nome` and `matricula` and ended in a 500. `nome` and `endereco_casa` now return 400
  when sent as null.

### To do
- Remove the municipal route subscription (`RotaAluno`) together with the scheduled flow
  (see `TODO.md`, debt #8)
