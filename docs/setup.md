# Setting up the daily update

The `Stats` workflow (`.github/workflows/stats.yml`) reads the account's and the organizations' repositories
through a small GitHub App with **read-only** access. The App has no webhook and no code of its own: the workflow
uses its key to get short-lived tokens (one per owner) that are revoked when the job ends.

## 1. Create the App

Open <https://github.com/settings/apps/new> and fill in:

| Field | Value |
|---|---|
| GitHub App name | any free name, e.g. `05678-profile-stats` |
| Homepage URL | `https://github.com/05678/05678` |
| Webhook → Active | **unticked** |
| Repository permissions → Contents | **Read-only** |
| Repository permissions → Metadata | Read-only (set automatically) |
| Every other permission | No access |
| Where can this GitHub App be installed? | **Any account** (needed to install it on the organizations) |

"Any account" only lets others *install* the App on their own repositories, which would give the key holder (you)
read access to them; nobody else can use it. Click **Create GitHub App**.

## 2. Note the Client ID and generate a key

On the App's page, copy the **Client ID**. Under **Private keys**, click **Generate a private key**; a `.pem` file
downloads.

## 3. Install it four times

In the App's settings, open **Install App** and install it on each owner, choosing **All repositories**:

- `05678` (your account)
- `blockstormhu`
- `akenyer`
- `stormsolutionshu`

## 4. Give the workflow the Client ID and the key

In a terminal (replace the two placeholders):

```sh
gh secret set STATS_APP_PRIVATE_KEY -R 05678/05678 --env stats < ~/Downloads/<app-name>.<date>.private-key.pem
shred -u ~/Downloads/<app-name>.<date>.private-key.pem   # or move it into a password manager
gh variable set STATS_APP_CLIENT_ID -R 05678/05678 --body "<Client ID>"
```

The key goes into the `stats` environment, which only the `main` branch may use. The Client ID is not secret; it
is a repository variable because the workflow skips the job while it is unset. Set it last, once the key is in.

`PRIVATE_TERMS` (extra words the charts must never contain, one per line) is already set in the same
environment. To change it, write the full list to a file outside the repository and run
`gh secret set PRIVATE_TERMS -R 05678/05678 --env stats < that-file`; it replaces the old list.

## 5. Run it once

```sh
gh workflow run stats.yml -R 05678/05678
gh run watch -R 05678/05678 "$(gh run list -R 05678/05678 -w Stats -L 1 --json databaseId -q '.[0].databaseId')"
```

After that it runs every day at 04:23 UTC. If a run fails (an expired installation, a revoked key, or the
privacy check refusing a chart), GitHub emails you and the last published charts stay up.

## Rotating or revoking

- New key: generate one on the App's page, run the `gh secret set` line again, then delete the old key there.
- Stop everything: uninstall the App from the four owners (or delete it); the workflow then fails harmlessly.
