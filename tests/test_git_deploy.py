# Unit tests for the update_manager git_repo deployment helper
#
# Copyright (C) 2026  Aleksei Sviridkin <f@lex.la>
#
# This file may be distributed under the terms of the GNU GPLv3 license.
from __future__ import annotations
import asyncio
import pytest
from unittest.mock import AsyncMock, Mock
from moonraker.components.update_manager.common import Channel
from moonraker.components.update_manager.git_deploy import GitRepo
from moonraker.utils.versions import GitVersion


def make_repo(
    branch_lines: list[str],
    remotes: str = "origin",
    tracking_remote: str | None = None,
    git_remote: str = "?",
    git_branch: str = "?",
) -> GitRepo:
    # Build a bare GitRepo without running __init__ and stub the async git
    # helpers that _find_current_branch depends on, so the branch parsing
    # logic can be exercised in isolation.
    repo = GitRepo.__new__(GitRepo)
    repo.alias = "klipper"
    repo.git_remote = git_remote
    repo.git_branch = git_branch
    repo.head_detached = False
    repo.branches = []
    repo.list_branches = AsyncMock(return_value=branch_lines)
    repo.remote = AsyncMock(return_value=remotes)
    repo.config_get = AsyncMock(return_value=tracking_remote)
    return repo


@pytest.mark.asyncio
async def test_find_current_branch_on_branch() -> None:
    repo = make_repo(["* master", "  dev"], tracking_remote="origin")
    await repo._find_current_branch()
    assert repo.head_detached is False
    assert repo.git_branch == "master"
    assert repo.git_remote == "origin"
    assert repo.branches == ["master", "dev"]
    repo.config_get.assert_awaited_once_with("branch.master.remote")


@pytest.mark.asyncio
async def test_find_current_branch_detached_at_remote_branch() -> None:
    # git spells out the remote branch in the ref, so it is recovered.
    repo = make_repo(["* (HEAD detached at origin/master)", "  master"])
    await repo._find_current_branch()
    assert repo.head_detached is True
    assert repo.git_branch == "master"
    assert repo.git_remote == "origin"
    repo.config_get.assert_not_awaited()


@pytest.mark.asyncio
async def test_find_current_branch_detached_at_tag() -> None:
    # A detached checkout on a bare tag carries no remote in the ref.  With no
    # previously tracked remote the value stays "?" -- it is not inferred.
    repo = make_repo(["* (HEAD detached at v0.13.0)", "  master"])
    await repo._find_current_branch()
    assert repo.head_detached is True
    assert repo.git_remote == "?"
    repo.config_get.assert_not_awaited()


@pytest.mark.asyncio
async def test_find_current_branch_no_branch() -> None:
    # git renders some detached states as "(no branch)".  This must be treated
    # as detached, never as a literal branch name (which would build the
    # invalid key "branch.(no branch).remote").
    repo = make_repo(["* (no branch)"])
    await repo._find_current_branch()
    assert repo.head_detached is True
    assert repo.git_remote == "?"
    assert repo.branches == []
    repo.config_get.assert_not_awaited()


@pytest.mark.asyncio
async def test_find_current_branch_no_branch_keeps_previous_tracking() -> None:
    # When a remote/branch was previously detected they are kept, mirroring the
    # existing detached-HEAD behavior.  No inference, no crash.
    repo = make_repo(
        ["* (no branch)"], git_remote="origin", git_branch="master"
    )
    await repo._find_current_branch()
    assert repo.head_detached is True
    assert repo.git_remote == "origin"
    assert repo.git_branch == "master"
    repo.config_get.assert_not_awaited()


def test_recovery_branch_keeps_installed_branch() -> None:
    repo = GitRepo.__new__(GitRepo)
    repo.primary_branch = "master"
    repo.git_branch = "Z-BoltUI3.1"
    assert repo.get_recovery_branch() == "Z-BoltUI3.1"


def test_recovery_branch_falls_back_when_unknown() -> None:
    repo = GitRepo.__new__(GitRepo)
    repo.primary_branch = "master"
    repo.git_branch = "?"
    assert repo.get_recovery_branch() == "master"
    repo.git_branch = "(no branch)"
    assert repo.get_recovery_branch() == "master"


def make_refresh_repo(fetch_error: Exception | None = None) -> GitRepo:
    repo = GitRepo.__new__(GitRepo)
    repo.alias = "moonraker"
    repo.refresh_lock = asyncio.Lock()
    repo.pinned_commit = None
    repo.pinned_commit_valid = True
    repo.channel = Channel.DEV
    repo.current_commit = "abc12345"
    repo.upstream_commit = "abc12345"
    repo.current_version = GitVersion("v0.11.0-42-gabc12345")
    repo.upstream_version = GitVersion("v0.11.0-42-gabc12345")
    repo.git_messages = []
    repo.git_remote = "origin"
    repo.git_branch = "Z-BoltUI3.1"
    repo.upstream_url = "https://github.com/Z-Bolt/moonraker.git"
    repo.recovery_url = repo.upstream_url
    repo.git_owner = "Z-Bolt"
    repo.git_repo_name = "moonraker"
    repo.diverged = False
    repo.commits_behind = []
    repo.commits_behind_count = 0
    repo.rollback_commit = "abc12345"
    repo.rollback_branch = "Z-BoltUI3.1"
    repo.repo_corrupt = False
    repo.valid_git_repo = True
    repo.head_detached = False
    repo.modified_files = []
    repo.untracked_files = []
    repo.repo_warnings = []
    repo.repo_anomalies = []
    repo.server = Mock()
    repo.server.is_debug_enabled.return_value = False
    repo._check_repo_status = AsyncMock(return_value=True)
    repo._verify_repo = Mock()
    repo._find_current_branch = AsyncMock()
    repo.remote = AsyncMock(return_value=repo.upstream_url)
    repo._check_moved_origin = AsyncMock(return_value=False)
    if fetch_error is None:
        repo.fetch = AsyncMock()
    else:
        repo.fetch = AsyncMock(side_effect=fetch_error)
    repo.check_diverged = AsyncMock(return_value=False)
    repo.rev_parse = AsyncMock(return_value="abc12345")
    repo.describe = AsyncMock(return_value="v0.11.0-42-gabc12345")
    repo._get_upstream_version = AsyncMock(
        return_value=GitVersion("v0.11.0-50-gdef67890")
    )
    repo._set_versions = AsyncMock()
    repo.get_commits_behind = AsyncMock(return_value=[])
    repo.get_tagged_commits = AsyncMock(return_value={})
    repo._check_warnings = Mock()
    repo.log_repo_info = Mock()
    repo.set_rollback_state = Mock()
    return repo


@pytest.mark.asyncio
async def test_refresh_keeps_installed_version_when_fetch_fails() -> None:
    repo = make_refresh_repo(fetch_error=Exception("Could not resolve host"))
    await repo.refresh_repo_state(need_fetch=True)
    repo.fetch.assert_awaited_once()
    repo.check_diverged.assert_not_awaited()
    repo._get_upstream_version.assert_not_awaited()
    repo._set_versions.assert_awaited_once()
    current_version, upstream_version = repo._set_versions.await_args.args
    assert str(current_version) == "v0.11.0-42-gabc12345"
    assert str(upstream_version) == "v0.11.0-42-gabc12345"
    assert repo.current_commit == "abc12345"
    assert repo.upstream_commit == "abc12345"
    assert repo.commits_behind == []
    assert repo.commits_behind_count == 0
    assert repo.diverged is False
    repo.valid_git_repo = True
    repo.is_dirty = Mock(return_value=False)
    repo.is_damaged = Mock(return_value=False)
    repo.has_recoverable_errors = Mock(return_value=False)
    assert repo.is_valid() is True


@pytest.mark.asyncio
async def test_refresh_compares_upstream_when_fetch_succeeds() -> None:
    repo = make_refresh_repo()
    await repo.refresh_repo_state(need_fetch=True)
    repo.fetch.assert_awaited_once()
    repo.check_diverged.assert_awaited_once()
    repo._get_upstream_version.assert_awaited_once()
    current_version, upstream_version = repo._set_versions.await_args.args
    assert str(current_version) == "v0.11.0-42-gabc12345"
    assert str(upstream_version) == "v0.11.0-50-gdef67890"
