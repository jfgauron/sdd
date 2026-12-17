# Spec format

Write one file for each feature. Name it `<feature>.spec.yaml`. Each item has a stable ID. Tests use the ID to refer to the item.

| Section | Contents | ID |
|---|---|---|
| `requirements` | Behavior: description, scenarios, side effects, errors, and the contract, rules and states it uses | `FR-001` |
| `contracts` | Interfaces, in the terms of their user | `snake_case` |
| `rules` | Business rules as decision tables | `BR-001` |
| `states` | State machines. A transition that is not in the list is forbidden. | `snake_case` |
| `errors` | Error catalog: code, condition, HTTP status, retry | `ERR-001` |
| `security` | Authentication, roles for each contract, sensitive fields. Commands, events and files have no roles, unless you name them. | |
| `performance` | Latency and throughput budgets for each contract | |

A complete example is in [`examples/orders/spec/order_placement.spec.yaml`](../examples/orders/spec/order_placement.spec.yaml). `sdd guide` shows the authoring rules.

A second example, [`examples/shop`](../examples/shop/spec), has a contract of each kind.

## Contracts

A contract describes the interface that the user of the feature touches. It does not describe the code. `kind` tells who uses the interface, and how. You must always write it.

| `kind` | User | Fields | Outcomes |
|---|---|---|---|
| `cli` | A person or a script in a terminal | `command`, `arguments`, `options`, `environment`, `stdin` | Exit codes: `stdout`, `stderr` |
| `http` | A browser or a program | `endpoint`, `path`, `query`, `headers`, `body`, `content_type` | Statuses: `headers`, `body` |
| `graphql` | A program | `endpoint`, `document`, `variables`, `headers` | `data`, `partial`, `error`: `data` |
| `grpc` | A program | `proto`, `proto_root`, `method`, `request`, `metadata` | gRPC statuses: `response` |
| `event` | A broker, a queue or a webhook | `channel`, `direction`, `headers`, `payload` | When `consumed`: `accepted`, `rejected` |
| `file` | A person or a program | `path`, `parameters`, `direction`, `format`, `content` | When `read`: `accepted`, `rejected` |
| `function` | Other code | `target`, `input`, `output`, `raises` | None |

Use `function` only for the API of a library, or for a part that other features use.

```yaml
contracts:
  init:
    kind: cli
    command: shelly init
    description: Makes a project.
    options:
      --language: { type: string, required: true }
    outcomes:
      0: { stdout: { contains: "Made the" }, stderr: empty }
      1: { stdout: empty, stderr: { pattern: "^error: " }, errors: [ERR-001] }
      2: { stdout: empty, stderr: { contains: "usage:" }, invalid_input: true }
```

### Parameters

A parameter is an option, an argument, a header, a query value, a variable or a name in a path. Write its JSON Schema. Add `required: true` if the user must give it.

### Outcomes

`outcomes` contains all results that the user can get.

- A result that is not in `outcomes` fails the test.
- Each outcome must have a test that sees it.
- `errors` contains the catalog errors that cause the outcome. The `http_status` of an error must agree with the status of its outcome.
- `error_code` tells where the answer has the `code` of the error, for example `/body/code`. Use it when one outcome has more than one error. For `graphql`, the default is `/errors/0/extensions/code`.
- `invalid_input: true` shows that the outcome is the answer to input that the contract does not permit.

`stdout` and `stderr` are `empty`, `any`, or an object with one or more of these fields: `equals`, `contains`, `pattern`, `is_json`.

### gRPC

The messages are in the `.proto` file. `request` and `response` are optional. Use them for conditions that the `.proto` file cannot express. Streams are lists of messages. The tests need two more packages. To get them, change `pip install ./vendor/sdd` to `pip install './vendor/sdd[grpc]'` in `devcontainer.json`.

### Limits

- sdd does not find an option or an endpoint that is in the program but not in the spec.
- sdd does not support GraphQL subscriptions.
- sdd does not read graphical interfaces.

## Side effects

- Do not write `side_effects` when the side effects are not known.
- Write `side_effects: {}` when the requirement has no side effects.
- An event or an external call occurs one time. To change this, set `count`: a number, or `any` for one or more times.

```yaml
side_effects:
  db: { orders: +1 }
  events: [OrderPlaced, { name: LinePriced, count: any }]
  external_calls:
    - { service: inventory, operation: reserve, count: any }
    - { service: mailer, operation: send_receipt }   # one time
  files:
    created: ["reports/{day}.csv"]
    changed: ["~/.config/shop/settings.toml"]
    deleted: ["tmp/**"]
```

Paths in `files` are relative to the directory of the project, or start with `~/`. `*` and `{name}` are part of a file name. `**` is all files, also in lower directories. Each path in the list must match one or more files, and each changed file must match a path.

## Editor support

`schema/spec.schema.json` gives autocomplete and validation for `*.spec.yaml` files. The project devcontainer sets it up.
