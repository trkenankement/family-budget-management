# Contributing

English is the primary repository language; Turkish user documentation is maintained alongside it.

- Discuss bugs or proposals through issue templates. Never submit personal financial records.
- Create short-lived branches from `dev` and open pull requests into `dev`. Merge to `main` only after review and successful CI. Publish stable releases from `main` using calendar version `YYYY.NN` (no `v` prefix).
- Keep changes narrowly scoped. Test data integrity, permissions, calculations and relevant UI behavior; add regression tests for corrected defects.

## Local checks

```bash
python -m pip install --only-binary=:all: --require-hashes -r app/requirements.txt
python -m unittest discover -s app/tests -v
node --test app/tests/web.test.mjs
npm ci --ignore-scripts --prefix app/tests/ekran
npm test --prefix app/tests/ekran
```

CI verifies Windows, Docker and Home Assistant packages. Keep detailed test reports outside source control. See [security](SECURITY.md) and [privacy](docs/privacy.md).

## Rollback

Back up the installation and verify release checksums before restoring an earlier package. Preserve application and Home Assistant data, and restore a compatible backup if the schema differs. Do not overwrite an existing household to test a release.
