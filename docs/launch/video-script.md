# Three-minute demo: shot list

| Time | Screen | Voice-over |
|---|---|---|
| 0:00 | Terminal, empty folder | "This is a model folder. Here is how I version it." |
| 0:10 | `pip install aether-vault`, `av --version` | "One install, no server needed to start." |
| 0:25 | `av init --mode local --yes --no-repl` | "A repository, in a second." |
| 0:35 | Copy a 1 GB `.safetensors` in; `av add`; `av commit -m baseline --metric val_loss=0.52` | "The first commit stores the checkpoint, split per layer." |
| 1:05 | Fine-tune script touches two layers; `av add`; `av commit -m "fine-tune" --metric val_loss=0.41` | "Second commit: look at the size." |
| 1:30 | `du -sh .av` before and after | "Only the changed layers were stored." |
| 1:45 | `av diff HEAD~1` | "A semantic diff: which tensors moved and by how much." |
| 2:05 | `av --output json status` | "Every command has a JSON mode, which is how agents use it." |
| 2:20 | `av policy set main val_loss "<" --threshold 0.45`, `av promote --into main --dry-run` | "A policy gate decides what may reach main, not the agent." |
| 2:40 | Stop the registry, `av push` prints the queued message, restart, `av push` succeeds | "Offline? Nothing is lost." |
| 2:55 | Title card with the repo URL | "Aether-Vault. Free for research and evaluation." |

Record at 1080p, 14-pt terminal font, no cuts inside a command. Capture the real size numbers on the day.
