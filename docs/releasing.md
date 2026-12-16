# Publishing LangReplay to PyPI

LangReplay's canonical package name is `langreplay`. The current first-release candidate is `0.1.0` (alpha). This runbook prepares publication; it is not evidence that the project name is reserved or a release exists. Confirm availability and ownership with PyPI before publishing. PyPI distributions are publicly downloadable even if the GitHub repository is private; review the files and obtain maintainer approval before publishing.

## 1. Validate locally

From a clean checkout with Python 3.10+ (Python 3.12 recommended for release work):

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev,release]"
ruff check src tests scripts
pytest
python -m build
python -m twine check --strict dist/*
python scripts/check_distribution.py dist
```

On Windows use PowerShell's `.venv\\Scripts\\Activate.ps1`. Build from a clean checkout (remove stale build/ and dist/ first). The default build creates an sdist and a wheel built from that sdist. The smoke script installs each separately in a fresh virtual environment outside the checkout, verifies distribution/runtime version consistency and package assets, runs the offline demo, discovers a built-in Flow Studio example, and exercises the local UI and documentation endpoints. Dependency installation may need network access; the demo itself is offline. `make dist` also builds both artifacts and checks metadata.

Inspect the contents of both files before release; never include private trace evidence, tokens, customer data or local configuration. Only synthetic example traces belong in the distribution.

## 2. Configure Trusted Publishing (one-time, maintainer action)

Create accounts with two-factor authentication on [PyPI](https://pypi.org/) and [TestPyPI](https://test.pypi.org/). They are independent services.

In GitHub Settings → Environments create environments named `testpypi` and `pypi`. Restrict testpypi deployments to main and pypi deployments to approved release tags (v*). Configure required reviewers and protect release tags where your GitHub plan supports these controls. Review workflows and restrict who can publish a GitHub Release. If environment protection is unavailable, do not treat it as an approval gate.

Configure a pending publisher for a new project (or a trusted publisher for a project you already own):

- [TestPyPI publisher management](https://test.pypi.org/manage/account/publishing/)
- [PyPI publisher management](https://pypi.org/manage/account/publishing/)

| Field | TestPyPI | PyPI |
| --- | --- | --- |
| PyPI project name | langreplay | langreplay |
| Owner | ruslanmv | ruslanmv |
| Repository | langreplay | langreplay |
| Workflow filename | release.yml | release.yml |
| Environment | testpypi | pypi |

Do not create long-lived API tokens for this workflow. The publish jobs use OIDC and only those jobs have id-token: write. They download previously tested distributions without checking out or executing repository code. The workflow uses versioned action references; review upstream changes and consider pinning approved full commit SHAs as part of your security policy.

## 3. Rehearse on TestPyPI

Merge the packaging PR first. From the main branch, run Actions → Build & Publish to PyPI → Run workflow. Manual dispatch publishes only to TestPyPI after the build and smoke checks pass; it does not publish to production PyPI. The target version must not already exist on TestPyPI. Do not retry an already uploaded filename; versioned release files are immutable.

After successful upload, test from a clean environment. Install runtime dependencies from the normal PyPI index first rather than mixing package indexes:

```bash
python -m pip install "PyYAML>=6.0"
python -m pip install --no-deps --index-url https://test.pypi.org/simple/ langreplay==0.1.0
langreplay demo
```

Check the project description, wheel contents, source links and release metadata on TestPyPI. Relative GitHub README links and Mermaid may not render the same way on PyPI; use the package's official project links to navigate to GitHub. Verify that the repository is publicly accessible if you intend to launch it as open source.

## 4. Publish the first release

1. Confirm ownership/availability of the project on production PyPI and all gates above.
2. The release tag supplies the published version. The build stamps both pyproject.toml and src/langreplay/__init__.py in the ephemeral checkout before installing or building; it does not push a commit. Keep the two development versions in main aligned for source installs and manual TestPyPI rehearsals. Tags must use canonical vX.Y.Z or vX.Y.ZaN/bN/rcN; do not reuse published versions.
3. Review the main commit that passed the checks. Create tag `v0.1.0` at that commit, and publish a GitHub Release using that tag (mark pre-release if appropriate). The release event is the production publishing trigger; creating a tag alone is not enough. Do not publish a release until you intend to upload publicly.
4. The release workflow validates the tag, stamps both versions, runs source checks and builds/tests both artifacts from the tagged revision, attaches the tested distributions to the GitHub Release, then publishes the same artifacts through the protected pypi environment. It rebuilds from the release commit rather than promoting the TestPyPI bytes, so confirm the tested commit matches and review the resulting artifacts.
5. Confirm the official project at https://pypi.org/project/langreplay/ and install the exact version in a fresh environment:

```bash
python -m pip install langreplay==0.1.0
langreplay demo
```

After successful publication, update the README to make PyPI installation the default and add a real PyPI version badge. Keep source installation for contributors.

If a publish fails, check logs and the PyPI release files before retrying. If release assets were already attached, rerun only failed jobs rather than replacing existing assets. If an asset upload partially succeeded, inspect and resolve the partial upload before retrying; the workflow deliberately does not clobber assets. Never delete or overwrite a released version to force an upload; use a corrected new version, and consider yanking a broken release. No automatic publishing on pull requests or ordinary pushes.

## References

- [PyPI: create a project with a pending Trusted Publisher](https://docs.pypi.org/trusted-publishers/creating-a-project-through-oidc/)
- [PyPI: publishing with a Trusted Publisher](https://docs.pypi.org/trusted-publishers/using-a-publisher/)
- [PyPI: Trusted Publishing security model](https://docs.pypi.org/trusted-publishers/security-model/)
- [Python packaging: publishing distribution releases with GitHub Actions](https://packaging.python.org/en/latest/guides/publishing-package-distribution-releases-using-github-actions-ci-cd-workflows/)
