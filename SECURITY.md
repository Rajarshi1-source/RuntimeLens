# Threat model

RuntimeLens reads memory in production, so the first question is how it could be abused.

| Attacker | What stops them | What they can still do |
| --- | --- | --- |
| Coding agent, or text injected into it | No approve tool. The investigator token gets 403 on approval. Fields must be in the service policy. | File noisy proposals, read evidence it is entitled to, revoke probes. |
| Compromised control plane or database | Workers verify an Ed25519 signature over the exact scope and their own policy file. | Deny service, hide a revocation until the signed expiry, grant extra slots up to each worker's own cap, read stored evidence. |
| Curious insider | Requester and reviewer must differ. Every proposal, approval, grant and evidence read is chained in the audit log. | Collude with a reviewer. |
| Database administrator | Rewriting history breaks the hash chain, and head hashes are logged outside the database. | Rewrite entries newer than the last exported anchor. |
| Client faking another subject | Nothing in this repository. The gateway must overwrite the subject header after authentication. | If the gateway passes the header through, cause captures of their own request only. |
| Someone with a shell in the pod | Out of scope: they can already read process memory. | Everything. |

Capture reads data only. It never evaluates expressions, calls `repr`, or touches properties, and it withholds values that look like tokens, keys, emails or card numbers. Pattern matching misses secrets, so the allowlist is the real control. Text over 64 characters, or 4,096 for hashed fields, is withheld without being read.

The kill switch stops capture and disclosure: snapshots waiting in a worker are destroyed. It cannot recall an upload already on the wire, or evidence already stored.

Captured values are untrusted input. `rl.py export-test` writes them only as literals of known types, but read the generated test before you run it.

Lab shortcuts to replace before real use: static bearer tokens (use OIDC for people and projected service account tokens for workloads), one workload token shared by every worker, plain HTTP inside the cluster, and secrets in environment variables.

Report problems privately to the maintainer. Never include captured production values.
