# Developer guide

## Architecture

The migration separates source adapters, canonical data types, migration
services, and access-mapping strategies:

| Area | Files | Responsibility |
| --- | --- | --- |
| Source adapters | `fg_migration/adapters/source_gitlab.py`, `source_github.py` | Read source users, organizations, repositories, memberships, keys, avatars, and linked uploads. API pagination and source-specific behavior live in these adapters. |
| Source contract and factory | `fg_migration/core/migration_source_type.py`, `migration_source.py` | Define the `MigrationSource` interface and select/build a source adapter from configuration. |
| Destination adapter | `fg_migration/adapters/destination_forgejo.py` | Wrap Forgejo API operations and translate between canonical and Forgejo objects. |
| Canonical types and configuration | `fg_migration/core/canonical_types.py`, `config_types.py` | Represent source data independently of source API objects and parse `.migrate.ini`. |
| Migration services | `fg_migration/services/migrator.py`, `attachment_migrator.py` | Orchestrate users, organizations, repositories, access, and optional linked attachments. |
| Maintenance services | `fg_migration/services/fg_purger.py`, `push_mirror_creator.py` | Delete Forgejo data or manage GitLab/Forgejo push mirrors. Push-mirror behavior is not covered by the unit suite. |
| Access strategies | `fg_migration/strategies/` | Map source memberships to Forgejo teams or direct collaborators. |
| Utilities | `fg_migration/adapters/forgejo_types.py`, `gitlab_types.py`, `fg_migration/core/checkpoint.py`, `json_cache.py`, `fg_migration/utils/` | Shared API pagination, configuration helpers, caching, checkpoints, and logging. |

Both source adapters implement `MigrationSource`. Its methods return canonical
data; each adapter handles the source API details, including pagination.
`SourceFactory` currently supports `gitlab` and `github`. Forgejo is the
destination implemented by `Migrator`.

The supported `migrate.access_mapping_strategy` values are:

* `access_level` — map source access levels to Forgejo teams and permissions.
* `strict_access_level` — use configured mappings without fuzzy role fallback.
* `no_teams` — assign repository access directly to users, except for the
  required organization owner team.
* `preserve_existing_teams` — leave existing teams untouched and create
  migration-specific teams on name conflicts.
* `flatten_source_team_hierarchy` — encode source hierarchy in Forgejo team
  names.

## Tests and development tools

The test suite uses `unittest` and mocks external API calls:

```powershell
python -m unittest discover -s tests -v
```

Install optional tools with `python -m pip install -r requirements-dev.txt`.
To produce branch coverage, run the commands in the main README; the HTML report
is written to `htmlcov/index.html`. Pylint can be run with the command shown
there as well.

## Adding a source adapter

1. Add a source adapter under `fg_migration/adapters/` that subclasses
   `MigrationSource` from `fg_migration/core/migration_source_type.py`.
2. Implement the interface methods, including the source migration service name,
   role mapping, user/repository/organization listings, pagination, and optional
   avatar/upload downloads. Return canonical types rather than source SDK
   objects.
3. Add source-specific configuration to `fg_migration/core/config_types.py` and
   create/configure the source API client as needed.
4. Add a source type and builder to `SourceFactory` in
   `fg_migration/core/migration_source.py`.
5. Add focused tests for conversion, pagination, access mapping, and failures;
   update the main README with any user-facing configuration or limitations.

Runtime dependencies are listed in `requirements.txt`. Development dependencies
are listed separately in `requirements-dev.txt`, which includes the runtime
requirements plus Coverage.py and Pylint.
