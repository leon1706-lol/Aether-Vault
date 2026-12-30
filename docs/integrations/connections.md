# Connections and sign-ins

A connection is a named sign-in to a system a project comes from or goes to.

```bash
av connection add hub --kind huggingface --secret-ref env:HF_TOKEN
av connection list
av connection test hub
```

A secret is typed at a prompt, read from standard input, or named as `env:NAME`, `file:PATH` or `command:PROGRAM ARGS`
(which covers password managers and cloud secret stores). It is never a flag value and never printed.

## Sign-ins that are already on this PC

```bash
av connection import --list
av connection import
```

AV looks for Hugging Face, Weights & Biases, Kaggle, GitHub, GitLab, Google Cloud, Azure, AWS profiles, Docker and a
project's `.dvc/config.local`, and asks once for each one. The connection records only where the sign-in is
(`login:github`); the secret is read when it is used and goes to that tool's own address, nowhere else.

Without a terminal, and in CI, nothing is taken unless you name it with `--use-login NAME`. Removing a connection leaves
the other tool signed in.
