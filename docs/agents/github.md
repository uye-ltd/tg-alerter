# GitHub

- `.github/workflows/ci.yml` runs formatting, lint, import-linter contracts, strict MyPy, pytest with 95% coverage, tests against the lowest allowed direct dependencies, package and docs builds, the dependency audit, trivy filesystem and image scans, and an image smoke test with a dummy token. It runs on pull requests and branch pushes, and is called by the deploy workflow.
- `.github/workflows/deploy.yml` runs on pushes to `main`: CI, build and push of `ghcr.io/uye-ltd/tg-alerter:<sha>`, keyless cosign signature, promotion to `latest`. The server verifies the identity `deploy.yml@refs/heads/main`; renaming the file or branch breaks deployment.
- Actions are pinned to commit SHAs; write permissions are granted per job.
- Dependabot opens weekly PRs for uv, Docker, Compose, GitHub Actions, and pre-commit hooks.
