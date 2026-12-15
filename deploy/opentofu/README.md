# OpenTofu / Terraform reference

Installs the Aether-Vault Helm chart (`../helm/aether-vault`) on any Kubernetes cluster you already have, with
the owner token, database URL and Redis URL passed as sensitive variables. It manages the namespace and the
release only; the database and Redis stay yours (managed Postgres/Redis, or in-cluster operators).

```bash
cd deploy/opentofu
export TF_VAR_api_token="$(openssl rand -hex 32)"
export TF_VAR_database_url="postgresql+asyncpg://av_user:...@db.example.com:5432/aether_vault"
export TF_VAR_redis_url="redis://redis.example.com:6379/0"
tofu init && tofu plan && tofu apply
```

`terraform` works the same way. CI runs `tofu fmt -check` and `tofu validate` on every change here (the `opentofu`
job), so the module always parses and type-checks; it is applied for real only by you.

State holds the sensitive variables. Use an encrypted remote backend and never commit `terraform.tfstate`
(the repository's `.gitignore` already excludes it).
