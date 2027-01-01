# repo-mirror

A GitHub Actions workflow that mirrors all your public, non-fork GitHub repositories to GitLab, so there is another place to get them.

- Runs daily and on demand.
- One repository covers all of them; new repositories are picked up automatically.
- Branches and tags are copied, including deletions and rewritten history.
- Missing repositories are created on the other side, as public.

## Setup

1. Put this code in a repository under your own GitHub account.
2. Create a GitLab account and a token:

   | Provider | Where | Token permissions | Secret name |
   | --- | --- | --- | --- |
   | GitLab | Preferences → Access tokens | `api` | `GITLAB_TOKEN` |

3. Store the token as a secret. The command asks for the value:

   ```bash
   gh secret set GITLAB_TOKEN
   ```

4. Start the first run:

   ```bash
   gh workflow run mirror.yml
   ```

To leave repositories out, set the Actions variable `MIRROR_SKIP` to a space-separated list of names:

```bash
gh variable set MIRROR_SKIP --body "name-one name-two"
```

## Good to know

- The mirrors are one-way. Commits pushed directly to a mirror are overwritten.
- An existing repository with the same name is left alone unless its description starts with `Mirror of https://github.com/...`. Keep that line if you edit a description.
- Private repositories and forks are never mirrored.
- Issues, pull requests, releases, wikis and Git LFS files are not copied.
- Deleting or renaming a repository on GitHub leaves the old mirror in place.
- History is copied as it is, including commit author names and email addresses.
- Tokens expire. A failed run is reported by GitHub, so renew the token and update the secret.

## Tests

```bash
python3 -m unittest discover -s tests
```

## License

GPL-3.0
