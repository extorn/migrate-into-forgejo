# GitLab and GitHub migration to Forgejo

This tool migrates users, organizations, repositories, and repository access from
GitLab or GitHub to Forgejo. GitHub.com and GitHub Enterprise Server are supported.
It uses the source APIs and [pyforgejo](https://codeberg.org/harabat/pyforgejo) to
interact with Forgejo.

GitLab and GitHub are the source systems currently supported out of the box. If
you want to migrate from another source-control system, you can write an adapter
for it; see [README-Developers.md](./README-Developers.md) for the adapter
interface and implementation steps. Adapters for other systems are not included
by default.

The migration can import source users and organizations visible to the configured
credentials, map repository access through Forgejo teams or direct collaborators,
and use Forgejo's built-in repository migration for repository content. The exact
content transferred depends on the source platform and the capabilities of the
Forgejo migration API. SSH and GPG keys and user avatars are also supported where
the source provides them. Newly created users receive a temporary password that
they must change at first login.

Access is limited to what the configured source credentials can see. For GitLab,
an administrator token is needed to enumerate all instance users; a non-admin
token limits discovery to accessible projects and groups.

See [README-Developers.md](./README-Developers.md) for the current code layout and
notes on adding a source adapter.

## Setup and usage

Run commands from the repository root, where `.migrate.ini` is stored. Create a
virtual environment and install the runtime dependencies:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
```

On macOS or Linux, activate it with `source .venv/bin/activate`. Copy the
configuration example below into `.migrate.ini`, then set the Forgejo and source
credentials and choose the source with `source=gitlab` or `source=github`.

The help commands work without `.migrate.ini`. Create the file before running a
migration or destructive maintenance command.

```powershell
python .\migrate.py --help
python .\migrate.py --all
python .\purge_forgejo.py --help
```

`purge_forgejo.py` deletes Forgejo data; review its options carefully before
running it. `create_push_mirrors.py` is a separate GitLab/Forgejo utility;
push-mirror operations are not covered by automated tests.

The migration CLI supports `--users`, `--groups`, `--projects`, `--membership`,
and `--attachments` individually, or `--all`. `--refresh-cache` ignores cached
source listings, and `--from-start` restarts checkpointed steps from the
beginning. `--notify` asks Forgejo to notify users when accounts are created.
Attachments are optional; the tool finds linked uploads in issues, pull/merge
requests, and comments, and can match supported GitHub upload and repository
asset links, including GitHub Enterprise URLs.

## Running the tests

The test suite uses Python's built-in `unittest` module, so no test framework
installation is required. Install the optional development tools (Coverage.py
and Pylint) in the active virtual environment:

```powershell
python -m pip install -r requirements-dev.txt
```

Run the unit tests:

```powershell
python -m unittest discover -s tests -v
```

Measure line and branch coverage, then open `htmlcov/index.html` for the
browsable report:

```powershell
python -m coverage run --branch --source=fg_migration,migrate,purge_forgejo -m unittest discover -s tests
python -m coverage report -m
python -m coverage html
```

Run Pylint:

```powershell
python -m pylint fg_migration tests migrate.py purge_forgejo.py create_push_mirrors.py
```

The tests mock GitLab, GitHub, and Forgejo API calls and do not require live
credentials or running servers. Run a single test module with, for example,
`python -m unittest tests.test_source_adapters -v`.

## Configuration Files

### **forgejo\_user\_roles.yaml**

This file defines the Forgejo team permission profiles used by the migration.
You can customize the roles and permissions. Organizations need Forgejo's
owner team (normally named `Owners`); the migration does not create owner teams.

### **gitlab\_forgejo\_roles\_map.yaml**

This file maps GitLab access levels to roles defined in
`forgejo_user_roles.yaml`. It is only used when GitLab is the source.

### `.migrate.ini`

Create `.migrate.ini` in the repository root before running a migration,
purge, or mirror operation.

:bulb:
`.migrate.ini` is listed in `.gitignore`.

```
###
### These are the settings controlling the migration process from
### a source system such as GitLab into Forgejo
###
### Use:
###
### 1. Default values are shown in commented out options
### 2. Any settings NOT commented out MUST be set to match your requirements
### 3. <...> is used to give a clue as to value e.g. <True|False>
### 4. Comments on the same line as a configuration option are not supported
###    e.g.
###    input -> my_setting=some_value # A comment
###    read as -> my_setting="some_value # A comment"
### 5. Where there is a default, I recommend copy and pasting that directly below, uncommenting it, then
###    altering it to suit so you always know at a glance what the default was



[forgejo]

# the yaml file where all the user roles and permissions are defined
# These roles are used for both users and teams, and eventually for a migration, you'll be able to pick how you map to them using the source access levels to forgejo roles mapping file.
#forgejo_user_roles_file_path=forgejo_user_roles.yaml
# Url where you have the sign in link on your Forgejo instance
forgejo_url = https://forgejo.example.com
### A Forgejo application token - with maximum permissions (for migration at least).
forgejo_token = <your-forgejo-token>


### if your forgejo instance requires client authentication, provide the paths to the cert and key files below.
### If forgejo_client_auth_cert is provided, client authentication is switched on
#forgejo_client_auth_cert = /path/to/forgejo_client_auth_cert.pem
#forgejo_client_auth_key = /path/to/forgejo_client_auth_key.pem
# Max records to retrieve in a single API call to Forgejo
#forgejo_api_max_page_size=50
# Seconds before a Forgejo API request times out
#forgejo_api_request_timeout=60
# Seconds before a long-running Forgejo repository migration times out
#forgejo_migrate_timeout=3600


[gitlab]

# GitLab website url
gitlab_url = https://gitlab.example.com
### GitLab API access token (required for GitLab API operations).
gitlab_token = <your-gitlab-token>
### Optional credentials for Git operations over HTTPS (for example, when cloning private repositories).
#gitlab_admin_user = <gitlab-username>
#gitlab_admin_pass = <gitlab-password-or-token>
### Which protocol should git connect to gitlab using? <ssh/https>
#gitlab_sync_connection_type = https

### If your gitlab instance requires client authentication,
### uncomment these parameters, and provide the appropriate paths
### If gitlab_client_auth_cert is provided, client authentication is switched on
#gitlab_client_auth_cert = /path/to/gitlab_client_auth_cert.pem
#gitlab_client_auth_key = /path/to/gitlab_client_auth_key.pem
# Max records to retrieve in a single API call to GitLab
#gitlab_api_max_page_size=50
# Seconds before a GitLab API request times out
#gitlab_api_request_timeout=60

[github]

# Required when source=github; use your GitHub Enterprise Server base URL if applicable.
#github_url=https://github.com
# GitHub personal access token
#github_token=<your-github-token>
# Max records to retrieve in a single API call
#github_api_max_page_size=100
# Seconds before a GitHub API request times out
#github_api_request_timeout=60

[migrate]

### Instance source
# source=gitlab or source=github
source=gitlab

### If True, Add a Forgejo team for every possible gitlab group member access level
#add_empty_teams_to_organizations=False

### If True, Add all Forgejo organisation teams to the repository owned by their organization, not just those with current users
#add_empty_teams_to_repositories=False

### When an access-level team name already exists:
### False: rename it so the migration team can use its name.
### True: reuse it; its existing members may gain access to migrated repositories.
### preserve_existing_teams never renames existing teams; it uses names such as _migrated.
### use_existing_teams=False

### When creating collaborators, are teams permitted to utilise the Forgejo nearest neighbor permission?
#allow_fuzzy_teams=False

### When creating collaborators, are users permitted to utilise the Forgejo nearest neighbor permission?
#allow_fuzzy_users=False

### If True, allow the closest lower permission defined Forgejo team to be used in lieu (lower have precedence over higher)
#allow_fuzzy_auth_downgrade=False

### If True, allow the closest higher permission defined Forgejo team to be used in lieu (lower have precedence over higher)
#allow_fuzzy_auth_upgrade=False

### Define how the Organizations, Teams and Users are created (see comments in strategies files for examples)
# Pick one of: access_level, strict_access_level, no_teams,
# preserve_existing_teams, flatten_source_team_hierarchy
#
# If you encounter a bug in a strategy, please let me know so it can be fixed for other people (ideally, send me a fix ;-) ).
#
# Note: I recommend that you create a user just for the migration process if using strategy: preserve_existing_teams
#access_mapping_strategy=access_level

### If True, update avatars for users that already exist in Forgejo
#update_existing_user_avatars=False

### If True, reset existing Forgejo avatars when the source user has no usable avatar
#reset_missing_user_avatars=False

### Cache source listings for this many hours; use --refresh-cache to bypass it
#source_cache_hours=24

### Resume interrupted users, organizations, and repository steps automatically
#enable_checkpoints=True

[migrate.gitlab]

### If True, matching GitLab system users are skipped with a warning.
#ignore_gitlab_system_users=False

### Exact usernames to skip when ignore_gitlab_system_users=True.
#gitlab_system_users="GitLab-Admin-Bot,ghost,support-bot,alert-bot,GitLabDuo"
```

Source listings and individual repositories, organizations, and users are cached
under `.cache/` for the configured number of hours. Use `--refresh-cache` to
ignore those entries. Cache files are versioned, and configured credentials are
not stored in them.

Checkpoints can resume user, organization, and repository steps after an
interruption. `--from-start` restarts checkpointed steps from the beginning.

GitHub API requests retry timeouts and server errors and observe GitHub rate
limit retry information when provided. GitLab user email and avatar visibility
depends on token permissions; unavailable uploads and sign-in pages are not
treated as valid downloads.

### Credits and fork information

This project is based on [GEANT/gitlab-to-forgejo](https://github.com/GEANT/gitlab-to-forgejo).
It supports GitLab and GitHub source adapters, configurable access-mapping
strategies, source caching and checkpoints, and optional linked-attachment
migration. Repository content is transferred through Forgejo's built-in
migration service rather than custom issue, label, and milestone import code.

Thanks to [Elowarp](https://github.com/Elowarp), with help from
[Hugo Martel](https://github.com/HugoMartel), for the fixes associated with
[PR #2](https://github.com/extorn/migrate-into-forgejo/pull/2) to
[extorn/migrate-into-forgejo](https://github.com/extorn/migrate-into-forgejo),
which were carried forward into this project.

Selected bug fixes and reliability improvements were also backported from
[nekromoff/forgejo-importer](https://github.com/nekromoff/forgejo-importer) and
adapted to this project's existing architecture; its broader architectural
rewrite was not adopted.
