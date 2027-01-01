# areas

One folder per feature area, the same names as the Python areas. A screen lives here; the page under `../app/` only
shows it. `data.ts` is what the area reads and its pure helpers, `index.ts` the screens other areas may place.

An area reaches another only through `@/areas/<name>` or `@/areas/<name>/data` (ESLint enforces it); inside an area use
relative paths. What every area needs is not an area: the shell is in `../components/`, pure parts in `../ui/`.
