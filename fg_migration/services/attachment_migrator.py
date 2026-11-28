"""Migrate source-uploaded files linked in Forgejo issues and comments."""
import hashlib
import io
import re
import zipfile
from dataclasses import dataclass
from urllib.parse import unquote

from pyforgejo.core.api_error import ApiError
from requests import RequestException

from fg_migration.core.checkpoint import Checkpoint
from fg_migration.core.canonical_types import CanonicalRepo
from fg_migration.core.json_cache import JsonCache
from fg_migration.adapters.forgejo_types import ApiPaginator, IterativeFetchError
from fg_migration.utils import fg_print


SKIPPED = object()


@dataclass
class AttachmentItem:
    kind: str
    forgejo_id: int
    label: str
    body: str
    updated_at: object
    existing_assets: dict


class AttachmentMigrator:
    def __init__(
        self,
        migration_source,
        migration_dest,
        done_cache: JsonCache | None = None,
        checkpoint_cache: JsonCache | None = None,
        from_start: bool = False,
    ):
        self.migration_source = migration_source
        self.migration_dest = migration_dest
        self.fg_api = migration_dest.fg_api
        self.done_cache = done_cache
        self.link_pattern = migration_source.upload_link_pattern()
        self.checkpoint = Checkpoint(
            checkpoint_cache, "attachments", from_start
        )

    def migrate_attachments(self) -> None:
        repos = self.migration_source.list_repositories()
        resume = self.checkpoint.resume_index(
            [str(repo.source_id) for repo in repos]
        )
        for index, repo in enumerate(repos, start=1):
            if index - 1 < resume:
                continue
            self.checkpoint.mark(
                str(repo.source_id),
                f"{repo.owner_name}/{repo.name}",
            )
            done_key = f"attachments_done/{repo.source_id}"
            if (
                self.done_cache is not None
                and not self.checkpoint.from_start
                and self.done_cache.get(done_key) is not None
            ):
                continue
            if self._migrate_repo(repo):
                if self.done_cache is not None:
                    self.done_cache.put(done_key, True)
        self.checkpoint.finish()

    def _migrate_repo(self, repo: CanonicalRepo) -> bool:
        owner = self.migration_dest.resolve_forgejo_repo_owner(
            source_repo=repo
        )
        if owner is None:
            return False
        repo_name = repo.get_safe_username()
        try:
            forgejo_repo = self.fg_api.repository.repo_get(
                owner=owner.username,
                repo=repo_name,
            )
        except (ApiError, RequestException):
            return False

        try:
            items = list(self._iter_items(owner.username, repo_name))
        except IterativeFetchError:
            return False

        if not items:
            return True

        was_archived = bool(getattr(forgejo_repo, "archived", False))
        if was_archived:
            try:
                self.fg_api.repository.repo_edit(
                    owner=owner.username,
                    repo=repo_name,
                    archived=False,
                )
            except (ApiError, RequestException):
                return False

        try:
            all_ok = True
            for item in items:
                all_ok = self._migrate_item(
                    repo, owner.username, repo_name, item
                ) and all_ok
            return all_ok
        except IterativeFetchError:
            return False
        finally:
            if was_archived:
                try:
                    self.fg_api.repository.repo_edit(
                        owner=owner.username,
                        repo=repo_name,
                        archived=True,
                    )
                except (ApiError, RequestException):
                    fg_print.error(
                        f"Failed to re-archive {owner.username}/{repo_name}"
                    )

    def _iter_items(self, owner: str, repo_name: str):
        paginator = ApiPaginator(
            fg_api=self.fg_api,
            items_type="Issues",
            retrieval_detail=f" for {repo_name}",
        )
        for issue_type in ("issues", "pulls"):
            for issue in paginator.iterate(
                fetch_page_from_api=lambda fg_api, page, limit,
                issue_type=issue_type:
                    fg_api.issue.list_issues(
                        owner=owner,
                        repo=repo_name,
                        state="all",
                        type=issue_type,
                        page=page,
                        limit=limit,
                    )
            ):
                body = getattr(issue, "body", None)
                if body and self.link_pattern.search(body):
                    yield AttachmentItem(
                        kind="issue",
                        forgejo_id=issue.number,
                        label=f"{issue_type.rstrip('s')} #{issue.number}",
                        body=body,
                        updated_at=getattr(issue, "updated_at", None),
                        existing_assets=self._asset_urls(
                            getattr(issue, "assets", [])
                        ),
                    )

        comments = ApiPaginator(
            fg_api=self.fg_api,
            items_type="Comments",
            retrieval_detail=f" for {repo_name}",
        )
        for comment in comments.iterate(
            fetch_page_from_api=lambda fg_api, page, limit:
                fg_api.issue.get_repo_comments(
                    owner=owner,
                    repo=repo_name,
                    page=page,
                    limit=limit,
                )
        ):
            body = getattr(comment, "body", None)
            if body and self.link_pattern.search(body):
                issue_url = getattr(comment, "issue_url", "") or ""
                issue_number = issue_url.rstrip("/").rsplit("/", 1)[-1]
                yield AttachmentItem(
                    kind="comment",
                    forgejo_id=comment.id,
                    label=f"comment {comment.id} on #{issue_number}",
                    body=body,
                    updated_at=getattr(comment, "updated_at", None),
                    existing_assets=self._asset_urls(
                        getattr(comment, "assets", [])
                    ),
                )

    def _migrate_item(
        self,
        repo: CanonicalRepo,
        owner: str,
        repo_name: str,
        item: AttachmentItem,
    ) -> bool:
        replacements = {}
        all_ok = True
        for secret, filename in self._links(item.body):
            original_name = unquote(filename)
            prefix = (
                secret[:12]
                if re.fullmatch(r"[0-9a-f]{32}", secret)
                else hashlib.sha256(secret.encode()).hexdigest()[:12]
            )
            name = f"{prefix}-{original_name}"

            existing = next(
                (
                    url for asset_name, url in item.existing_assets.items()
                    if asset_name == name or asset_name.startswith(f"{name}.")
                ),
                None,
            )
            if existing is not None:
                replacements[(secret, filename)] = existing
                continue

            cache_key = (
                f"attachments/{repo.source_id}/"
                f"{hashlib.sha256(secret.encode()).hexdigest()}/"
                f"{original_name}"
            )
            data = None
            if self.done_cache is not None:
                data = self.done_cache.get(cache_key)
            if data is None:
                data = self.migration_source.download_upload(
                    repo, secret, original_name
                )
                if data is not None and self.done_cache is not None:
                    self.done_cache.put(cache_key, data)
            if data is not None and "." not in original_name:
                extension = self._extension(data)
                if extension:
                    name += extension
            if data is None:
                all_ok = False
                continue

            url = self._upload(owner, repo_name, item, name, data)
            if url is not None and url is not SKIPPED:
                replacements[(secret, filename)] = url
                item.existing_assets[name] = url
            elif url is None:
                all_ok = False

        if replacements:
            body = self.link_pattern.sub(
                lambda match: replacements.get(
                    (
                        match.group("secret"),
                        match.groupdict().get("filename") or "attachment",
                    ),
                    match.group(0),
                ),
                item.body,
            )
            try:
                if item.kind == "issue":
                    self.fg_api.issue.edit_issue(
                        owner=owner,
                        repo=repo_name,
                        index=item.forgejo_id,
                        body=body,
                        updated_at=item.updated_at,
                    )
                else:
                    self.fg_api.issue.edit_comment(
                        owner=owner,
                        repo=repo_name,
                        id=item.forgejo_id,
                        body=body,
                        updated_at=item.updated_at,
                    )
            except (ApiError, RequestException):
                return False
        return all_ok

    def _upload(
        self,
        owner: str,
        repo_name: str,
        item: AttachmentItem,
        name: str,
        data: bytes,
    ):
        try:
            return self._create_attachment(
                owner, repo_name, item, name, data
            )
        except (ApiError, RequestException) as error:
            if isinstance(error, ApiError) and getattr(error, "status_code", None) in (
                400,
                413,
                415,
                422,
            ):
                try:
                    buffer = io.BytesIO()
                    with zipfile.ZipFile(
                        buffer, "w", zipfile.ZIP_DEFLATED
                    ) as archive:
                        archive.writestr(
                            name.split("-", 1)[-1],
                            data,
                        )
                    return self._create_attachment(
                        owner,
                        repo_name,
                        item,
                        f"{name}.zip",
                        buffer.getvalue(),
                    )
                except (ApiError, RequestException):
                    return SKIPPED
            fg_print.warning(
                f"Attachment upload failed for {item.label}; it will retry"
            )
            return None

    def _create_attachment(
        self,
        owner: str,
        repo_name: str,
        item: AttachmentItem,
        name: str,
        data: bytes,
    ) -> str:
        if item.kind == "issue":
            attachment = self.fg_api.issue.create_issue_attachment(
                owner=owner,
                repo=repo_name,
                index=item.forgejo_id,
                attachment=(name, data),
                name=name,
                updated_at=item.updated_at,
            )
        else:
            attachment = self.fg_api.issue.create_issue_comment_attachment(
                owner=owner,
                repo=repo_name,
                id=item.forgejo_id,
                attachment=(name, data),
                name=name,
                updated_at=item.updated_at,
            )
        return attachment.browser_download_url

    def _links(self, body: str):
        return list(
            dict.fromkeys(
                (
                    match.group("secret"),
                    match.groupdict().get("filename") or "attachment",
                )
                for match in self.link_pattern.finditer(body)
            )
        )

    @staticmethod
    def _asset_urls(assets):
        return {
            asset.name: asset.browser_download_url
            for asset in (assets or [])
            if getattr(asset, "name", None)
            and getattr(asset, "browser_download_url", None)
        }

    @staticmethod
    def _extension(data: bytes) -> str | None:
        if data.startswith(b"\x89PNG"):
            return ".png"
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if data.startswith(b"GIF8"):
            return ".gif"
        if data.startswith(b"%PDF"):
            return ".pdf"
        if data.startswith(b"PK\x03\x04"):
            return ".zip"
        return None
