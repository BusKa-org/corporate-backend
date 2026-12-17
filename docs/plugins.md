# Plugins — the client extension contract

Client deployment repos extend this product **without editing it**. They declare
registration callables under the `mebuska.plugins` entry-point group; the app
factory discovers and invokes them at startup.

This document is the contract. If you are building a deployment repo, this is
the whole interface you get.

---

## Declaring a plugin

In the deployment repo's `pyproject.toml`:

```toml
[project.entry-points."mebuska.plugins"]
telemetria = "paqtcpb.plugins.telemetria_van:register"
sap = "paqtcpb.plugins.sap:register"
```

Each target is a callable with this signature:

```python
def register(app: Flask, api: Api) -> None: ...
```

That is the entire contract. Everything else you need, you import from the
product: `from app.models.base import db`, `from app.extensions import scheduler`,
`app.config` for settings.

---

## Route namespacing — required

**Every company gets its own route namespace, keyed on the organisation's
`sigla`:**

```
/v1/<sigla>/<resource>
```

| Client | `Organizacao.sigla` | Namespace |
|---|---|---|
| Fundação Parque Tecnológico da Paraíba | `PAQTCPB` | `/v1/paqtcpb/...` |
| *(next corporate client)* | `ACME` | `/v1/acme/...` |

```python
# paqtcpb/plugins/telemetria_van.py
from flask_restx import Namespace, Resource

ns = Namespace("telemetria", path="/telemetria")


@ns.route("/bateria")
class Bateria(Resource):
    def post(self):
        ...


def register(app, api):
    api.add_namespace(ns, path="/v1/paqtcpb/telemetria")
```

### Why this is required, not a style preference

Plugins register **after** the product's own namespaces. Flask matches the first
registered rule, so on an exact path collision **the product wins and the plugin
route is silently dead** — no error, no warning, no log line. The plugin appears
to load fine and its endpoint simply never answers.

That precedence is deliberate and correct: a client must not be able to hijack a
product endpoint such as `/v1/auth/login`. But it means a colliding plugin route
fails in the most confusing way possible. Namespacing under `/v1/<sigla>/` makes
collision structurally impossible, both against the product and against any
future co-installed plugin.

Product-owned prefixes you must never register under: `/v1/auth`, `/v1/users`,
`/v1/consentimento`, `/v1/convites`, `/v1/grupos`, `/v1/notificacoes`,
`/v1/onibus`, `/v1/rotas`, `/v1/pontos`,
`/v1/routing`, `/v1/viagens`, `/v1/instituicoes`, `/v1/alunos`,
`/v1/ocorrencias`, `/v1/dashboard`, `/v1/embarque`, `/v1/telemetria`.

One exception: the PaqTcPB plugin keeps the paths the on-demand model had while it
lived in the product (`/v1/rotas/<id>/solicitacoes`, `/v1/rotas/<id>/viagem-ativa`,
`/v1/viagens/<id>/declaracao`, `/v1/viagens/<id>/solicitacao`,
`/v1/viagens/<id>/iniciar-percurso`, `/v1/onibus/<id>/janelas...`), so released apps
keep working. The product no longer serves them; do not reuse them in the product.

### If a route should not be client-specific

Then it is not a plugin. A capability the *next* corporate client would also
want belongs in this product, not in a deployment repo — see
`ARQUITETURA_REPOSITORIOS.md` §5 for where the line sits. Raise it as a product
issue rather than shipping it under your namespace.

---

## Discovery, ordering, and failure

**Discovery.** `plugins=None` (the default) discovers via entry points.
`plugins=[...]` uses the given list verbatim and skips discovery entirely —
including `plugins=[]`, which means "no plugins", not "go find them". Tests use
the explicit form.

**Ordering.** Plugins are sorted by entry-point name before loading, so
registration order is deterministic across environments. Do not rely on that
order for correctness — plugins must not depend on each other.

**Failure is loud.** A plugin that raises during import or during `register()`
aborts application startup, and the traceback names the offending module. This
is intentional: a half-registered API that silently lacks routes is worse than a
process that refuses to start.

**Discovery is logged.** `discover_plugins()` (from `buska_core.plugins`) emits an INFO record naming every
entry point it found, *before* loading any of them:

```
INFO  buska_core.plugins  - Plugins discovered  {"group": "mebuska.plugins", "plugins": ["sap", "telemetria"]}
```

The structured `plugins` field renders in the production JSON log; the
development console formatter shows only the message text. If your plugin is not
behaving, check this line first — an empty list means the entry point was never
declared or the package is installed in a different virtualenv, which is a
packaging problem, not a code problem.

---

## Models

A plugin defines its own tables with the product's `db`:

```python
from app.models.base import db


class Projeto(db.Model):
    __tablename__ = "projeto"
    ...
```

They live in the same `db.metadata` as the product's tables, so foreign keys to
product tables (`organizacao.id`, `usuario.id`, ...) just work. Import your
models from your plugin module so they are registered before `register()`
returns. Never redefine or alter a product table from a plugin.

### Columns on product tables

A plugin may map extra columns on a product model when its own lineage (or a frozen product
revision) created them. Assign them on the model class at import, before anything queries
it, and list them in `OWNED_COLUMNS` (see `docs/migrations.md`):

```python
from app.models.base import db
from app.models.rota import Rota

Rota.cor = db.Column(db.String(7), nullable=True)
```

To show such a column in the API, register it in `app.core.providers.entity_fields` from
`register()`. The entities are `"rota"`, `"horario"` and `"viagem"`:

```python
from flask_restx import fields as doc_fields
from marshmallow import fields

from app.core import providers


def register(app, api):
    providers.entity_fields["rota"]["cor"] = providers.EntityField(
        output=fields.String(),  # response schemas
        create=fields.String(load_default=None),  # POST input
        update=fields.String(),  # PUT input
        doc=doc_fields.String(description="Cor da linha"),  # OpenAPI
    )
```

A slot left `None` keeps the field out of that role. The timetable has one input schema for
POST and PUT, so `"horario"` uses `create` only; `doc` shows on the OpenAPI models of every
role that is set. Accepted timetable input is copied onto `HorarioRota`; a replaced timetable
keeps the values the request did not send. Route input goes through the route type's
`hooks.TipoViagemHandler.validar_parametros_rota`, which returns the values to store; a route
type without that handler refuses the field (400).

---

## Operation parameters

A route-type plugin (the on-demand engine) reads, per organization, the minimum riders, the pause between
trips and the driver lead time through `app.services.parametros_operacao_service`.
Without a plugin every organization gets the `OPERACAO_*_PADRAO` settings. A plugin
that stores them registers its own provider in `register()`:

```python
from app.services.parametros_operacao_service import (
    ParametrosOperacao,
    parametros_padrao,
    registrar_provedor,
)


def provedor(organizacao_id: UUID) -> ParametrosOperacao:
    linha = ...  # the organization's saved row
    if linha is None:
        return parametros_padrao(organizacao_id)
    return ParametrosOperacao(
        minimo_alunos=linha.minimo_alunos,
        pausa_entre_viagens_minutos=linha.pausa_entre_viagens_minutos,
        antecedencia_motorista_minutos=linha.antecedencia_motorista_minutos,
    )


def register(app, api):
    registrar_provedor(app, provedor)
```

The provider runs inside a request or job app context. Validation ranges live in
`app.core.config` (`OPERACAO_MINIMO_ALUNOS_MIN/MAX`, `OPERACAO_MINUTOS_MAX`). The legacy
`parametros_operacao` table stays in the product's schema for the PaqTcPB plugin to map.

---

## Migrations

Plugins that add tables own their own Alembic lineage. See `docs/migrations.md`.
Never write revisions into the product's `migrations/versions/`.

## Settings

Read your own settings from the environment inside the plugin
(`os.getenv("PAQTCPB_...")`), prefixed with your sigla. Do not edit the product's
`Settings` class and do not add keys to its `.env.example`: that would put client
config in the product.

## Scheduler jobs

Periodic jobs run only in the dedicated scheduler process (`app.scheduler_main`,
`RUN_SCHEDULER` on); the API's gunicorn workers have it off. Register yours from
`register()` with `registrar_job`:

```python
from buska_core.scheduler import with_app_context

from app.extensions import scheduler
from app.utils.scheduler_setup import registrar_job


# Module-level: the job store pickles jobs by `module:name` reference.
@with_app_context(scheduler)
def job_sincronizar_sap() -> None:
    ...


def register(app, api):
    registrar_job(app, job_sincronizar_sap, "interval", id="paqtcpb_sap", minutes=15)
```

```python
registrar_job(app, func, trigger, *, id, **kw) -> None
```

- A no-op when `RUN_SCHEDULER` is off, so call it unconditionally.
- `trigger` and `**kw` are passed to APScheduler's `add_job` (`"interval"` with
  `minutes=`, `"cron"` with `hour=`, ...). It always uses `replace_existing=True`:
  jobs persist in the `apscheduler_jobs` table across restarts.
- Prefix the `id` with your sigla. Reusing an id the product dropped (a job that
  moved from the product to your plugin) is fine: it replaces the old row.
- The scheduler is already running when plugins load, so the job starts right
  away and shows in the `Scheduler up with N jobs` log line.

**Removed jobs.** When a job's function no longer imports (it moved out of the
product, or a plugin was uninstalled), APScheduler logs
`Unable to restore job "<id>" -- removing it` and deletes the row on its next
read. The scheduler keeps running. The flip side: every process that reads the
job store must have the same plugins installed, or it deletes their jobs.

## Hooks

Beyond routes and jobs, the product exposes extension points (hooks) at the
places where client behaviour differs, so a plugin can plug logic into a product
flow without editing it. They live in `app/core/hooks.py`; a plugin subscribes
to them from `register()`. If the hook you need does not exist, raise it as a
product issue rather than patching the product from the plugin.

---

## Testing your plugin

Use the explicit form so your test does not depend on the package being
installed:

```python
from app import create_app
from paqtcpb.plugins.telemetria_van import register


def test_plugin_registers_route():
    app = create_app(plugins=[register])
    assert app.test_client().post("/v1/paqtcpb/telemetria/bateria").status_code != 404
```

Assert `!= 404` rather than a specific success code — a 404 is exactly the
signature of the silent-collision failure this document exists to prevent.
