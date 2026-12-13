# Changelog

## v0.2.0

- Preview and run project experiments with `evokit evolve`. Discover
  pytest cases, single-input Python functions and JSON prediction scripts.
  Score exact outputs and retrieval Hit@K. Check proposed cases against
  independently supplied answers before use. Calibrate separately, retain
  the existing base on ties or failed confirmation, and export accepted files.
- Add `evokit demo` for offline use, a labelled retrieval example and
  `scripts/setup_plugin.py` for matching source installs in Codex and DSH.
- Start an ordinary task in Codex or DSH with the bundled `evokit` skill
  and the MCP chat profile. Continue after reconnecting, retrieve staged
  files and request a human decision in clients supporting MCP forms.
  The native DSH plugin still selects the improver profile for a bound
  scenario. Use `EVOKIT_MCP_PROFILE=improver` for unbound scenario tools.
- Coordinate automatic jobs with `Meta.for_goal` or `evokit auto`. Keep
  `AutoRun` available. Report the experiment phase and evidence level.
  Split three or more checks into diagnosis, selection and confirmation.
  Compare revisions on one or two shared checks without claiming hidden
  confirmation. Route unscored work to human review.
- Support the full 1 MiB task file map during revision experiments.
  The scenario tool `version_files` retains its 512 KiB response limit.
- Add the local `evokit studio` interface for goals, attachments, progress,
  inspection, downloads and review.
- Connect TaskRun and META through opt-in task families. Compare strategies
  with `evokit learn` or train after delivery with `--learn`. Later workers
  receive only the active advice for their family.
- Add host-mediated tools with bounded actions, durable receipts and a
  strict mode that requires isolated command clients.
- Add `evokit run` to turn a goal and explicit inputs into a deliverable plan,
  stage text files and request human, programmatic or independent model review.
  Failed checks allow bounded revisions. Interrupted calls require reconciliation.
- Connect Python callables, Codex, Claude, compatible Chat Completions services
  and JSON commands. Schedule both roles automatically on scored campaigns or
  hand off to a bound MCP client with `EVOKIT_CONFIG`.
- Add Bubblewrap and Docker execution for commands, checks and opt-in command
  scenarios. Expose `version_files` for bounded editable snapshot reads.
- Add a Python META state machine for fresh epochs. It records progress, controls
  experiments, applies spending and stopping rules, and confirms the selected
  candidate before changing the base. Existing manual workflows remain available.
- Expose `meta_status` and `meta_submit` to improvers. Reserve `meta_start`,
  `meta_resume`, `meta_review` and `meta_final` for the operator in both CLI and MCP.
- Add `Harness` and `Step` for host-defined workflows with durable checkpoints,
  named inputs and stale reply rejection. Demonstrate a replaceable worker in
  [the offline managed example](examples/managed_meta.py).

## v0.1.11

- Set only a lower bound for DSH: the bundle's `engines.dsh` is now `>=0.2.2-rc.1`, without the
  `<0.3.0-0` cap, so later DSH releases, 0.3 and beyond included, can install it without a new
  evokit release. Releases after 0.2.2-rc.4 are accepted but not verified.
- Add a standard `mcpServers` block to the README for MCP clients other than DSH
  (`uvx dsh-evokit mcp`), so directories that read the README can import the server.

## v0.1.10

- Give the DSH bundle a resolvable package entry, `index.cjs`, declared as `main` in both the bundle
  and the repository-root manifest and shipped in the npm tarball. The bundle stays configuration-only:
  no patch row references the module, so DSH behavior is unchanged.
- Skip version 0.1.9 so every channel shares one version number.

## v0.1.8

- Rewrite every MCP tool definition for agents: each description says what the
  tool does, when to use it and which sibling to use instead, its side effects
  and what it returns. Every parameter now has a description, and defaults are
  declared in the schemas. Tool behavior, names and accepted inputs are unchanged.
- Declare MCP tool annotations (`readOnlyHint`, `destructiveHint`,
  `idempotentHint`, `openWorldHint`); a test checks them against each tool's real
  effect on the workspace. The MCP server also publishes short instructions.
- Descriptions no longer start with a `[group]` tag; `evokit tools` still
  reports the group.
- Releases are automated: a `v*` tag publishes to PyPI, to npm through Trusted
  Publishing, to a GitHub Release with the changelog section, and to the official
  MCP Registry, then points the DSH plugin index on GitHub Pages at the new npm
  version after validating it with DSH's format-1 validator. Add `server.json`
  for the registry, kept at the package version.

## v0.1.7

- Accept every DSH 0.2.x from 0.2.2-rc.1: the bundle's `engines.dsh` range is
  now `>=0.2.2-rc.1 <0.3.0-0` instead of the exact `0.2.2-rc.1`. DSH matches
  ranges with prereleases included, so `<0.3.0-0` keeps 0.3.0 prereleases out.
  Install, listing, configuration dump and MCP tool and skill registration were checked on DSH
  0.2.2-rc.1 and 0.2.2-rc.4; the 0.1.6 bundle is refused on 0.2.2-rc.4.
- `EVOKIT_MCP_COMMAND`, `EVOKIT_WORKSPACE` and `EVOKIT_SKILL_ROOT` are optional and default
  to `evokit` on PATH, the directory where DSH starts and the bundle's own `skills` folder.
- The tool inspector overlay also checks that the `onboard`, `evolve` and
  `meta` skills are registered, and falls back to `evokit` on PATH.
- Lead both READMEs with what evokit does, how adoption is gated, the
  documented BFCL pilot result and the shortest install path. Add the MCP
  Registry ownership marker to the PyPI description.
- Add a `dsh-evokit` console command, identical to `evokit`, so `uvx dsh-evokit mcp`
  starts the MCP server.
- Add a root `package.json` declaring the same DSH bundle, so plugin catalogs and
  Git installs detect it; npm packages are still published from `integrations/dsh`.

## v0.1.6

- List the author as quei. Documentation and package metadata are English only.

- Ship the optional accounting relay in the Python wheel. Separate JSON
  byte admission from token context and conservatively reserve against both.
- Configure native DSH improver context at 524288 tokens with bounded 32768-token
  output; expose validated client-limit construction for other host profiles.
- Add periodic publication and bounded final publication retry, including real
  Windows deny-delete recovery without re-executing evaluations.
- Add operator-only circuit reset prerequisites and archived reset evidence;
  preserve reservations, settled cost and circuit thresholds.
- Add exactly-once prior-attempt cost/model/wall-time restoration. Missing wall
  time is explicitly a lower bound, never presented as complete latency.
- Add domain-validated completed-response caching with explicit stop metadata,
  revalidation of legacy records, and quarantined rejected/unvalidated replies.
  Transport remains responsible for settlement before content validation.

## v0.1.5

- Add generic paired-defined secondary comparisons, explicit both-undefined
  applicability, count guards, and complete-repeat quality noise estimates.
- Anchor configurable primary noise multipliers and optional observed-net floors;
  scale the reference for pooled repeat means. Gates over the mean of R>1 repeats
  now use threshold/sqrt(R), which is more permissive than v0.1.4. Single-repeat
  gates are unchanged; majority aggregation keeps the single-repeat threshold.
- Preserve reviewed v0.1.2/v0.1.3 default-noise epochs without rewriting their
  stored anchors. Repeat quality guards aggregate task means in task units.

## v0.1.4

- Select `deepseek-v4.1-flash` for proposals through a dedicated improver route,
  require served build `deepseek-v4-1-flash-261017`, and enable high thinking with
  a 32,768-token output budget. Preserve target and generator route settings.
  Account reasoning as a subset of output and remove DeepSeek cache controls.
- Strengthen the evolve playbook with measured detectability, full-diff literal review,
  record-cited history, predicted task flips and verified artifact load scope.
