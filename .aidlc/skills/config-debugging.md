Checklist for configuration and environment failures (check cheapest causes first):
1. Missing dependency -> add to the manifest, run the install command once.
2. Wrong working directory / import path (e.g. missing `__init__.py`, wrong `-t .`, wrong relative path).
3. Missing env var -> give a safe default in code and document in `.env.example`; never write real secrets.
4. Port in use / wrong host (`0.0.0.0` in containers) / wrong start command.
5. Version mismatch (engine fields, lockfile drift) -> relax or fix the pin, do not rewrite the project.
6. Build tool config (tsconfig, vite config, eslint) -> smallest edit that satisfies the error message.
Change ONE thing per attempt so the next error message is informative.
