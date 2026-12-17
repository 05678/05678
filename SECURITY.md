# Security Policy

## Reporting a problem

**Please do not report security problems in public issues or pull requests.** Open this repository's
**Security** tab and click **Report a vulnerability**; only you and the owner can see the report.

That includes anything on this profile that should not be public, for example the name or a detail of a private
project in a chart.

## How the charts are made

A daily GitHub Actions job reads the account's and its organizations' repositories through a GitHub App with
read-only access (contents and metadata), using short-lived tokens that are revoked when the job ends. It may push
only to the `stats` branch. Private repositories are counted, never named; the job refuses to publish any chart
that contains a private name.

## Supported versions

Only the latest commit on `main` is supported.
