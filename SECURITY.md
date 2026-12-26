# Threat model

RuntimeLens reads memory in production, so the first question is how it could be abused.

| Attacker | What stops them | What they can still do |
| --- | --- | --- |
| Coding agent, or text injected into it | No approve tool. The investigator token gets 403 on approval. Fields must be in the service policy. | File proposals up to the limits, which can block its own team for a while. Read evidence it is entitled to, revoke probes. |
| Compromised control plane or database | Workers verify an Ed25519 signature over the exact scope and their own policy file. | Deny service, hide a revocation until the signed expiry, grant extra slots up to each worker's own cap, read stored evidence. |
| Curious insider | Requester and reviewer must differ. Every proposal, approval, grant and evidence read is chained in the audit log. | Collude with a reviewer. |
| Database administrator | Rewriting history breaks the hash chain, and head hashes are logged outside the database. | Rewrite entries newer than the last exported anchor. Deleting the whole chain shows only if someone checks from an anchor. |
| Client faking another subject | Nothing in this repository. The gateway must overwrite the subject header after authentication. | If the gateway passes the header through, cause captures of their own request only. |
| Another workload in the cluster | Its token names another service account, or was made for another audience or for no pod. A worker reaches only its own service, and only the rows and permits of its own pod. | Nothing without a listed account. With one: spend capture slots of its own service. |
| Someone with a shell in the pod | Out of scope: they can already read process memory. | Everything. |

Capture reads data only. It never evaluates expressions, calls `repr`, or touches properties, and it withholds values that look like tokens, keys, emails or card numbers. Pattern matching misses secrets, so the allowlist is the real control. Text over 64 characters, or 4,096 for hashed fields, is withheld without being read.

The kill switch stops capture and disclosure: snapshots waiting in a worker are destroyed. It cannot recall an upload already on the wire, or evidence already stored.

Captured values are untrusted input. `rl.py export-test` writes them only as literals of known types, but read the generated test before you run it.

## Who a worker is

`RL_WORKLOAD_AUTH=kubernetes`: each pod gets a token made for it and for the audience `runtimelens`. The control plane sends it to the TokenReview API, checks the audience in the answer, and looks the account up in `principals.json`. An answer is remembered for 60 s, so the token of a deleted pod can work for that long. If Kubernetes does not answer, workers get a 503 and nothing new is armed or disclosed.

For this the control plane has access to the Kubernetes API, with one right: create a TokenReview. It cannot read secrets, list pods or make tokens. It does see the workers' tokens, but they are made for its own audience, so the Kubernetes API refuses them.

`RL_WORKLOAD_AUTH=static` is for the Compose lab. All workers share one token, so any of them can speak as another.

## Lab shortcuts to replace before real use

Static tokens for people (use OIDC), plain HTTP inside the cluster (use mutual TLS: the worker's token travels over it too), and secrets in environment variables.

Report problems privately to the maintainer. Never include captured production values.
