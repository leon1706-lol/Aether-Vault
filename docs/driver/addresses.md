# av:// addresses

```
av://project@<commit>/weights.safetensors
av://project@v1.2.0/model.safetensors#tensor=encoder.weight
av://@sha256:<digest>
```

```bash
av driver resolve av://demo@main/data.csv
av driver open av://demo@v1/data.csv -o data.csv --require-pinned
```

A branch or tag is resolved once and the answer names the commit. A digest is not a key: it opens only if a repository you
may read contains it, and otherwise the answer is the same as for "does not exist".
