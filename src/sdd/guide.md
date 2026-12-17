# How to write an sdd spec

A spec is a YAML file named `<feature>.spec.yaml`. It is the source of truth for a feature:
documentation is generated from it and tests are checked against it. Write what the system
must do, not how the code does it.

## Workflow

1. Decide who uses the feature and how (see *Choose the kind*). `sdd new <feature-name> --kind <kind> -d <dir>` then creates a valid skeleton. Start from it; never write a spec from scratch.
2. Fill the sections in this order: `errors`, `contracts`, `rules`, `states`, `requirements`, `security`, `performance`. Define a thing before you reference it.
3. Run `sdd validate <file>` after each section. Fix every reported error before you continue.
4. To implement or test one item, run `sdd context <file> <ID>` and work from that output only.

## Choose the kind

A contract describes the interface that the user of the feature touches, not the code behind it. Ask who uses it and how:

| Who uses it, and how | `kind` | Outcomes | What a test does |
|---|---|---|---|
| A person or a script runs a command | `cli` | exit codes | runs the installed program |
| A browser or a program sends an HTTP request | `http` | statuses | sends the request to the running server |
| A program sends a GraphQL query or mutation | `graphql` | `data`, `partial`, `error` | sends it to the running server |
| A program calls a gRPC method | `grpc` | gRPC statuses | calls the running server |
| A message goes through a broker, a queue or a webhook | `event` | `accepted`, `rejected` | checks or delivers the message |
| A person or a program reads or writes a file | `file` | `accepted`, `rejected` | reads or writes the real file |
| Other code calls it | `function` | a result, or an error in `raises` | calls it |

- Use `function` only for the public API of a library, or for a part that other features build on. A command is not a `function` because a function implements it: its user types words and reads text, so specify the words and the text.
- A feature with two interfaces has two contracts. Put a rule that both share in `rules`, not in each contract.
- `outcomes` lists everything the user can get back. An outcome that is not in the list fails the test that sees it, and every outcome in the list needs a passing test that sees it.
- An outcome gives the `errors` that end in it. When several errors share one outcome, `error_code` says where the answer holds the error's `code`, e.g. `/body/code`.
- Mark an outcome `invalid_input: true` when it answers input that the contract does not allow, such as a missing option. Without the mark, a test that gives such input fails.
- A requirement is covered only when a passing test of it used its contract through sdd.

## Rules

- Only use the fields shown in the skeleton and the example below. Unknown fields are errors.
- IDs: requirements `FR-001`, rules `BR-001`, errors `ERR-001` (always three digits). Contracts and state machines use `snake_case` names. Never renumber or reuse an ID.
- Every reference must exist: `contract`, `rules`, `states` and `errors` in a requirement; `raises` in a contract; `error` in a decision-table row; contract names in `authz` and `performance`. An error's `http_status` must be the status of the outcome it is in.
- Scenarios use concrete values ("2 units at 2500 cents"), never vague ones ("some items").
- Decision tables are concrete examples. Include the values on both sides of every limit (e.g. 10 and 11 for "at most 10"). Every row gives a value for every input.
- `side_effects`: leave it out if unknown; write `side_effects: {}` when the requirement must change nothing. In `db`, use a row delta such as `+1` or a word such as `updated`. An event or external call must happen exactly once, unless it has a `count`: a number, or `any` for "at least once" (e.g. once per order line): `events: [OrderPlaced, { name: LinePriced, count: any }]`. `files` has the files `created`, `changed` and `deleted`, e.g. `files: { created: ["reports/{day}.csv"] }`: a path in the project or one that starts with `~/`, where `*` is a part of a name and `**` is anything. Writing a file is a side effect, and so is running another program that changes something (an external call). Write `{}` only if a person would agree that nothing changed. In `cache_set` and `cache_invalidated`, write keys such as `cart:{customer_id}`. Changes in memory are not side effects. Side effects describe what a success does: a use that fails must do nothing. When a failure does something, give it its own requirement.
- State machines: list every state as a key; terminal states map to `[]`.
- One error per distinct failure condition. `when` states the exact condition.
- `security.authz` maps each role to the contracts it may call; everything else is denied. Commands, events and files have no caller with a role, so they count only when a role names them. Set `security.denied_error` to the catalog error a refused call raises, and list that error in each contract's `raises`.
- `description`, `summary` and `rationale` may be several lines: use `|`.

## Example

```yaml
spec_version: 1
feature: newsletter-signup
title: Newsletter signup
status: draft
summary: Visitors subscribe to the newsletter with their email and confirm it by link.

errors:
  ERR-001: { title: Invalid email, code: INVALID_EMAIL, when: The email is not a valid address., http_status: 422 }
  ERR-002: { title: Already subscribed, code: ALREADY_SUBSCRIBED, when: The email has a confirmed subscription., http_status: 409 }

contracts:
  subscribe:
    kind: http
    endpoint: POST /subscriptions
    description: Starts a subscription and sends a confirmation email.
    body:
      type: object
      additionalProperties: false
      required: [email]
      properties:
        email: { type: string, maxLength: 254 }
    error_code: /body/code
    outcomes:
      202:
        body:
          type: object
          required: [status]
          properties:
            status: { type: string, enum: [pending] }
      409: { errors: [ERR-002] }
      422: { errors: [ERR-001], invalid_input: true }

rules:
  BR-001:
    title: Email must be valid
    description: An email needs one @ with text on both sides and a dot in the domain.
    inputs: [email]
    outputs: [outcome]
    decision_table:
      - { email: "ana@example.com", outcome: accepted }
      - { email: "ana@example", outcome: rejected, error: ERR-001 }
      - { email: "", outcome: rejected, error: ERR-001 }

states:
  subscription:
    initial: [pending]
    transitions:
      pending: [confirmed, expired]
      confirmed: [unsubscribed]
      expired: []
      unsubscribed: []

requirements:
  FR-001:
    title: Subscribe a new email
    contract: subscribe
    rules: [BR-001]
    states: [subscription]
    description: A new, valid email gets a pending subscription and a confirmation email.
    scenarios:
      - given: no subscription exists for "ana@example.com"
        when: a visitor subscribes with "ana@example.com"
        then:
          - the answer is 202 with status "pending"
          - one confirmation email is sent to "ana@example.com"
    side_effects:
      db: { subscriptions: +1 }
      events: [SubscriptionRequested]
      external_calls:
        - { service: mailer, operation: send_confirmation, when: once }
    errors: [ERR-001]
  FR-002:
    title: Refuse an email that is already subscribed
    contract: subscribe
    description: A confirmed email cannot subscribe again, and no email is sent.
    scenarios:
      - given: the email "ana@example.com" has a confirmed subscription
        when: a visitor subscribes with "ana@example.com"
        then: the request fails with ERR-002
    side_effects: {}
    errors: [ERR-002]

security:
  authz:
    anonymous: [subscribe]
  sensitive_fields: [email]

performance:
  subscribe: { p95_ms: 300 }
```

The other kinds, in short:

```yaml
contracts:
  convert_file:
    kind: cli
    description: Converts a file.
    command: convert  # or a program with fixed words: git commit
    arguments:
      files: { type: array, items: { type: string }, required: true }
    options:
      --format: { type: string, enum: [png, jpg], required: true }
      --force: { type: boolean, description: Replace the output file. }
    outcomes:
      0: { stdout: { pattern: "^wrote .+$" }, stderr: empty }
      1: { stdout: empty, stderr: { contains: "error: " }, errors: [ERR-001] }
      2: { stdout: empty, stderr: { contains: "usage:" }, invalid_input: true }
  find_order:
    kind: graphql
    description: Finds an order.
    document: |
      query FindOrder($id: ID!) { order(id: $id) { status } }
    variables:
      id: { type: string, required: true }
    outcomes:
      data: { data: { type: object, required: [order] } }
      error: { errors: [ERR-001] }
  get_order:
    kind: grpc
    description: Gets an order.
    proto: orders.proto
    method: orders.v1.Orders/GetOrder
    outcomes:
      OK: { response: { type: object, required: [status] } }
      NOT_FOUND: { errors: [ERR-001] }
  payment_received:
    kind: event
    description: The payment service says that an order is paid.
    channel: payments.received
    direction: consumed
    payload: { type: object, required: [order_id] }
    outcomes:
      accepted: {}
      rejected: { errors: [ERR-001] }
  settings:
    kind: file
    description: The user's settings.
    path: ~/.config/shop/settings.toml
    direction: read
    format: toml
    content: { type: object, required: [currency] }
    outcomes:
      accepted: {}
      rejected: { errors: [ERR-001], invalid_input: true }
```

Text outputs (`stdout`, `stderr`) are `empty`, `any`, or an object with one or more of `equals`, `contains`, `pattern` and `is_json` (a JSON Schema). A parameter is a JSON Schema, with `required: true` when the user must give it.

## Side effects in tests

Run the tests with the usual command of the language (`sdd test` runs it too). sdd watches the program from outside, so a test says nothing about side effects: sdd sees every file that is written, every connection and every program that is started, and compares them with the `side_effects` of the requirement. What nothing explains fails the test. Without `sdd test`, a requirement with `side_effects` is `unproven`.

- Send first, then expect. An answer of an interface that the test of a requirement never checks with `expect` fails that test.
- What a test does itself (to prepare data, to read it) is not a side effect. Uses of another contract are setup.
- Each test gets its own services, ports and directory, so tests can run in parallel.
- `tests/wiring.yaml` says how the tests reach the programs of the project, and what stands behind each service that they call. Write it once for the project. The program reads each address from an environment variable, as in production.

```yaml
programs:
  web:                              # a server: sdd starts it when a test uses it
    start: ./server --port {port}   # it runs in the directory of the test
    contracts: [place_order]        # needed when there are several programs
services:
  billing:                          # sdd answers, and records external calls
    fake: http                      # or grpc (with `proto` and `method`), or smtp
    env: BILLING_URL                # the program finds the fake there
    operations:
      charge: { request: "POST /charges", answer: { status: 201, body: { id: c-1 } } }
  shop-db:                          # sdd compares all tables, before and after
    real: postgres                  # or sqlite, with `path: shop.db` and no `env`
    schema: schema.sql
    env: DATABASE_URL
  redis:                            # events (PUBLISH, XADD) and cache
    real: redis
    env: { REDIS_HOST: "{host}", REDIS_PORT: "{port}" }
  kafka:                            # another server: sdd starts it and reads what is in it
    real: other
    start: ./kafka.sh {port}       # from the directory of wiring.yaml
    read: ./read-kafka.sh           # prints JSON: {"events": ["OrderPlaced"], "db": {}, "cache": {}}
    env: KAFKA_URL
  docker:                           # a program that works outside: each command is an external call
    program: docker
    operations: { start: "run *", stop: "rm *" }
```

## Input of an interface

| `kind` | Input |
|---|---|
| `cli` | the arguments and options by name (`"--force": true`), `environment`, `stdin` (piped text) or `typed` (text typed in a terminal) |
| `http` | `path`, `query`, `headers`, `body` |
| `graphql` | `variables`, `headers` |
| `grpc` | `request`, `metadata` |
| `event` | `payload`, `headers` |
| `file` | `parameters` (of the path), `content` |
