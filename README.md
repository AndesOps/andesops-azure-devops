<p align="center">
  <img src="assets/banner.svg" alt="AndesOps for Azure DevOps: Terraform reviews in Azure Repos" width="100%">
</p>

<p align="center">
  <a href="https://github.com/AndesOps/andesops-azure-devops/actions/workflows/ci.yml"><img src="https://github.com/AndesOps/andesops-azure-devops/actions/workflows/ci.yml/badge.svg?branch=main" alt="CI status"></a>
  <img src="https://img.shields.io/badge/status-early%20version-f28c38" alt="Early version">
  <img src="https://img.shields.io/badge/engine-v0.1.0--alpha.10-134152" alt="AndesOps engine v0.1.0-alpha.10">
</p>

<p align="center">
  <a href="#quick-start">Quick start</a> ·
  <a href="#set-up">Set up</a> ·
  <a href="#parameters">Parameters</a> ·
  <a href="#security">Security</a> ·
  <a href="https://github.com/AndesOps/andesops-docs/blob/main/docs/azure-devops.md">Full guide</a>
</p>

# AndesOps for Azure DevOps

An Azure Pipelines template that reviews a Terraform plan with
[AndesOps](https://github.com/AndesOps/andesops) and writes the result as a comment in the pull
request of Azure Repos: **what changes, what depends on it and what to check**. Later runs update
the same comment.

> [!IMPORTANT]
> **Early version.** It was tested against a simulated Azure DevOps, not yet in a real
> organization, and it has no release. Try it in a test project first and
> [tell us how it went](https://github.com/AndesOps/andesops-azure-devops/issues).

## What it does

```mermaid
flowchart LR
    A[Terraform plan] --> B[AndesOps engine<br>exact version]
    B --> C[Comment in the pull request]
    B --> D[Run summary]
    B --> E{failOn or policy?}
    E -->|blocked| F[The pipeline fails]
    E -->|passed| G[The pipeline continues]
```

It needs no personal token, and it blocks nothing until you ask for it.

## Quick start

```yaml
resources:
  repositories:
    - repository: andesops
      type: github
      name: AndesOps/andesops-azure-devops
      endpoint: YOUR_GITHUB_CONNECTION
      ref: refs/heads/main

pool:
  vmImage: ubuntu-latest

steps:
  # Sign in to your cloud provider here, with read-only access.
  - bash: |
      set -euo pipefail
      terraform init -input=false
      terraform plan -input=false -out="$AGENT_TEMPDIRECTORY/tfplan"
      terraform show -json "$AGENT_TEMPDIRECTORY/tfplan" > "$AGENT_TEMPDIRECTORY/plan.json"
    displayName: Terraform plan
  - template: review.yml@andesops
    parameters:
      plan: $(Agent.TempDirectory)/plan.json
      failOn: high
```

There is no release yet. When there is one, use its tag in `ref`, so that the template does not
change without your review.

## Set up

1. Create a GitHub service connection in the project settings and use its name in `endpoint`.
   Azure Pipelines asks for one even if the repository is public.
2. In the repository security settings, allow **Contribute to pull requests** to the build
   service of the project.
3. Add the pipeline as a **build validation** policy of the main branch. Azure Repos ignores the
   `pr` section of the YAML file.

## Parameters

| Parameter | Default | Meaning |
| --- | --- | --- |
| `plan` | required | Path to the plan as JSON |
| `failOn` | `none` | Fail at or above `high` or `medium` [attention](https://github.com/AndesOps/andesops/blob/main/docs/risk-assessment.md) |
| `policy` | none | Path to a [policy file](https://github.com/AndesOps/andesops/blob/main/docs/policy.md) |
| `includeAddresses` | `false` | Show resource names |
| `comment` | `true` | Write the review as a pull request comment |
| `opentofu` | `false` | The plan was made by OpenTofu, without `-target` or `-exclude` |
| `name` | none | Separates several reviews in one pull request, such as `dev` and `prod` |

## Results

Later steps of the job can read two variables:

| Variable | Values |
| --- | --- |
| `ANDESOPS_ATTENTION` | `high`, `medium`, `low` or `none`; empty if the plan is not valid |
| `ANDESOPS_DECISION` | `advisory`, `policy_passed`, `blocked_by_policy`, `indeterminate` or `invalid` |

The review is always in the log and in the run summary. If the policy blocks the plan, the comment
is written first and the step fails afterwards.

## Security

- The analysis is offline. The template uses the network only to download the engine from
  `AndesOps/andesops` and to write the comment through the Azure DevOps API.
- The engine is pinned to an exact commit, and Git checks its content against it.
- The job token is used only for the comment. No personal token is needed.
- Resource names are hidden by default, and attribute values are never shown. Names cannot run
  agent commands through the log.
- Keep the plan outside the repository folder, and do not publish it as an artifact.
- Terraform runs code from the pull request, such as providers and external data sources. Give
  the job read-only cloud access.
- A policy file read from the pull request can be weakened by its author. See
  [how to protect it](https://github.com/AndesOps/andesops/blob/main/docs/policy.md#protect-the-policy).

## Requirements

It needs a Linux agent with Git and access to github.com. Self-hosted agents also need Python
3.12 in their tool cache, and every agent needs Terraform for your plan. Azure DevOps Server was not tested.

## Development

`review.yml` is generated: edit `scripts/review.py` or `scripts/template.yml` and build it.

```bash
python3 scripts/build.py
ANDESOPS_ENGINE=$(scripts/fetch_engine.sh) python3 -m unittest discover -s tests
```

## License

[Apache License 2.0](LICENSE). You can use, change and share it, also in a company. If you
share it, include the license, keep the notices and say which files you changed. It comes without
warranty.
