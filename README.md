# release-notes-agent

At the end of each sprint, this turns the sprint's Jira tickets into two things:

1. **Release notes that stakeholders can read.** Each change gets one plain-English sentence, grouped into *What's new*, *Fixes* and *Platform and security*. Internal tickets such as refactors, tests and docs are left out.
2. **A release check list.** It flags tickets that need attention before go-live: database migrations, config changes, version upgrades, security changes, tickets with no linked pull request, and tickets that aren't actually done.

It publishes the notes to a Confluence page, creating the page or updating it if it exists, and can close the finished tickets in Jira.

Most teams write release notes by hand, by copying ticket titles that only engineers understand. Release risks like "this one needs a cache flush" sit in ticket descriptions until someone remembers them on release night.

## How it works

```
Jira (JQL) ──► tickets + linked PRs ──► rules: category + known risks ──► model: plain-English summary
                                                                             + extra risks from descriptions
                                                                                        │
                                       validated JSON; invalid output falls back to rules
                                                                                        ▼
                                            Markdown (Teams / email)  ·  Confluence page  ·  close tickets
```

- **Rules first, then the model.** Rules decide the category and the known risks. They are cheap, predictable and easy to audit. The model does what rules can't: it rewrites "Add ctaLink dialog field to hero" as "Visitors can start a quote straight from the banner". It also spots risks written in free text, such as "flush dispatcher cache after deploy".
- **Model output is checked.** The response must match a schema. If it doesn't, the release still gets rule-based notes, and the footer says the model output was rejected.
- **Internal tickets never go to the model.** This keeps cost down, and keeps tickets out of the model that stakeholders don't need.
- **Dry run by default.** Nothing is written to Confluence or Jira without `--publish` or `--close-tickets`.
- **Choose a model or none.** `--model none` (rules only), `anthropic` or `bedrock`.

## Run it

```bash
pip install -e ".[dev,anthropic,bedrock]"

# Sample sprint, rules only, no credentials needed
release-notes --file sample/sprint-42.json --release "Sprint 42"

# With a model
ANTHROPIC_API_KEY=... release-notes --file sample/sprint-42.json --release "Sprint 42" --model anthropic

# Real Jira + Confluence
export JIRA_URL=https://your-site.atlassian.net ATLASSIAN_EMAIL=you@example.com ATLASSIAN_API_TOKEN=...
release-notes --jql 'project = WEB AND sprint in openSprints()' --release "Sprint 42" \
              --model bedrock --publish --space WEB --close-tickets
```

The output on the sample sprint is in [`sample/sprint-42-notes.md`](sample/sprint-42-notes.md).

## Run it from a pipeline

Add a stage at the end of the release pipeline (Azure DevOps or GitHub Actions) that runs the `--jql ... --publish` command, with the Atlassian token stored as a secret variable. The release notes page is then updated every time a release goes out.

## Tests

`pytest` covers classification, risk rules, the model step with a fake model (good output and bad output), markdown and Confluence rendering (including HTML escaping), Jira pagination and linked PRs, Confluence create-or-update versioning, and the dry-run CLI. The tests need no Jira, Confluence or model access.
