# lookfirst 0.3.1

GuardDog now finishes on big projects, and releases can be verified. Update with `uv tool upgrade lookfirst`.

lookfirst lowers risk; it doesn't guarantee safety.

## GuardDog on big projects

- **GuardDog used to run out of time on many well-known repos.** On angular, pytorch, react, svelte, prettier, django and transformers, it stopped at its 20-second limit, so their reports had no code-pattern check.
- **Now it gets only the files its rules read**: Python, JavaScript and TypeScript, Go, Ruby, Rust and shell files, plus `package.json` and `setup.py`. Before, it also walked past every image, translation and C++ file, once for each of its 54 rules. That was most of its time: django's code took 29 seconds inside the whole folder and 5 on its own. The files are linked, not copied, and symbolic links are never followed.
- **Up to three GuardDog runs at once,** one for every two processor cores, with at most 1,000 files each.
- **When a project has more code files than that, GuardDog reads the most important first:** install files, then the project's own code, shallowest first. Tests, examples, docs and dependency folders come last. The report says how many files it read, for example "read 3,000 of 7,357 code files", under what wasn't checked.
- **If one of the runs doesn't finish,** the others' results still count, and the report says GuardDog didn't finish part of the code.
- GuardDog's results never change the verdict. The seven repos above now get its usual note, such as "GuardDog found 5 code patterns that malware also uses".

## Releases you can verify

- **Every file of this release carries signed records of how it was built.** PyPI keeps attestations for the wheel and the source archive, and GitHub keeps a build attestation for each. Both say the files were built by this repo's release workflow from the tagged commit. lookfirst looks for the same records when it checks other people's packages.
- **The GitHub release has the same two files attached** as PyPI, so you can download either and compare. To check a file:

  ```bash
  gh attestation verify lookfirst-0.3.1-py3-none-any.whl --repo lookfirst-dev/lookfirst
  ```

## README

- **"What it doesn't check" now says that very big projects are only partly read:** repos too big to download whole, and GuardDog on projects with thousands of code files.
- **"Official sources" says how to check a release's files** with `gh attestation verify`.

## Measured

- **The seven repos where GuardDog ran out of time:** each now gets GuardDog's results. It read 3,000 code files of each, out of 3,057 for django up to 7,357 for angular. Each check was also faster, in runs on the same day (one run each; times vary by several seconds with the network):

  | Repo | 0.3.0 | 0.3.1 |
  |---|---|---|
  | react | 22 s | 18 s |
  | svelte | 26 s | 16 s |
  | angular | 30 s | 24 s |
  | prettier | 23 s | 20 s |
  | django | 27 s | 20 s |
  | transformers | 27 s | 21 s |
  | pytorch | 36 s | 32 s |

- **The 40 well-known repos in `scripts/benchmark.py`:** no verdict changed (38 Looks OK, 2 Caution), and the median check took 11.5 seconds, against 11.1 for 0.3.0 the same day. Other repos' times moved up and down with the network: bun took 33 to 69 seconds over six runs of either version, almost all of it downloading.
- **What's left on the slowest checks** is downloading the repo and the identity check, which searches GitHub for same-named repos and compares names with the popular-projects list.

## Install

```bash
uv tool install lookfirst
```

For Claude Code: `/plugin marketplace add lookfirst-dev/lookfirst`, then `/plugin install lookfirst@lookfirst`.
