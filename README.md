# Freva services

This repository holds all definitions for Docker images to create services
that are needed to run Freva in production and development mode. Currently
those services are:

- MySQL
- MongoDB
- Apache Solr
- Redis
- PostgreSQL with pgvector and Patroni
- Keycloak Open ID Connect service via OpenLDAP federation

and, for development and CI only, one-node workload managers (see
[Dev schedulers](#dev-schedulers)):

- Slurm (`freva-dev-slurm`)
- OpenPBS (`freva-dev-pbs`)

### Building the containers images locally
Use `./local-build.sh` to build all service images locally.
Add the --check flag to run built-in healthchecks after the build.
The script supports both Docker and Podman, and will fail immediately
if any build or check fails:

```console
bash local-build.sh --check
```

## Build-time patches

Upstream fixes we need before they are released are kept as unified diffs in
`<SERVICE>/patches/`. Every `*.patch` / `*.diff` file in that directory is
applied to the installed Python packages while the image is built, by
`docker-scripts/apply-patches.sh`. The mechanism is generic: any service
directory may carry a `patches/` folder, and services without one are
unaffected.

### Writing a patch

Produce the diff against the package tree as it is laid out in the *install
location*, for python packages this is usually `site-packages`,
so that `patch -p1` finds the file:

```console
diff -u a/mlflow/store/tracking/sqlalchemy_workspace_store.py \
        b/mlflow/store/tracking/sqlalchemy_workspace_store.py > my-fix.patch
```

Two optional directives may be placed in the patch header. `patch` skips
everything before the first `---` line, so they can live in the patch file
itself:

```
# patch-root: PYTHON_SITE_PACKAGES   # default; or an absolute path
# patch-strip: 1                     # default; the -p level
```

A patch that is already applied is skipped. A patch that no longer applies
**fails the build** on purpose: after an MLflow bump that is the signal to
check whether the fix has landed upstream and the patch can be deleted.


## PostgreSQL

`ghcr.io/freva-org/freva-postgres` is PostgreSQL with pgvector and
[Patroni](https://patroni.readthedocs.io/) (from `pip-requirements.txt`; it
is not on conda-forge). It runs Patroni when a configuration is mounted at
`$PATRONI_CONFIG` (default `/etc/patroni/patroni.yml`), with the passwords
in `PATRONI_SUPERUSER_PASSWORD` and the other `PATRONI_*` variables, and a
plain PostgreSQL on `/data/db/pg18` otherwise (that is what the healthcheck
starts). PostgreSQL runs as user `postgres` with the ID `$POSTGRES_UID`
(default 999), created at start; the mounted data directory belongs to that
ID. The image has the `en_US.UTF-8` locale.

Version bumps of `postgresql` need review, never automerge: a new major
version cannot simply replace the old one under an existing data directory
or join a cluster of the old one (`pg_upgrade`). The updater therefore stays
on the current major version (`# update: minor`); going to the next one is a
manual change together with the upgrade of the data. `pgvector` and Patroni
follow their newest releases. All nodes of a cluster must run the same
`pgvector`, since physical replication copies the data as it is, so
deployments pin the dated tag (see below), never `:18.7` or `:latest`.
After a `pgvector` bump has been rolled out, run
`ALTER EXTENSION vector UPDATE;` in each database that uses it. The cluster
that runs this image is deployed from dkrz-deployments (`postgres-cluster/`).

## Integration tests

Besides the basic health check of `local-build.sh --check`, a service can
ship an integration test in `<service>/tests/run.sh`. CI runs it after the
image has been built, and its result is part of the required `CI result`
check. CI builds with `local-build.sh --test-tag=ci-<commit>` and passes the
test `localhost/freva-<service>:ci-<commit>`, a name that only ever refers to
that build; the published version to seed with is pulled as `:latest`. The tests start the image the way it runs in production, first the
version published today and then the new one on the same data, so they catch
broken upgrades as well as broken images.

| Service  | What is tested                                                                                     |
| -------- | -------------------------------------------------------------------------------------------------- |
| `mlflow` | PostgreSQL, Keycloak and S3 behind MLflow; schema migrations, auth, workspaces, artifacts. See [mlflow/README.md](mlflow/README.md#integration-test-ci) |
| `solr`   | cores, configs and index of the old image load in the new one; Freva's queries; schema strictness; blue/green rotation |

Run one locally after building the image, with podman or docker:

```console
bash local-build.sh --service=solr
bash solr/tests/run.sh ghcr.io/freva-org/freva-solr:latest
```

`KEEP=1` leaves the containers running for debugging, and `OLD_IMAGE=none`
skips the published image. Seeding pulls the published `:latest` image, which
replaces a local image with that tag; the test pins the new image by its ID
first, so it is not affected.

The container plumbing (engine detection, network, volumes, cleanup, logs on
failure) is shared in `tests/lib.sh`. Changing anything under `tests/`
rebuilds and tests all services.

### Solr

`solr/tests/run.sh` seeds a fresh data directory with the published image:
8 sample records in `files`, 4 in `latest`, and a leftover `files_crashed`
core like an interrupted rotation leaves behind. The new image then has to

- load both cores with the old index, and remove the leftover core on start;
- answer the queries Freva runs: case-insensitive facet values, synonyms
  (`months` finds `1mon`), facet counts, time ranges and bounding boxes;
- reject records with unknown fields (`autoCreateFields` stays off);
- accept new records;
- do a blue/green rotation: create a core from the `freva` configset, index
  into it, swap it in for `files` and unload the old one;
- keep the swapped core across a restart.

The test client uses only the Python standard library and runs in a
`python:3.12-slim` container.


## Automatic version updates

The `update-conda` workflow runs daily. For every service with newer
versions of its pinned packages it pushes a branch and opens one pull
request: `bump-<pkg>-<old>-<new>` for a single package,
`bump-<service>-<hash>` for several. The image build runs on that branch,
and its `CI result` check shows up on the PR.

Pinned packages are `name=version` lines in `<service>/requirements.txt`
(versions from conda-forge) and `name==version` lines in
`<service>/pip-requirements.txt` (versions from PyPI). A trailing comment
says how a line is updated:

```text
postgresql=18.7  # update: minor    newest 18.x, never 19
pgvector=0.8.6   # update: latest   newest release
python=3.12      # update: no       never
```

Without a comment, the first pinned line of `requirements.txt` follows
`latest` and every other line `no`. Only final releases count, no release
candidates. A comment in any other form fails the run for that service, so a
typo does not quietly stop its updates. The logic is in
`.github/workflows/.find-updates.py`; run it locally to see what it would do:

```console
python3 .github/workflows/.find-updates.py postgres
```

Software that isn't on conda-forge names the GitHub repository whose tags
are its releases (see the docstring of `.find-updates.py` for which tags
count):

```text
slurm=24.11.7  # update: latest from github:SchedMD/slurm
```

### Release notes

Every bump adds an entry to `<service>/WHATS_NEW.md` with the upstream notes
of all versions in between, newest first; the pull request shows the same
text. The file is created with the first bump. Add an entry by hand for other
changes that matter to whoever runs the image:

```markdown
## 2026-12-23: PostgreSQL runs with another user ID (major)

What to do about it.
```

dkrz-deployments reads the file: its bot shows the entries added between two
builds in the pull request that rolls out the new one. A heading that ends in
`(major)`, as the updater writes it when the first number of a version
changes, makes that pull request wait for a review. Editing the file does not
rebuild the image.

Where the notes come from is set per package under `changelog` in the
service's `config.yaml`: GitHub releases, then a changelog file, or else a
link. A pin with `from github:owner/repo` needs no entry there. If nothing is
found, the entry and the log of the run say so, and the bump goes ahead. To
try a source out:

```console
python3 .github/workflows/.changelog.py show patroni 4.1.6 5.0.0
```

`.changelog.py` is the same file as `.github/scripts/changelog.py` in
dkrz-deployments, where its tests are: change both.

### Reviewers

`config.yaml` in the top directory lists the `maintainers`, who are asked for
a review of every bump that does not merge itself. A service's own
`config.yaml` can name more people for that service:

```yaml
reviewers: [octocat]
changelog:
  nginx:
    file: https://nginx.org/en/CHANGES
```

They have to be GitHub users with access to this repository; teams do not
work. They are asked when the PR is opened, or, for a service with
`.automerge`, only if the build, a test or the merge fails. To hear of nothing
else, set *Watch → Custom* on GitHub without *Pull requests*: a requested
review is notified all the same.

The build checks both kinds of file (`.changelog.py check`) and fails if

- the top-level `config.yaml` is missing or names no maintainers;
- a directory with a `requirements.txt` has no `config.yaml`;
- a package that the bot updates has no changelog source;
- a file has an unknown key or a name that is no GitHub user name.

Editing them does not rebuild an image.

### Image tags

The first pinned package of `requirements.txt` is the image's version. Each
image built on `main` is pushed as

- `:latest`
- `:<version>`, e.g. `:18.7`
- `:<version>-<YYYYMMDDHHMM>`, e.g. `:18.7-202611192230`, the UTC time of the
  commit it was built from.

The first two move with every build, also when only other packages changed
(a `pgvector` or Patroni bump keeps `:18.7`). The dated tag never moves:
pin that one where it matters which build runs, e.g. in dkrz-deployments,
whose image updater then sees every new build. The weekly rebuild of the
`dev-*` images is dated with the time of the run, as it builds the same
commit again.

### Auto-merge

Create an empty `<service>/.automerge` file to have version bumps of that
service merged without review:

```console
touch nginx/.automerge
```

For such a service the freva bot approves the PR and labels it `automerge`.
The build workflow then tests the branch, and its last job, **Auto-merge**,
merges the PR only if `CI result` passed and the service was actually built
and tested, and only the exact commit that was tested
(`gh pr merge --match-head-commit`). The push to `main` then publishes the new
image. If anything fails, the PR stays open. Services without the file get a
normal PR for review.

Who does what:

| Step                     | Identity              | Why                                                       |
| ------------------------ | --------------------- | --------------------------------------------------------- |
| push the branch          | freva bot (app)       | pushes with `GITHUB_TOKEN` don't start the image build    |
| open the PR              | `github-actions[bot]` | the author of a PR cannot approve it                      |
| approve, label           | freva bot (app)       | marks the PR as safe to merge once tested                 |
| merge after `CI result`  | freva bot (app)       | merged as the bot, so the push to `main` triggers publish |

The merge deliberately does not use GitHub's own auto-merge
(`gh pr merge --auto`): without a required status check that merges at once,
before CI has run, which is how the untested mlflow 3.17.0 bump (#140) got in.
The Auto-merge job only merges PRs on `bump-*` branches that were opened by
the updater, so the label alone cannot get a PR merged.

The bot token is created from the `FREVA_BOT_CLIENT_ID` repository variable and
the `FREVA_BOT_PRIVATE_KEY` secret. The app needs **Contents** and **Pull
requests** read and write on this repository.

Repository settings this relies on:

- *Settings → General → Pull Requests*: **Automatically delete head branches**.
- *Settings → Actions → General → Workflow permissions*: **Allow GitHub
  Actions to create and approve pull requests**, so `github-actions[bot]` can
  open the PR.
- Recommended, as a second line of defence for manual merges too: a branch
  protection rule or ruleset for `main` that requires the status check
  **`CI result`**. Don't enable *Require branches to be up to date*: the bot
  does not rebase its branches, so PRs would wait for a manual update.

The image build only runs on pushes, not on `pull_request` events, so pull
requests from forks are not built automatically.


## Dev schedulers

`ghcr.io/freva-org/freva-dev-slurm` and `ghcr.io/freva-org/freva-dev-pbs`
are one-node clusters in one container each, for testing software that
submits jobs (jobgate, reflow). They are **not for production**: every
container shares one munge key, nothing is confined by cgroups, and the
images are amd64 only.

| Image | Built from | Inside |
| --- | --- | --- |
| `freva-dev-slurm` | SchedMD's release tarball, as RPMs (`rpmbuild -ta`) on Rocky 9 | slurmctld, slurmd, slurmdbd with MariaDB, munge |
| `freva-dev-pbs` | the OpenPBS release tag, `configure && make install` on Rocky 9 | server with its PostgreSQL, scheduler, comm, MoM |

Both have the users `jane` (1001) and `joe` (1002) in the group `hpc`
(2000), the default queue or partition, and accounting or job history so
that finished jobs can be looked up. They start the cluster, then run the
command, by default `sleep infinity`; `/run/dev-cluster/ready` exists once
the node takes jobs (the image's `HEALTHCHECK` waits for it). `healthchecks`
submits a job as jane and waits for it to finish, which is what
`local-build.sh --check` runs.

To build on them, e.g. for a project's own service user:

- Add users to the group `hpc`: the Slurm image gives every member an
  association in the account `hpc` at start, without one Slurm refuses
  their jobs.
- Put scripts into `/etc/dev-cluster/init.d/`: they run as root once the
  node is up and before it reports ready (e.g. to create a shared output
  folder in a mounted volume).

Run one, as root in the container, under docker or rootless podman:

```console
docker run -d --name slurm ghcr.io/freva-org/freva-dev-slurm:latest
docker exec slurm healthchecks
```

**Updates**, all merged without review (both services have `.automerge`;
these are dev images):

- The Slurm or OpenPBS version follows the newest release, major versions
  included (`# update: latest from github:...`). The bump is built and the
  job test run before it merges; a release that breaks the image leaves its
  PR open.
- Every Monday the images are rebuilt from `main` with the base image's
  updates, under a new dated tag.
- Projects should pin the dated tag and let Renovate (or Dependabot) bump
  it.

## Production Usage
> [!CAUTION]
> A manual setup of the service will most likely fail. You should set up this
> service via the [freva-deployment](https://freva-deployment.readthedocs.io/en/latest/)
> routine.

## Development Usage
Development environments should submodule this repository. See the
[freva-nextgen](https://github.com/freva-org/freva-nextgen) as an example.

## Keycloak
For development purpupose [Keycloak](https://www.keycloak.org) is pre configured
as an identity provider.
The keycloak configuration defines a *freva* realm. The realm defines a
``client_id=freva``. This freva realm has also
and openLDAP server configured. The openLDAP server configuration defines a
couple of dummy users:

- uid: johndoe, password: johndoe123, mail: john@example.com
- uid: janedoe, password: janedoe123, mail: jane@example.com
- uid: alicebrown, password: alicebrown123, mail: alice@example.com
- uid: bobsmith, password: bobsmith123, mail: bob@example.com
- uid: lisajones, password: lisajones123, mail: lisa@example.com
- uid: bobsmith, password: bobsmith123, mail: bob@existing.com

### Versions in production
`keycloak/images/requirements.txt` pins the Keycloak, PostgreSQL and Caddy
versions of `freva-keycloak.cloud.dkrz.de`. The daily updater opens a PR when
there are newer ones, and `keycloak/tests/run.sh` tests the upgrade with the
*freva* realm: it starts the versions of `main`, then the new ones on the same
database, and logs in through the API and the login page. It does not test the
login theme of production.

These PRs are never merged automatically. Merging one releases it: the next run
of `update-keycloak` on the host installs these versions. Major versions need
manual steps on the host, which `update-keycloak` refuses to do by itself.

### Backup of data
If you need a simple backup functionality, you can add the `daily_backup.sh`
script in the same manner.

Setting up the volumes as outlined above will instruct the containers to
automatically creating new MariaDB tables (if not existing) and Solr cores
(if not existing).


If you added the `daily_backup.sh` files via a volume to the container you can
setup simple crontab to create backups on the *host* machine running
the container. A simple crontab example could like like this.

```
# m    h    dom   mon    dow      command
0      5    *     *      *        docker exec container-name bash -c /usr/local/bin/daily_backup
```
