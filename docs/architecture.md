# BusKá Corporate Backend — Architecture

This document describes `corporate-backend` as it stands today: a fork of
`municipal-backend` renamed to a generic tenant model, with a plugin
mechanism added for client-specific extensions. For the reasoning behind the
fork, the ownership split, and where this repo is headed, see
[`../ARQUITETURA_REPOSITORIOS.md`](../ARQUITETURA_REPOSITORIOS.md). For the
plugin contract itself, see [`plugins.md`](plugins.md).

## Tech Stack

| Component | Technology |
|-----------|------------|
| Framework | Flask + Flask-RESTX |
| Database | PostgreSQL + PostGIS |
| ORM | SQLAlchemy + GeoAlchemy2 |
| Serialization | Marshmallow |
| Authentication | Flask-JWT-Extended |
| Package Manager | uv |

## Project Structure

```
app/
├── __init__.py          # Flask app factory: extensions, product namespaces, plugin discovery
├── extensions.py        # Scheduler and rate limiter (Flask-Limiter)
├── scheduler_main.py    # Entry point of the separate scheduler process
├── core/
│   ├── config.py         # Corporate settings on top of buska_core.config.Settings
│   ├── exceptions.py     # Re-exports buska_core.exceptions
│   ├── error_handlers.py # buska_core handlers + 429 and the JWT blocklist rule
│   └── transaction.py    # buska_core transactional() bound to db.session
├── models/
│   ├── base.py            # SQLAlchemy db instance
│   ├── enum.py            # Enums (DiaDaSemana, StatusViagem, UserRole, TipoInstituicao, ...)
│   ├── organizacao.py      # Organizacao (tenant)
│   ├── user.py             # User, Motorista, Gestor, Aluno
│   ├── geo.py               # Ponto, Endereco (PostGIS), Instituicao
│   ├── rota.py               # Rota, RotaPonto, HorarioRota, DiasOperacao, RotaAluno
│   ├── viagem.py              # Viagem, SolicitacaoViagem, ViagemPonto, AlunosConfirmados, TelemetriaViagem
│   ├── onibus.py               # Onibus (vehicle), JanelaDisponibilidade
│   ├── credencial_embarque.py  # CredencialEmbarque (QR boarding)
│   ├── telemetria.py           # TelemetriaVeiculo (battery)
│   ├── consentimento.py        # Consentimento (LGPD)
│   ├── retencao_legal.py       # RetencaoLegal (data kept after account deletion)
│   ├── convite.py              # Convite (passenger invitations)
│   ├── grupo.py                # Grupo, GrupoMembro, RegraEmailGrupo (passenger groups)
│   ├── ticket.py               # PoliticaTicket, SaldoTicket, MovimentoTicket
│   ├── projeto.py              # Projeto (student projects)
│   ├── parametros_operacao.py  # ParametrosOperacao (on-demand settings per organization)
│   ├── ocorrencia.py           # Ocorrencia
│   ├── notificacao.py          # Notificacao
│   └── password_reset.py        # PasswordResetToken
├── schemas/
│   └── *_schema.py       # Marshmallow schemas for validation + serialization
├── services/
│   └── *_service.py      # Business logic layer
├── api/
│   ├── contracts/
│   │   └── *_contract.py    # Flask-RESTX models for Swagger (documentation only)
│   └── controllers/
│       └── *_controller.py  # Flask-RESTX endpoints
├── tasks/
│   └── *_tasks.py        # Scheduler jobs
└── utils/
```

`Aluno` (in `user.py`) and `Instituicao` (in `geo.py`) are BusKá-specific
(school transport), not something PaqTcPB or a future corporate client needs,
but they still live in the shared files: the split into their own modules has
not been done. See
[`../ARQUITETURA_REPOSITORIOS.md`](../ARQUITETURA_REPOSITORIOS.md) section 2
for the ownership rule, and section 5 for the test that decides what belongs
in a shared core versus a product module.

## Architecture Pattern

```
┌─────────────┐     ┌─────────────┐     ┌─────────────┐     ┌─────────────┐
│  Controller │ ──▶ │   Service   │ ──▶ │    Model    │ ──▶ │  Database   │
│  (Routes)   │     │  (Logic)    │     │   (ORM)     │     │ (PostgreSQL)│
└─────────────┘     └─────────────┘     └─────────────┘     └─────────────┘
       │                   │
       ▼                   ▼
┌─────────────┐     ┌─────────────┐
│   Schema    │     │  Exception  │
│ (Validate)  │     │  (Errors)   │
└─────────────┘     └─────────────┘
```

| Layer | Responsibility |
|-------|----------------|
| **Controller** | HTTP handling, request parsing, schema validation, response serialization |
| **Service** | Business logic, authorization checks, database transactions |
| **Model** | Data structure, relationships, ORM mapping |
| **Schema** | Input validation, output serialization (single source of truth) |
| **Exception** | Typed errors with HTTP status codes |

## User Roles (Polymorphic Inheritance)

```
User (usuario)
├── Motorista (motorista) — driver, operates trips
├── Gestor (gestor)       — manager, full access to the organizacao's data
└── Aluno (aluno)         — passenger: confirms trips and requests on-demand rides
```

Joined-table inheritance on `usuario_id`.

## Extending this product

Client-specific work does not get added directly to `app/`. It registers
through the plugin mechanism in [`plugins.md`](plugins.md):
`buska_core.plugins.discover_plugins("mebuska.plugins")`, called from
`app/__init__.py`, loads `register(app, api)`
callables published under the `mebuska.plugins` entry-point group by a
deployment repo (e.g. `mebuska-deploy` for PaqTcPB), and every client's
routes live under its own `/v1/<sigla>/` namespace so they cannot collide
with the product's own or with each other.

## Multi-tenancy

Every tenant-scoped table carries `organizacao_id`, a foreign key to
`Organizacao`. `Organizacao` replaced the municipality-only `Prefeitura`
model so the same primitive serves a city government or a private client —
see `TODO.md`'s code-debt section 3 for what's still municipality-shaped on
the wire (`municipio_nome`/`municipio_uf` in a couple of schemas, kept for
backward compatibility).

One exception is the institution CNPJ, which is unique across all
organizações rather than per tenant. `POST /v1/instituicoes/` stores the
CNPJ (digits only) as `codigo_externo` with `fonte="MANUAL"`, and the
`uq_instituicao_fonte_codigo_externo` constraint on `(fonte, codigo_externo)`
has no `organizacao_id`. So two organizações cannot register the same CNPJ:
the second one gets 409. That 409 also tells the caller the CNPJ exists in
another organização, which is accepted because a CNPJ is public data. To
make it per tenant, add `organizacao_id` to that unique key in a migration.

## Error Handling

Custom exceptions are raised in services and caught by global Flask error
handlers:

```python
# Service raises
raise NotFoundError("Usuário não encontrado")

# Global handler returns
{"error": {"code": "NOT_FOUND", "message": "Usuário não encontrado"}}, 404
```

Available exceptions: `NotFoundError` (404), `ValidationError` (400),
`ForbiddenError` (403), `UnauthorizedError` (401), `ConflictError` (409).

## Database

PostgreSQL with the PostGIS extension for geospatial queries. UUIDs as
primary keys (`uuid-ossp` extension). `updated_at` is set by a trigger only on
`usuario`, `rota` and `viagem` (initial migration); newer tables set it in the ORM
(`onupdate`).

## Running Locally

```bash
make run        # start the database + dev server
make db-create  # create schema and apply migrations
make seed       # populate seed data
make db-shell   # connect to the database via psql
```

## Environment Variables

| Variable | Description | Required |
|----------|-------------|----------|
| `DB_USER` | Database user | Yes, outside development (dev default: buska_user) |
| `DB_PASSWORD` | Database password | Yes, outside development (dev default: buska_pass) |
| `DB_HOST` | Database host | Yes, outside development (dev default: localhost) |
| `DB_PORT` | Database port | No (default: 5432; local dev uses 5433, see `.env.example`) |
| `DB_NAME` | Database name | Yes, outside development (dev default: buska_db) |
| `JWT_SECRET_KEY` | Secret for JWT signing | Yes, in production |
| `JWT_EXPIRES_HOURS` | Token expiration | No (default: 2) |

The full list, with defaults, is in `.env.example` and `app/core/config.py`.
