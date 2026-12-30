# Migration Integrity Certificate

One signed file that says what a migration preserved and what it did not.

```bash
av migrate certificate show mig_1a2b3c4d
av migrate certificate verify mig_1a2b3c4d --repo
av migrate certificate export mig_1a2b3c4d report.html --html
av migrate certificate export mig_1a2b3c4d shared.avcert.json --hide-names
```

!!! note

    This certificate records what was compared and what was found. It is signed by the person or organisation named
    in it. It is not a certification by an independent authority. The time in it is the signer's clock.

## What it holds

Source and target, a root and a count for files, revisions, metadata, references and links, the hash methods, every
kind of conversion, the three separate results (transferred, verified, meaning converted), every open point, the plan
hash and options, approvals, versions, times and the signer's key fingerprint.

The result is **complete** only when every item was transferred, checked and converted and nothing is open. Anything
else is **complete with exceptions**, and the exceptions are listed first. A migration that is paused, failed,
cancelled or rolled back gets no certificate; rolling one back later marks its certificate as withdrawn.

## Checking it

`verify` answers whether the file is unchanged and which key signed it; `--key` also requires a fingerprint you
already know, which is what ties it to a person. `--repo` checks that the repository still holds the commits and
refs it lists. A changed file ends with exit code 26.

Someone without Aether-Vault can check it with the Apache-2.0 package:

```bash
pip install "aether-vault-plugin-sdk[certificate]"
python -m av_plugin_sdk.certificate shared.avcert.json
```

`--against-source` also reads the source again and says whether it still matches. It needs the repository the
migration ran in.

## Sharing without names

Paths, people, addresses and the plain manifest root are not in the signed part: it holds only a salted hash of each.
`--hide-names` leaves the values out, and the signature and every root stay valid. Keys, counts, commit ids and ref
names remain.

## The key

The first certificate makes a personal signing key in your AV user folder. It is separate from a repository's signing
key, so commits do not start being signed because of it.
