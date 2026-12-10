# Shell completion

`av completion SHELL` prints a tab-completion script for `bash`, `zsh`, `fish` or `powershell`.

```bash
av completion bash > ~/.local/share/bash-completion/completions/av
av completion zsh  > "${fpath[1]}/_av"
av completion fish > ~/.config/fish/completions/av.fish
av completion powershell | Out-String | Invoke-Expression
```

`av help` lists every command; `av help COMMAND` shows one command's help, like `av COMMAND --help`.

```bash
av help
av help tag
```
