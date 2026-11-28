# Security policy

## Reporting a vulnerability in this project

Please use GitHub's **private vulnerability reporting** (repository -> Security -> Report a vulnerability) rather than a public issue. Include what you found, how to reproduce it and the impact.

## Security model (what the agent does and does not do)

- It downloads third-party repositories as **zip snapshots into a staging folder**, inspects them with read-only static checks, and either keeps or discards them. It **never executes, imports or installs** downloaded code and never gives it credentials.
- Static analysis cannot prove code is safe. "No findings" means "no known pattern matched". Treat everything under `discoveries/` as untrusted until you have reviewed it.
- A GitHub token, if you use one, needs **no scopes**. It is only ever sent to `api.github.com`, is read from the environment or a git-ignored `configuration/.env`, and is redacted from logs.
- Never commit `configuration/.env`, `configuration/config.local.json`, logs, the `discoveries/` folder or `database/staging/`. The provided `.gitignore` excludes them.

## Reviewing a downloaded repository

Read the generated `_discovery/DISCOVERY.md` (it lists static checks completed, concerns, checks **not** performed and manual-review items), then read the code itself in an isolated environment (virtual machine or container, no credentials, no network) before running anything.
