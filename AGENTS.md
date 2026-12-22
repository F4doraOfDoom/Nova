# Working on Freefall On-Prem

This is the Windows air-gap fork at [F4doraOfDoom/freefall-airgap](https://github.com/F4doraOfDoom/freefall-airgap). `origin` is the fork. `upstream` is [walidboulanouar/freefall](https://github.com/walidboulanouar/freefall).

**Start with [airgap/UPDATE.md](airgap/UPDATE.md) for every upstream refresh or binary release.** It contains the exact branch, pin, build, offline trace, Windows, model, publish, download and rollback steps. [airgap/README.md](airgap/README.md) describes the architecture and build tools. [.github/README.md](.github/README.md) is the fork's GitHub landing page. The root README and inherited release workflow describe upstream.

- Keep upstream history and the `airgap/` packaging layer. Merge on a review branch. Record both the upstream commit and matching Windows MSI tag. Review any change in the client, capture, provider, protocol, confirmation or speech code.
- The deliverable is one portable Windows x64 ZIP with its own runtime and CPU speech model. Preserve offline operation, scoped app access, human confirmation and a direct private Chat Completions endpoint. Ship no secrets, developer caches, test certificates, telemetry, hosted fallback or first-run installer.
- Test the extracted release ZIP. Keep the deliberate blocked control separate from app traffic. Distinguish Wine/simulator evidence from native Windows, microphone and real internal-model results. Record failures, skips and untested paths. Never infer a verified live deployment from a public model name.
- Use an unused `airgap-X.Y.Z` tag on the tested fork commit. Keep previous artifacts intact. The upstream `v*` workflow builds different packages. Verify the four public assets against the exact tested files after publication.

For an internal inference question see [the optional model diagnostic](airgap/diagnostics/README.md). For a historical baseline see [the test report](airgap/TESTING.md).
