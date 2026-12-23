# Working on Nova

This is the Windows air-gap fork at [F4doraOfDoom/Nova](https://github.com/F4doraOfDoom/Nova). `origin` is the fork. `upstream` is [walidboulanouar/freefall](https://github.com/walidboulanouar/freefall).

**Start with [airgap/UPDATE.md](airgap/UPDATE.md) for every upstream refresh or binary release.** It contains the exact branch, pin, build, offline trace, Windows, model, publish, download and rollback steps. [airgap/README.md](airgap/README.md) describes the architecture and build tools. [.github/README.md](.github/README.md) is the fork's GitHub landing page. Keep the root and .github READMEs aligned. The inherited release workflow builds upstream.

- Keep upstream history and the `airgap/` packaging layer. Merge on a review branch. Record both the upstream commit and matching Windows MSI tag. Review any change in the client, capture, provider, protocol, confirmation or speech code.
- The deliverable is one portable Windows x64 ZIP with its own runtime and CPU speech models. Preserve offline operation, whole-desktop access with target verification, human confirmation and a user-configured Chat Completions endpoint. Ship no secrets, developer caches, test certificates, telemetry, hosted fallback or first-run installer.
- Test the extracted release ZIP. Keep the deliberate blocked control separate from app traffic. Distinguish Wine/simulator evidence from native Windows, microphone and real internal-model results. Record failures, skips and untested paths. Never infer a verified live deployment from a public model name.
- Use an unused `airgap-X.Y.Z` tag on the tested fork commit. Keep previous artifacts intact. The upstream `v*` workflow builds different packages. Verify the four public assets against the exact tested files after publication.

- Test both hands-free and push-to-talk. Check command routing on unseen examples only after freezing recognition rules. Keep field recordings, transcripts and real credentials out of Git. Distinguish synthetic replay latency from microphone input, remote inference, user approval and actual display refresh.
- For Windows control changes, run `airgap/tests/workday_stress.py`, `input_guard.py`, `navigation.py` and `everyday.py` using the packaged interpreter. A hover can replace a named button. Test the label again immediately before dispatch. Include window titles with identical prefixes, terminal child controls and single-line save dialogs.
- Review [model research](airgap/research/README.md), [bilingual timing](airgap/tests/BILINGUAL-LATENCY.md) and [native Windows journeys](airgap/tests/NATIVE-JOURNEYS.md). Re-run the extracted package after every runtime or bundled documentation change. Treat interrupted traces as incomplete, even when individual checks print PASS.

For an internal inference question see [the optional model diagnostic](airgap/diagnostics/README.md). For a historical baseline see [the test report](airgap/TESTING.md).
