# aero example

No data files: the ISA table is computed. See `docs/guide/aero-tutorial.md`.

```bash
av aero isa 11000 --geopotential          # 216.65 K, 22632.06 Pa, 0.3639 kg/m3 (ISA 1976 table values)
av aero nondim --velocity 250 --length 3 --altitude 10000
```
