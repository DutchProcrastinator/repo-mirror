# Handoff

Status: on GitHub (public, `main`) and running daily. First real run on 2027-01-01 mirrored all public repositories to GitLab.

The GitLab token expires; a reminder is scheduled for 2027-12-15.

## CI
- 2027-01-01: Python tests run on every push and pull request (`.github/workflows/test.yml`, shared workflow).
- 2027-01-01: added failure tests (rejected push, nothing private in the output, skipped and empty repositories, failed sign-in); 8 tests.
